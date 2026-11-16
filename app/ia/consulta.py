"""Leitura geográfica pedida pelo assistente. Não grava lugar, trajeto nem ordem."""

import logging
from dataclasses import dataclass

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, CoordenadasAusentes
from app.esquemas.pesquisa_lugar import PedidoDePesquisa, ResultadoDePesquisa
from app.ia.contexto import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import ConsultaGeografica
from app.mapas.deslocamento import calcular_no_google, ponto_de
from app.mapas.erros import ErroDoGoogleMaps
from app.mapas.matriz import calcular_matriz_no_google
from app.mapas.ordem import Atividade, escolher_ordem, horarios_se_cruzam
from app.mapas.pesquisa import pesquisar_no_google
from app.servicos.locomocao_da_viagem import evitar_pedagio_no_carro

_registro = logging.getLogger("viagen.ia")
_LIMITE_DE_LUGARES = 5
_RAIO_METROS = 2000
_MEIOS = {
    "carro": "carro",
    "caminhada": "caminhada",
    "bicicleta": "bicicleta",
    "transporte_publico": "transporte público",
}


@dataclass(frozen=True)
class ResultadoDaConsulta:
    """Texto verificado e se houve chamada ao Google."""

    texto: str
    chamou_google: bool


async def aplicar_consulta(
    configuracao: Configuracao,
    contexto: ContextoDaViagem,
    consulta: ConsultaGeografica,
    *,
    pesquisar=None,
    medir=None,
    propor=None,
) -> ResultadoDaConsulta:
    """Executa no máximo uma leitura. Coordenada e dia saem do contexto autorizado."""

    if pesquisar is None:
        pesquisar = pesquisar_no_google
    if medir is None:
        medir = calcular_no_google
    if consulta.operacao == "nenhuma":
        return ResultadoDaConsulta("O contexto já responde esta solicitação.", False)
    if consulta.operacao == "pesquisar_lugares":
        return await _pesquisar(configuracao, contexto, consulta, pesquisar)
    if consulta.operacao == "medir_deslocamento":
        return await _medir(configuracao, contexto, consulta, medir)
    return await _propor(configuracao, contexto, consulta, propor or _propor_no_google)


