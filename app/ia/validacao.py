"""Conferência do candidato contra a viagem. Não grava e não chama modelo."""

import logging
import re
from dataclasses import dataclass
from datetime import date, time, timedelta

from app.configuracao import limites
from app.esquemas.tipos import somar_anos
from app.servicos.contexto_da_viagem import ContextoDaViagem, DestinoDoContexto
from app.ia.hospedagem_da_geracao import realocar_check_in
from app.ia.prompts.saida import AvisoDoCandidato, DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.mapas.identificacao import compativel as _compativel  # regra única de nome/cidade
from app.servicos.lugar_da_viagem import (
    LIMITE_DE_VIZINHANCA_EM_KM,
    _cidades_permitidas,
    _nomes_do_destino,
    _normalizar,
    cidade_da_viagem,
    distancia_minima_km,
    graus_em_km,
    lugar_homonimo_distante,
    lugar_proximo_da_viagem,
    lugar_verificado_aceito,
    pais_canonico,
    pontos_localizados,
)


MARCADOR_DE_ESTIMATIVA = "Estimativa de planejamento"
_registro = logging.getLogger("viagen.ia")


class CandidatoRejeitado(Exception):
    """A proposta não pode ser gravada. O código é curto e o texto não leva o roteiro.

    `detalhe` é só para o log de diagnóstico (nomes de cidade, nunca dado pessoal) e não vai à pessoa.
    """

    def __init__(self, codigo: str, detalhe: str | None = None) -> None:
        self.codigo = codigo
        self.detalhe = detalhe
        super().__init__("A proposta gerada não passou na validação.")


def _somar_dias(inicio: date, dias: int) -> date:
    """Soma dias sem deixar o `OverflowError` virar erro 500 (AUD-10)."""

    try:
        return inicio + timedelta(days=dias)
    except OverflowError:
        raise CandidatoRejeitado("viagem_fora_dos_limites") from None


def viagem_fora_dos_limites(contexto: ContextoDaViagem) -> bool:
    """Viagem (talvez antiga) que passa dos limites atuais ou estoura a data.

    Confere antes de chamar a OpenAI, para não gastar com um pedido que o
    contrato novo não aceitaria: dias, viajantes, destinos, pontos, data de início além de
    hoje + N anos (ou antes de 2000) e estouro de `timedelta`. Data passada recente é válida.
    """

    teto = limites()
    viagem = contexto.viagem
    if viagem.quantidade_de_dias > teto.viagen_limite_dias_maximo:
        return True
    if viagem.quantidade_de_viajantes > teto.viagen_limite_viajantes_maximo:
        return True
    if len(contexto.destinos) > teto.viagen_limite_destinos_por_viagem:
        return True
    if any(len(destino.pontos) > teto.viagen_limite_pontos_por_destino for destino in contexto.destinos):
        return True
    # Data de início além de hoje + N anos (ou antes de 2000) é dado de antes dos limites: não gasta IA.
    if viagem.data_de_inicio > somar_anos(date.today(), teto.viagen_limite_data_anos_a_frente):
        return True
    if viagem.data_de_inicio < date(2000, 1, 1):
        return True
    try:
        viagem.data_de_inicio + timedelta(days=max(viagem.quantidade_de_dias, 1))
    except OverflowError:
        return True
    return False


