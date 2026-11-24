"""Conferência do candidato contra a viagem. Não grava e não chama modelo."""

import math
import unicodedata
import logging
from dataclasses import dataclass
from datetime import date, time, timedelta

from app.configuracao import limites
from app.esquemas.tipos import somar_anos
from app.ia.contexto import ContextoDaViagem, DestinoDoContexto
from app.ia.prompts.saida import AvisoDoCandidato, DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.mapas.identificacao import compativel as _compativel  # regra única de nome/cidade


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
) -> None:
    """Confere fidelidade ao pedido. Não altera o candidato e não publica.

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
    _conferir_pontos(contexto, candidato.dias, candidato.avisos)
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
    "cidade": "destino_extra",
    "permanencia": "permanencia_divergente",
    "horario": "horario_ausente",
    "sobreposicao": "horarios_sobrepostos",
    "tipo": "tipo_ausente",
}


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
    todas = [parada for dia in candidato.dias for parada in dia.paradas]
    if not candidato.dias or not todas:
        return saida, []  # `validar_candidato` recusa com resposta_incompleta
    if any(len(dia.paradas) < 2 for dia in candidato.dias):
        raise CandidatoRejeitado("dia_ralo")
    permitidas = _cidades_permitidas(contexto)
    mapa = dias_por_destino(contexto)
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
            elif exigir_conteudo and parada.tipo_da_parada is None:
                # D3: na geração toda parada tem tipo. Sem tipo não há como exigir que o Google a
                # classifique, e ela cairia na associação por nome. Sai do roteiro (sem vaga: não há tipo).
                motivo = "tipo"
            if motivo is not None:
                alvo = destino if motivo in {"cidade", "permanencia"} else None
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
) -> None:
    mapa = dias_por_destino(contexto)
    for destino in contexto.destinos:
        for ponto in destino.pontos:
            if _ponto_incluido(ponto.nome, destino, dias, mapa):
                continue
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


def _nomes_do_destino(destino: DestinoDoContexto) -> set[str]:
    nomes = {_normalizar(destino.nome_destino)}
    if destino.cidade:
        nomes.add(_normalizar(destino.cidade))
    if destino.lugar is not None and destino.lugar.cidade:
        nomes.add(_normalizar(destino.lugar.cidade))
    for ponto in destino.pontos:
        if ponto.cidade:
            nomes.add(_normalizar(ponto.cidade))
    nomes.discard("")
    return nomes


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


def _cidades_permitidas(contexto: ContextoDaViagem, *, com_partida: bool = True) -> set[str]:
    nomes = {_normalizar(contexto.viagem.local_de_partida)} if com_partida else set()
    partida = contexto.viagem.lugar_de_partida
    if partida is not None and com_partida:
        if partida.cidade:
            nomes.add(_normalizar(partida.cidade))
        nomes.add(_normalizar(partida.nome_do_lugar))
    for destino in contexto.destinos:
        nomes.update(_nomes_do_destino(destino))
    nomes.discard("")
    return nomes


LIMITE_DE_VIZINHANCA_EM_KM = 100.0  # D12 (Tarefa 11)


def graus_em_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância em linha reta (haversine). Cálculo local: nenhuma chamada externa."""

    raio = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * raio * math.asin(min(1.0, math.sqrt(h)))


def pontos_localizados(dia) -> list[tuple[float, float]]:
    """Coordenadas gravadas das paradas com estabelecimento do dia (chegada, livre e deslocamento não contam)."""

    pontos = []
    for parada in dia.paradas:
        lugar = parada.lugar
        if parada.tipo_da_parada in ("chegada", "livre", "deslocamento") or lugar is None:
            continue
        if lugar.latitude is not None and lugar.longitude is not None:
            pontos.append((float(lugar.latitude), float(lugar.longitude)))
    return pontos


def distancia_minima_km(contexto: ContextoDaViagem, latitude, longitude, dia=None) -> float | None:
    """Menor distância em linha reta às paradas localizadas do dia (ou, sem elas, de toda a viagem). Sem pontos: None."""

    if latitude is None or longitude is None or contexto.proposta is None:
        return None
    pontos = pontos_localizados(dia) if dia is not None else []
    if not pontos:
        pontos = [p for d in contexto.proposta.dias for p in pontos_localizados(d)]
    if not pontos:
        return None
    lat, lon = float(latitude), float(longitude)
    return min(graus_em_km(lat, lon, plat, plon) for plat, plon in pontos)


