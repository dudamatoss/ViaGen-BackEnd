"""Conferência do candidato contra a viagem. Não grava e não chama modelo."""

import unicodedata
from datetime import date, time, timedelta

from app.configuracao import limites
from app.esquemas.tipos import somar_anos
from app.ia.contexto import ContextoDaViagem, DestinoDoContexto
from app.ia.prompts.saida import AvisoDoCandidato, DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.mapas.identificacao import compativel as _compativel  # regra única de nome/cidade


MARCADOR_DE_ESTIMATIVA = "Estimativa de planejamento"


class CandidatoRejeitado(Exception):
    """A proposta não pode ser gravada. O código é curto e o texto não leva o roteiro."""

    def __init__(self, codigo: str) -> None:
        self.codigo = codigo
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
) -> None:
    """Confere fidelidade ao pedido. Não altera o candidato e não publica.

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
    _conferir_ritmo(candidato.dias, exigir_conteudo)


def _conferir_ritmo(dias: list[DiaCandidato], exigir_conteudo: bool = True) -> None:
    for dia in dias:
        if len(dia.paradas) < 2:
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
            if parada.tipo_da_parada is None:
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


def _cidades_permitidas(contexto: ContextoDaViagem) -> set[str]:
    nomes = {_normalizar(contexto.viagem.local_de_partida)}
    partida = contexto.viagem.lugar_de_partida
    if partida is not None:
        if partida.cidade:
            nomes.add(_normalizar(partida.cidade))
        nomes.add(_normalizar(partida.nome_do_lugar))
    for destino in contexto.destinos:
        nomes.update(_nomes_do_destino(destino))
    nomes.discard("")
    return nomes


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