def validar_candidato(
    contexto: ContextoDaViagem,
    saida: SaidaDeGeracao,
    *,
    exigir_conteudo: bool = True,
    parcial: bool = False,
    estrito_com_pontos: bool = False,
    pontos_dispensados: frozenset[str] = frozenset(),
) -> None:
    """Confere fidelidade ao pedido. Não altera o candidato e não publica.

    `estrito_com_pontos` (geração, T18): ponto escolhido pela pessoa ausente é erro, nunca "justificado" por aviso; só os
    `pontos_dispensados` (nome normalizado de ponto sem janela, tratado como conflito pelo servidor) ficam de fora.

    `parcial=True` é para o candidato já saneado por `sanear_candidato`, que tratou parada a parada o
    dia ralo e o tipo ausente: aqui esses dois não derrubam mais a geração.

    `exigir_conteudo` (padrão da geração) exige tipo e atividade principal em toda parada. A
    alteração do assistente propõe candidato sem esses campos e passa `False`.
    """

    candidato = saida.candidato
    viagem = contexto.viagem
    if not candidato.dias or not any(dia.paradas for dia in candidato.dias):
        raise CandidatoRejeitado("resposta_incompleta")
    if (
        candidato.quantidade_de_dias != viagem.quantidade_de_dias
        or len(candidato.dias) != viagem.quantidade_de_dias
    ):
        raise CandidatoRejeitado("dias_divergentes")
    if candidato.quantidade_de_viajantes != viagem.quantidade_de_viajantes:
        raise CandidatoRejeitado("viajantes_divergentes")
    if candidato.moeda != viagem.moeda:
        raise CandidatoRejeitado("moeda_divergente")
    if candidato.faixa_de_orcamento != viagem.faixa_de_orcamento:
        raise CandidatoRejeitado("orcamento_divergente")
    termino = _somar_dias(viagem.data_de_inicio, viagem.quantidade_de_dias - 1)
    if candidato.data_de_inicio != viagem.data_de_inicio or candidato.data_de_termino != termino:
        raise CandidatoRejeitado("datas_divergentes")
    if candidato.data_de_termino != viagem.data_de_termino:
        raise CandidatoRejeitado("datas_divergentes")
    numeros = {dia.numero_do_dia for dia in candidato.dias}
    if numeros != set(range(1, viagem.quantidade_de_dias + 1)):
        raise CandidatoRejeitado("dias_divergentes")
    for dia in candidato.dias:
        esperada = _somar_dias(viagem.data_de_inicio, dia.numero_do_dia - 1)
        if dia.data_dia != esperada:
            raise CandidatoRejeitado("datas_divergentes")
        if _sobrepoe(dia):
            raise CandidatoRejeitado("horarios_sobrepostos")
    if not contexto.destinos:
        raise CandidatoRejeitado("destino_ausente")
    _conferir_destinos(contexto, candidato.dias)
    _conferir_permanencia(contexto, candidato.dias)
    _conferir_pontos(contexto, candidato.dias, candidato.avisos, estrito_com_pontos, pontos_dispensados)
    _conferir_ritmo(candidato.dias, exigir_conteudo, parcial)


def _conferir_ritmo(dias: list[DiaCandidato], exigir_conteudo: bool = True, parcial: bool = False) -> None:
    for dia in dias:
        if len(dia.paradas) < 2 and not parcial:
            raise CandidatoRejeitado("dia_ralo")
        for parada in dia.paradas:
            if (
                parada.hora_de_inicio is None
                or parada.hora_de_fim is None
                or parada.hora_de_fim <= parada.hora_de_inicio
            ):
                raise CandidatoRejeitado("horario_ausente")
            if not (parada.comentario or "").startswith(MARCADOR_DE_ESTIMATIVA):
                raise CandidatoRejeitado("estimativa_ausente")
            # Tarefa 9: tipo e atividade principal são obrigatórios na geração. O texto longo e os
            # destaques são desejáveis, mas a omissão deles (ou a limpeza do verificador) não derruba o roteiro.
            if not exigir_conteudo:
                continue
            if parada.tipo_da_parada is None and not parcial:
                raise CandidatoRejeitado("tipo_ausente")
            if not parada.atividade_principal:
                raise CandidatoRejeitado("atividade_ausente")


def _sobrepoe(dia: DiaCandidato) -> bool:
    janelas = [
        parada
        for parada in dia.paradas
        if parada.hora_de_inicio is not None and parada.hora_de_fim is not None
    ]
    janelas.sort(key=lambda parada: (parada.hora_de_inicio or time.min, parada.ordem_no_dia))
    for anterior, seguinte in zip(janelas, janelas[1:]):
        inicio = seguinte.hora_de_inicio
        fim = anterior.hora_de_fim
        if inicio is not None and fim is not None and inicio < fim:
            return True
    return False