async def _pesquisar(configuracao, contexto, consulta, pesquisar) -> ResultadoDaConsulta:
    pedido = _pedido_de_pesquisa(contexto, consulta)
    if isinstance(pedido, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(pedido, False)
    try:
        resultados = await pesquisar(configuracao, pedido)
    except ErroDoGoogleMaps:
        _registro.warning("consulta geografica operacao=%s falha=%s", consulta.operacao, "mapa")
        return ResultadoDaConsulta(_FALHA_DO_MAPA, True)
    _registrar(consulta.operacao, True)
    return ResultadoDaConsulta(_texto_dos_lugares(resultados), True)


async def _medir(configuracao, contexto, consulta, medir) -> ResultadoDaConsulta:
    dia = _dia(contexto, consulta.numero_do_dia)
    if isinstance(dia, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(dia, False)
    if consulta.transporte is None or consulta.transporte == "transporte_publico":
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(_MEIO_AUSENTE, False)
    guardado = _totais_guardados(dia, consulta.transporte)
    if guardado is not None:
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(
            _texto_do_deslocamento(dia.numero_do_dia, consulta.transporte, guardado[0], guardado[1], True),
            False,
        )
    pontos = _pontos(dia.paradas)
    if isinstance(pontos, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(pontos, False)
    try:
        trechos = await medir(
            configuracao,
            pontos[0],
            pontos[-1],
            pontos[1:-1],
            consulta.transporte,
            evitar_pedagios=evitar_pedagio_no_carro(
                consulta.transporte,
                contexto.viagem.evitar_pedagios,
            ),
            partida=None,
            incluir_linha=False,
        )
    except ErroDoGoogleMaps:
        _registro.warning("consulta geografica operacao=%s falha=%s", consulta.operacao, "mapa")
        return ResultadoDaConsulta(_FALHA_DO_MAPA, True)
    _registrar(consulta.operacao, True)
    distancia = sum(trecho.distancia_em_metros for trecho in trechos)
    tempo = sum(trecho.tempo_em_segundos for trecho in trechos)
    return ResultadoDaConsulta(
        _texto_do_deslocamento(dia.numero_do_dia, consulta.transporte, distancia, tempo, False),
        True,
    )


async def _propor(configuracao, contexto, consulta, propor) -> ResultadoDaConsulta:
    dia = _dia(contexto, consulta.numero_do_dia)
    if isinstance(dia, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(dia, False)
    if consulta.transporte is None or consulta.transporte == "transporte_publico":
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(_MEIO_AUSENTE, False)
    if len(dia.paradas) < 2:
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(
            "O dia tem menos de duas paradas. Não há sequência para comparar e nada foi gravado.",
            False,
        )
    atividades = [Atividade(parada.hora_de_inicio, parada.hora_de_fim) for parada in _ordenadas(dia.paradas)]
    if horarios_se_cruzam(atividades):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(
            "Os horários definidos não cabem numa sequência. Nenhuma ordem foi gravada.",
            False,
        )
    pontos = _pontos(dia.paradas)
    if isinstance(pontos, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(pontos, False)
    try:
        escolha = await propor(
            configuracao,
            pontos,
            consulta.transporte,
            atividades,
            evitar_pedagios=evitar_pedagio_no_carro(
                consulta.transporte or "",
                contexto.viagem.evitar_pedagios,
            ),
        )
    except CalculoDeRotaRecusado:
        _registrar(consulta.operacao, True)
        return ResultadoDaConsulta(
            "Os horários definidos não cabem no deslocamento medido. Nenhuma ordem foi gravada.",
            True,
        )
    except (ErroDoGoogleMaps, CoordenadasAusentes):
        _registro.warning("consulta geografica operacao=%s falha=%s", consulta.operacao, "mapa")
        return ResultadoDaConsulta(_FALHA_DO_MAPA, True)
    _registrar(consulta.operacao, True)
    nomes = [parada.nome_da_parada for parada in _ordenadas(dia.paradas)]
    return ResultadoDaConsulta(_texto_da_ordem(dia.numero_do_dia, nomes, escolha), True)


async def _propor_no_google(configuracao, pontos, transporte, atividades, evitar_pedagios=False):
    matriz = await calcular_matriz_no_google(
        configuracao,
        pontos,
        transporte,
        evitar_pedagios=evitar_pedagios,
        partida=None,
    )
    return escolher_ordem(atividades, matriz)


def _pedido_de_pesquisa(contexto: ContextoDaViagem, consulta: ConsultaGeografica) -> PedidoDePesquisa | str:
    texto = consulta.texto if consulta.texto else None
    if consulta.numero_do_dia is not None:
        dia = _dia(contexto, consulta.numero_do_dia)
        if isinstance(dia, str):
            return dia
    if not texto and consulta.categoria is None:
        return "Falta o texto ou a categoria da pesquisa. Nenhum lugar foi consultado."
    destino = _destino(contexto)
    parada = _referencia(contexto, consulta)
    if consulta.numero_do_dia is not None and isinstance(parada, str):
        return parada
    if isinstance(parada, ParadaDoContexto) and parada.lugar is not None:
        lugar = parada.lugar
        if lugar.latitude is not None and lugar.longitude is not None:
            return PedidoDePesquisa(
                texto=texto,
                destino=destino,
                latitude=lugar.latitude,
                longitude=lugar.longitude,
                raio_metros=_RAIO_METROS,
                categoria=consulta.categoria,
                limite=_LIMITE_DE_LUGARES,
            )
    if destino is None and not texto:
        return "Falta o destino da viagem para pesquisar. Nenhum lugar foi consultado."
    return PedidoDePesquisa(
        texto=texto,
        destino=destino,
        categoria=consulta.categoria,
        limite=_LIMITE_DE_LUGARES,
    )


def _dia(contexto: ContextoDaViagem, numero: int | None) -> DiaDoContexto | str:
    proposta = contexto.proposta
    if proposta is None or not proposta.dias:
        return "A viagem não tem um dia de roteiro para consultar."
    if numero is None:
        if len(proposta.dias) == 1:
            return proposta.dias[0]
        return "Há mais de um dia. Informe numero_do_dia. Nenhuma consulta externa foi feita."
    for dia in proposta.dias:
        if dia.numero_do_dia == numero:
            return dia
    return "O dia informado não pertence a esta viagem. Nenhuma consulta externa foi feita."


def _referencia(contexto: ContextoDaViagem, consulta: ConsultaGeografica) -> ParadaDoContexto | str | None:
    if consulta.ordem_no_dia is None:
        return None
    dia = _dia(contexto, consulta.numero_do_dia)
    if isinstance(dia, str):
        return dia
    for parada in dia.paradas:
        if parada.ordem_no_dia == consulta.ordem_no_dia:
            return parada
    return "A parada informada não pertence a este dia. Nenhuma consulta externa foi feita."


def _destino(contexto: ContextoDaViagem) -> str | None:
    if not contexto.destinos:
        return None
    return contexto.destinos[0].nome_destino


def _ordenadas(paradas: list[ParadaDoContexto]) -> list[ParadaDoContexto]:
    return sorted(paradas, key=lambda parada: parada.ordem_no_dia)


def _pontos(paradas: list[ParadaDoContexto]):
    try:
        return [
            ponto_de(
                None if parada.lugar is None else parada.lugar.latitude,
                None if parada.lugar is None else parada.lugar.longitude,
            )
            for parada in _ordenadas(paradas)
        ]
    except CoordenadasAusentes:
        return "As paradas não têm coordenadas suficientes. Nenhum deslocamento foi consultado."


def _totais_guardados(dia: DiaDoContexto, transporte: str) -> tuple[int, int] | None:
    paradas = _ordenadas(dia.paradas)
    if len(paradas) < 2:
        return None
    distancia = 0
    tempo = 0
    for parada in paradas[:-1]:
        trecho = parada.deslocamento
        if (
            trecho is None
            or trecho.transporte != transporte
            or trecho.distancia_em_metros is None
            or trecho.tempo_em_segundos is None
        ):
            return None
        distancia += trecho.distancia_em_metros
        tempo += trecho.tempo_em_segundos
    return distancia, tempo


def _texto_dos_lugares(resultados: list[ResultadoDePesquisa]) -> str:
    linhas = []
    for resultado in resultados:
        nome = resultado.nome_do_lugar.strip()
        if not nome:
            continue
        complemento = resultado.endereco_completo or resultado.cidade
        linhas.append(nome if not complemento else f"{nome} — {complemento}")
    if not linhas:
        return "A pesquisa não devolveu estabelecimento com nome utilizável. Nenhum lugar foi confirmado."
    lista = "\n".join(f"{indice}. {linha}" for indice, linha in enumerate(linhas, start=1))
    return (
        "Estes lugares vieram da pesquisa e não foram gravados no roteiro:\n"
        f"{lista}"
    )


def _texto_do_deslocamento(numero: int, transporte: str, distancia: int, tempo: int, guardado: bool) -> str:
    origem = "já gravado no roteiro" if guardado else "medido agora e não gravado"
    meio = _MEIOS[transporte]
    return (
        f"O deslocamento do dia {numero}, de {meio}, soma {distancia} metros e {tempo} segundos. "
        f"O valor está {origem}."
    )


def _texto_da_ordem(numero: int, nomes: list[str], escolha) -> str:
    atual = ", ".join(nomes)
    sugerida = ", ".join(nomes[indice] for indice in escolha.indices)
    return (
        f"Proposta para o dia {numero}. A sequência não foi gravada.\n"
        f"Ordem atual: {atual}.\n"
        f"Ordem sugerida: {sugerida}.\n"
        f"Distância atual: {escolha.distancia_atual} metros. "
        f"Distância sugerida: {escolha.distancia_sugerida} metros. "
        f"Tempo atual: {escolha.tempo_atual} segundos. "
        f"Tempo sugerido: {escolha.tempo_sugerido} segundos.\n"
        f"{escolha.justificativa}"
    )


def _registrar(operacao: str, chamou: bool) -> None:
    _registro.info("consulta geografica operacao=%s chamada=%s", operacao, chamou)


_FALHA_DO_MAPA = "A consulta ao mapa falhou. Nenhum dado novo foi confirmado nem gravado."
_MEIO_AUSENTE = (
    "Informe carro, caminhada ou bicicleta. "
    "Transporte público não é medido neste turno porque falta o instante de partida. "
    "Nenhuma consulta externa foi feita."
)