_ALIAS_DE_PAIS = {
    "brazil": "BR", "united states": "US", "united states of america": "US", "usa": "US", "eua": "US", "estados unidos": "US",
    "spain": "ES", "italy": "IT", "france": "FR", "germany": "DE", "united kingdom": "GB", "uk": "GB", "inglaterra": "GB",
    "reino unido": "GB", "uruguay": "UY", "paraguay": "PY", "mexico": "MX", "japan": "JP", "netherlands": "NL",
    "holanda": "NL", "switzerland": "CH", "greece": "GR", "ireland": "IE", "canada": "CA", "peru": "PE", "chile": "CL",
    "colombia": "CO", "bolivia": "BO", "ecuador": "EC", "venezuela": "VE", "el salvador": "SV", "argentina": "AR",
    "portugal": "PT", "austria": "AT", "belgium": "BE", "denmark": "DK", "sweden": "SE", "norway": "NO", "poland": "PL",
    "czechia": "CZ", "czech republic": "CZ", "turkey": "TR", "china": "CN", "india": "IN", "south africa": "ZA",
    "egypt": "EG", "morocco": "MA", "australia": "AU", "new zealand": "NZ", "south korea": "KR", "thailand": "TH",
}
_PAISES_POR_NOME: dict[str, str] | None = None


def pais_canonico(nome: str | None, sigla: str | None = None) -> str:
    """Chave do país para comparar: a sigla ISO quando há; senão o nome (pt, inglês comum, sem acento/maiúscula).

    "Brazil", "Brasil" e "BRASIL" dão a mesma chave ("BR"); nome desconhecido fica como o texto normalizado.
    """

    global _PAISES_POR_NOME
    if sigla and len(sigla.strip()) == 2:
        return sigla.strip().upper()
    normal = _normalizar(nome or "")
    if not normal:
        return ""
    if _PAISES_POR_NOME is None:
        from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES

        _PAISES_POR_NOME = {_normalizar(pt): codigo for codigo, pt in CATALOGO_DE_PAISES}
    return _PAISES_POR_NOME.get(normal) or _ALIAS_DE_PAIS.get(normal) or normal


def paises_da_viagem(contexto: ContextoDaViagem) -> set[str]:
    """Países (chave canônica) dos destinos, da partida e das paradas gravadas."""

    chaves: set[str] = set()
    for destino in contexto.destinos:
        chaves.add(pais_canonico(destino.pais, destino.sigla_do_pais))
    partida = contexto.viagem.lugar_de_partida
    if partida is not None:
        chaves.add(pais_canonico(partida.pais, partida.sigla_do_pais))
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                chaves.add(pais_canonico(parada.pais, parada.lugar.sigla_do_pais if parada.lugar is not None else None))
    chaves.discard("")
    return chaves


def lugar_homonimo_distante(
    contexto: ContextoDaViagem, pais: str | None, latitude, longitude, sigla: str | None = None
) -> bool:
    """R3-M2/D12: lugar verificado a mais de 100 km de toda parada localizada E em país que a viagem não tem.

    É o homônimo ("Salvador" de El Salvador, "Valencia" da Venezuela): o nome da cidade bate, a coordenada não.
    O país é comparado pela chave canônica (sigla ISO ou nome normalizado), então "Brazil" e "Brasil" são o mesmo.
    Sem país, sem coordenada ou sem parada localizada para medir, não há como afirmar: devolve False.
    """

    chave = pais_canonico(pais, sigla)
    if not chave:
        return False
    km = distancia_minima_km(contexto, latitude, longitude)
    if km is None or km <= LIMITE_DE_VIZINHANCA_EM_KM:
        return False
    paises = paises_da_viagem(contexto)
    return bool(paises) and chave not in paises


def lugar_verificado_aceito(
    contexto: ContextoDaViagem, cidade: str | None, pais: str | None, latitude, longitude, sigla: str | None = None,
    *, com_partida: bool = True,
) -> bool:
    """D12/D14/R3-M2: regra única do plano e da execução para lugar de candidato verificado.

    Vale a cidade do Google (nunca a declarada pelo modelo) se for da viagem e o lugar não for um homônimo distante;
    senão, o lugar a até 100 km das paradas da viagem.

    Q3: para hotel e aeroporto (`com_partida=False`) a cidade de PARTIDA não conta: só os destinos e os 100 km (hotel na cidade de
    onde a pessoa sai viraria a origem dos dias no destino).
    """

    if cidade and cidade_da_viagem(contexto, cidade, com_partida=com_partida):
        return not lugar_homonimo_distante(contexto, pais, latitude, longitude, sigla)
    return lugar_proximo_da_viagem(contexto, latitude, longitude)


def lugar_proximo_da_viagem(contexto: ContextoDaViagem, latitude, longitude) -> bool:
    """D12: lugar verificado, com coordenada, a até 100 km das paradas localizadas da viagem (município vizinho)."""

    km = distancia_minima_km(contexto, latitude, longitude)
    return km is not None and km <= LIMITE_DE_VIZINHANCA_EM_KM


def cidade_da_viagem(contexto: ContextoDaViagem, cidade: str, *, com_partida: bool = True) -> bool:
    """A cidade pertence à viagem. Regra única do plano do assistente e da execução confirmada."""

    alvo = _normalizar(cidade)
    return any(_compativel(alvo, permitida) for permitida in _cidades_permitidas(contexto, com_partida=com_partida))


def _normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(letra for letra in decomposto if not unicodedata.combining(letra))
    return " ".join(sem_acento.casefold().split())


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