def permanencia_incoerente(contexto: ContextoDaViagem) -> bool:
    """A soma informada não cabe na viagem. Ausência de permanência não entra aqui."""

    informados = [
        destino.quantidade_de_dias
        for destino in contexto.destinos
        if destino.quantidade_de_dias is not None
    ]
    if not informados:
        return False
    total = contexto.viagem.quantidade_de_dias
    if any(destino.quantidade_de_dias is None for destino in contexto.destinos):
        return sum(informados) > total
    return sum(informados) != total


def dias_por_destino(contexto: ContextoDaViagem) -> dict[int, DestinoDoContexto] | None:
    """Dias consecutivos de cada destino, na ordem gravada, quando a soma fecha."""

    if permanencia_incoerente(contexto):
        return None
    destinos = sorted(contexto.destinos, key=lambda destino: (destino.ordem_do_destino, destino.id))
    if not destinos or any(destino.quantidade_de_dias is None for destino in destinos):
        return None
    numero = 1
    mapa: dict[int, DestinoDoContexto] = {}
    for destino in destinos:
        for _ in range(destino.quantidade_de_dias or 0):
            mapa[numero] = destino
            numero += 1
    if numero - 1 != contexto.viagem.quantidade_de_dias:
        return None
    return mapa


def _conferir_permanencia(contexto: ContextoDaViagem, dias: list[DiaCandidato]) -> None:
    mapa = dias_por_destino(contexto)
    if mapa is None:
        return
    for dia in dias:
        destino = mapa[dia.numero_do_dia]
        for parada in dia.paradas:
            if not _cidade_do_destino(parada.cidade, destino):
                raise CandidatoRejeitado("permanencia_divergente")


# --- Saneamento por parada (correção do defeito `destino_extra`, Tarefa 9) --------------------------------
#
# Antes, UMA parada com cidade fora do conjunto, horário ausente, sobreposição ou comentário sem o marcador
# derrubava a geração paga inteira. A regra de cidade continua valendo (a viagem é só dos destinos
# escolhidos: a identificação por Places, o retângulo da cidade e as permanências dependem disso, e a nota da
# tarefa pede que um ponto não vá para outra cidade; cidade vizinha, como Canela para Gramado, **continua
# proibida**). O que muda é o tratamento: a parada ofensora sai do roteiro (e, se der, vira vaga da segunda
# tentativa); só um problema ESTRUTURAL bloqueia.

_FRACAO_ESTRUTURAL = 3  # mais de 1/3 das paradas descartadas (e mais de 1) = problema estrutural


@dataclass(frozen=True)
class ParadaDescartada:
    """Parada retirada do candidato. Guarda só o necessário para pedir outra sugestão para a vaga."""

    numero_do_dia: int
    ordem_no_dia: int
    nome: str
    cidade: str
    motivo: str  # "cidade", "permanencia", "horario", "sobreposicao" ou "tipo"
    tipo: str | None
    inicio: time | None
    fim: time | None
    cidade_alvo: str | None = None
    pais_alvo: str | None = None


_CODIGO_DO_MOTIVO = {
    "aeroporto": "aeroporto_nao_informado",
    "cidade": "destino_extra",
    "permanencia": "permanencia_divergente",
    "horario": "horario_ausente",
    "sobreposicao": "horarios_sobrepostos",
    "tipo": "tipo_ausente",
}


_AEROPORTO = re.compile(r"\b(aeroporto|airport|a[eé]roport|aeropuerto|flughafen|aeroporti?)\b", re.IGNORECASE)


def _cita_aeroporto(nome: str | None) -> bool:
    return bool(nome and _AEROPORTO.search(nome))


def _destino_do_dia(contexto: ContextoDaViagem, numero: int, mapa) -> DestinoDoContexto | None:
    if mapa is not None:
        return mapa.get(numero)
    if len(contexto.destinos) == 1:
        return contexto.destinos[0]
    return None


def sanear_candidato(
    contexto: ContextoDaViagem,
    saida: SaidaDeGeracao,
    *,
    exigir_conteudo: bool = True,
) -> tuple[SaidaDeGeracao, list[ParadaDescartada]]:
    """Retira do candidato as paradas com defeito PONTUAL e devolve o que foi retirado.

    Defeitos tratados por parada: cidade fora das permitidas ou fora do destino do dia (`destino_extra`,
    `permanencia_divergente`), horário ausente ou invertido, sobreposição com a anterior. Comentário sem o
    marcador "Estimativa de planejamento" é corrigido na hora. Tipo ausente é tolerado em minoria.

    Levanta `CandidatoRejeitado` quando o problema é estrutural: dia com menos de 2 paradas, dia que ficaria
    vazio, ou mais de 1/3 das paradas descartadas (a IA entendeu errado o pedido).
    """

    candidato = saida.candidato
    aeroporto_informado = (
        contexto.viagem.aeroporto_de_chegada is not None or contexto.viagem.aeroporto_de_saida is not None
    )
    todas = [parada for dia in candidato.dias for parada in dia.paradas]
    if not candidato.dias or not todas:
        return saida, []  # `validar_candidato` recusa com resposta_incompleta
    if any(len(dia.paradas) < 2 for dia in candidato.dias):
        raise CandidatoRejeitado("dia_ralo")
    permitidas = _cidades_permitidas(contexto)
    mapa = dias_por_destino(contexto)
    # T20: check-in da cidade seguinte escrito no último dia da anterior é movido, não descartado (depois da conferência de dia
    # ralo: o dia de origem que ficar com uma parada segue como candidato parcial).
    candidato = candidato.model_copy(update={"dias": realocar_check_in(candidato.dias, mapa)})
    descartes: list[ParadaDescartada] = []
    dias_novos = []
    for dia in sorted(candidato.dias, key=lambda item: item.numero_do_dia):
        destino = _destino_do_dia(contexto, dia.numero_do_dia, mapa)
        mantidas: list[ParadaCandidata] = []
        for parada in sorted(dia.paradas, key=lambda item: (item.hora_de_inicio or time.min, item.ordem_no_dia)):
            motivo = None
            inicio, fim = parada.hora_de_inicio, parada.hora_de_fim
            if inicio is None or fim is None or fim <= inicio:
                motivo = "horario"
            elif not any(_compativel(_normalizar(parada.cidade), permitida) for permitida in permitidas):
                motivo = "cidade"
            elif mapa is not None and destino is not None and not _cidade_do_destino(parada.cidade, destino):
                motivo = "permanencia"
            elif mantidas and mantidas[-1].hora_de_fim is not None and inicio < mantidas[-1].hora_de_fim:
                motivo = "sobreposicao"
            elif (
                not aeroporto_informado
                and parada.tipo_da_parada in ("atracao", "restaurante", "hospedagem")
                and _cita_aeroporto(parada.nome_da_parada)
            ):
                # T18 (M8): a pessoa não informou aeroporto; a IA não escolhe um por ela como "atração".
                motivo = "aeroporto"
            elif exigir_conteudo and parada.tipo_da_parada is None:
                # D3: na geração toda parada tem tipo. Sem tipo não há como exigir que o Google a
                # classifique, e ela cairia na associação por nome. Sai do roteiro (sem vaga: não há tipo).
                motivo = "tipo"
            if motivo is not None:
                alvo = destino if motivo in {"cidade", "permanencia", "aeroporto"} else None
                descartes.append(
                    ParadaDescartada(
                        numero_do_dia=dia.numero_do_dia,
                        ordem_no_dia=parada.ordem_no_dia,
                        nome=parada.nome_da_parada,
                        cidade=parada.cidade,
                        motivo=motivo,
                        tipo=parada.tipo_da_parada,
                        inicio=inicio,
                        fim=fim,
                        cidade_alvo=(alvo.cidade or alvo.nome_destino) if alvo is not None else None,
                        pais_alvo=(alvo.pais or parada.pais) if alvo is not None else None,
                    )
                )
                continue
            if not (parada.comentario or "").startswith(MARCADOR_DE_ESTIMATIVA):
                texto = (parada.comentario or "").strip()
                parada = parada.model_copy(
                    update={"comentario": f"{MARCADOR_DE_ESTIMATIVA}." + (f" {texto}" if texto else "")}
                )
            mantidas.append(parada)
        if not mantidas:
            raise CandidatoRejeitado(
                _CODIGO_DO_MOTIVO[descartes[-1].motivo] if descartes else "resposta_incompleta",
                f"dia {dia.numero_do_dia} ficaria sem paradas; "
                + _detalhe(descartes, contexto, len(todas)),
            )
        mantidas.sort(key=lambda item: item.ordem_no_dia)
        dias_novos.append(dia.model_copy(update={"paradas": mantidas}))
    limite = max(1, len(todas) // _FRACAO_ESTRUTURAL)
    if len(descartes) > limite:
        # D4: um limite só, somando todos os motivos (cidade, horário, sobreposição, tipo).
        frequente = max({d.motivo for d in descartes}, key=lambda m: sum(d.motivo == m for d in descartes))
        raise CandidatoRejeitado(_CODIGO_DO_MOTIVO[frequente], _detalhe(descartes, contexto, len(todas)))
    if not descartes:
        # Linha de rotina (INFO): confirma que o saneamento rodou. O WARNING detalhado só sai quando há descarte.
        _registro.info("saneamento do candidato paradas=%s descartadas=0", len(todas))
    if descartes:
        # Só cidades e contagens: sem nome de pessoa, sem texto do roteiro.
        _registro.warning(
            "paradas descartadas no saneamento %s", _detalhe(descartes, contexto, len(todas))
        )
    # D6: parada retirada que era um ponto escolhido pela pessoa não pode virar `ponto_omitido` (que perderia
    # a geração paga): vira aviso `ponto_nao_incluido`, que a própria validação aceita e a pessoa lê.
    avisos = list(candidato.avisos)
    for descarte in descartes:
        for destino in contexto.destinos:
            for ponto in destino.pontos:
                if _compativel(_normalizar(descarte.nome), _normalizar(ponto.nome)) and not _ponto_justificado(
                    ponto.nome, avisos
                ):
                    avisos.append(
                        AvisoDoCandidato(
                            problema="ponto_nao_incluido",
                            mensagem=f"{ponto.nome} foi retirado do roteiro por um defeito na sugestão.",
                        )
                    )
    novo = candidato.model_copy(update={"dias": dias_novos, "avisos": avisos})
    return saida.model_copy(update={"candidato": novo}), descartes


def _detalhe(descartes: list[ParadaDescartada], contexto: ContextoDaViagem, total: int) -> str:
    """Texto do log. Só cidades dos DESTINOS e das paradas ofensoras: nunca `local_de_partida`, que é texto
    livre digitado pela pessoa e pode conter endereço (D5)."""

    ofensoras = sorted({_normalizar(d.cidade) for d in descartes if d.motivo in {"cidade", "permanencia"}})
    motivos = sorted({d.motivo for d in descartes})
    destinos = sorted({nome for destino in contexto.destinos for nome in _nomes_do_destino(destino)})
    return (
        f"descartadas={len(descartes)}/{total} motivos={motivos} cidades_ofensoras={ofensoras} "
        f"cidades_dos_destinos={destinos}"
    )


def _conferir_pontos(
    contexto: ContextoDaViagem,
    dias: list[DiaCandidato],
    avisos: list[AvisoDoCandidato],
    estrito: bool = False,
    dispensados: frozenset[str] = frozenset(),
) -> None:
    mapa = dias_por_destino(contexto)
    for destino in contexto.destinos:
        for ponto in destino.pontos:
            if _ponto_incluido(ponto.nome, destino, dias, mapa):
                continue
            if estrito:
                if _normalizar(ponto.nome) in dispensados:
                    continue
                raise CandidatoRejeitado("ponto_omitido")
            if not _ponto_justificado(ponto.nome, avisos):
                raise CandidatoRejeitado("ponto_omitido")


def _ponto_incluido(
    nome: str,
    destino: DestinoDoContexto,
    dias: list[DiaCandidato],
    mapa: dict[int, DestinoDoContexto] | None,
) -> bool:
    for dia in dias:
        if mapa is not None and mapa.get(dia.numero_do_dia) is not destino:
            continue
        for parada in dia.paradas:
            if _compativel(_normalizar(parada.nome_da_parada), _normalizar(nome)) and _cidade_do_destino(
                parada.cidade, destino
            ):
                return True
    return False


def _ponto_justificado(nome: str, avisos: list[AvisoDoCandidato]) -> bool:
    procurado = _normalizar(nome)
    if not procurado:
        return False
    for aviso in avisos:
        if _normalizar(aviso.problema) != "ponto_nao_incluido":
            continue
        if procurado in _normalizar(aviso.mensagem):
            return True
    return False


def _cidade_do_destino(cidade: str, destino: DestinoDoContexto) -> bool:
    return any(
        _compativel(_normalizar(cidade), nome) for nome in _nomes_do_destino(destino)
    )


def _conferir_destinos(contexto: ContextoDaViagem, dias: list[DiaCandidato]) -> None:
    permitidas = _cidades_permitidas(contexto)
    vistas: set[str] = set()
    for dia in dias:
        for parada in dia.paradas:
            cidade = _normalizar(parada.cidade)
            if not any(_compativel(cidade, permitida) for permitida in permitidas):
                raise CandidatoRejeitado("destino_extra")
            vistas.add(cidade)
    for destino in contexto.destinos:
        nomes = _nomes_do_destino(destino)
        if not any(_compativel(vista, nome) for vista in vistas for nome in nomes):
            raise CandidatoRejeitado("destino_ausente")


def lugar_da_parada(contexto: ContextoDaViagem, parada: ParadaCandidata):
    """Devolve o lugar desta viagem quando o nome, a cidade e o país coincidem uma vez.

    Parada com tipo (toda geração nova) **nunca** é ligada aqui: a única via é a identificação por tipo
    (Google Places, tipo compatível, cidade, resultado único). Ligar por nome a um lugar já conhecido
    da viagem criava marcador falso: "Chegada a Lisboa" e "Hotel Lisboa Plaza" casavam por substring
    com o lugar da cidade "Lisboa". O ramo abaixo só serve ao candidato sem tipo (legado).
    """

    if parada.tipo_da_parada is not None:
        return None
    achados = []
    for lugar in _lugares(contexto):
        if not _compativel(_normalizar(lugar.nome_do_lugar), _normalizar(parada.nome_da_parada)):
            continue
        if lugar.cidade and not _compativel(_normalizar(lugar.cidade), _normalizar(parada.cidade)):
            continue
        if lugar.pais and not _compativel(_normalizar(lugar.pais), _normalizar(parada.pais)):
            continue
        achados.append(lugar.id)
    if len(achados) == 1:
        return achados[0]
    if achados:
        return None
    por_ponto = []
    for destino in contexto.destinos:
        for ponto in destino.pontos:
            if ponto.lugar is None:
                continue
            if not _compativel(
                _normalizar(ponto.nome),
                _normalizar(parada.nome_da_parada),
            ) and not _compativel(
                _normalizar(ponto.lugar.nome_do_lugar),
                _normalizar(parada.nome_da_parada),
            ):
                continue
            if ponto.lugar.cidade and not _compativel(
                _normalizar(ponto.lugar.cidade),
                _normalizar(parada.cidade),
            ):
                continue
            if ponto.lugar.pais and not _compativel(
                _normalizar(ponto.lugar.pais),
                _normalizar(parada.pais),
            ):
                continue
            por_ponto.append(ponto.lugar.id)
    if len(set(por_ponto)) == 1:
        return por_ponto[0]
    return None


def _lugares(contexto: ContextoDaViagem):
    """Lugares de estabelecimento já conhecidos (pontos escolhidos e paradas da proposta).

    O lugar da partida e o lugar de cada destino são **cidades**: ligar uma parada a eles por nome
    ("Chegada a Lisboa", "Hotel Lisboa Plaza") criava marcador falso no centro da cidade.
    """

    vistos = []
    for destino in contexto.destinos:
        for ponto in destino.pontos:
            if ponto.lugar is not None:
                vistos.append(ponto.lugar)
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                if parada.lugar is not None:
                    vistos.append(parada.lugar)
    unicos = []
    ids = set()
    for lugar in vistos:
        if lugar.id in ids:
            continue
        ids.add(lugar.id)
        unicos.append(lugar)
    return unicos
