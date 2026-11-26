"""Leitura geográfica pedida pelo assistente. Não grava lugar, trajeto nem ordem."""

import logging
import math
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, CoordenadasAusentes
from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.servicos.recomendacoes import Candidato, candidatos_da_pesquisa
from app.ia.validacao import _normalizar, cidade_da_viagem
from app.ia.prompts.saida import ConsultaGeografica
from app.mapas.deslocamento import calcular_no_google, ponto_de
from app.mapas.erros import ErroDoGoogleMaps
from app.mapas.matriz import calcular_matriz_no_google
from app.mapas.ordem import Atividade, escolher_ordem, horarios_se_cruzam
from app.mapas.pesquisa import pesquisar_no_google
from app.servicos.locomocao_da_viagem import TRANSPORTE_PADRAO

_registro = logging.getLogger("viagen.ia")
_LIMITE_DE_LUGARES = 5
_RAIO_METROS = 2000
_RAIO_MAXIMO_DO_DIA = 15000


@dataclass(frozen=True)
class ResultadoDaConsulta:
    """Texto verificado, se houve chamada ao Google e os candidatos da pesquisa (com `place_id`).

    Os candidatos ficam no servidor (`servicos/recomendacoes.py`). O modelo nunca recebe o `place_id`.
    """

    texto: str
    chamou_google: bool
    candidatos: tuple[Candidato, ...] = ()


async def pesquisar_do_assistente(configuracao, pedido):
    """Pesquisa do assistente: máscara com nota, preço e horário (sem telefone, site e foto)."""

    return await pesquisar_no_google(configuracao, pedido, para_assistente=True)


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
        # A pesquisa do assistente declara a finalidade (máscara própria, sem telefone, site e foto): o modo `legado`
        # chega aqui sem `pesquisar` e antes dependia do ramo padrão da pesquisa, removido com a rota de pesquisa.
        pesquisar = pesquisar_do_assistente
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
    candidatos = candidatos_da_pesquisa(resultados)
    return ResultadoDaConsulta(_texto_dos_lugares(candidatos), True, candidatos)


async def _medir(configuracao, contexto, consulta, medir) -> ResultadoDaConsulta:
    dia = _dia(contexto, consulta.numero_do_dia)
    if isinstance(dia, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(dia, False)
    guardado = _totais_guardados(dia, TRANSPORTE_PADRAO)
    if guardado is not None:
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(
            _texto_do_deslocamento(dia.numero_do_dia, guardado[0], guardado[1], True),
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
            TRANSPORTE_PADRAO,
            incluir_linha=False,
        )
    except ErroDoGoogleMaps:
        _registro.warning("consulta geografica operacao=%s falha=%s", consulta.operacao, "mapa")
        return ResultadoDaConsulta(_FALHA_DO_MAPA, True)
    _registrar(consulta.operacao, True)
    distancia = sum(trecho.distancia_em_metros for trecho in trechos)
    tempo = sum(trecho.tempo_em_segundos for trecho in trechos)
    return ResultadoDaConsulta(
        _texto_do_deslocamento(dia.numero_do_dia, distancia, tempo, False),
        True,
    )


async def _propor(configuracao, contexto, consulta, propor) -> ResultadoDaConsulta:
    dia = _dia(contexto, consulta.numero_do_dia)
    if isinstance(dia, str):
        _registrar(consulta.operacao, False)
        return ResultadoDaConsulta(dia, False)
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
            TRANSPORTE_PADRAO,
            atividades,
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


async def _propor_no_google(configuracao, pontos, transporte, atividades):
    matriz = await calcular_matriz_no_google(configuracao, pontos, transporte)
    return escolher_ordem(atividades, matriz)


def pedido_de_pesquisa(
    contexto: ContextoDaViagem,
    consulta: ConsultaGeografica,
    cidade: str | None = None,
    cidade_externa_aceita: bool = False,
) -> PedidoDePesquisa | str:
    """Monta a busca. `cidade`, quando é da viagem, vale mais que o texto, o dia e o primeiro destino.

    `cidade_externa_aceita` (Tarefa 12, D3): hospedagem/aeroporto em município vizinho — a busca vai à cidade pedida mesmo
    fora do roteiro; os resultados são conferidos depois pela regra de vizinhança.
    """

    return _pedido_de_pesquisa(contexto, consulta, cidade, cidade_externa_aceita)


def _pedido_de_pesquisa(
    contexto: ContextoDaViagem,
    consulta: ConsultaGeografica,
    cidade: str | None = None,
    cidade_externa_aceita: bool = False,
) -> PedidoDePesquisa | str:
    texto = consulta.texto if consulta.texto else None
    if consulta.numero_do_dia is not None:
        dia = _dia(contexto, consulta.numero_do_dia)
        if isinstance(dia, str):
            return dia
    if not texto and consulta.categoria is None:
        return "Falta o tipo de lugar ou o que pesquisar. Nenhum lugar foi consultado."
    parada = _referencia(contexto, consulta)
    if consulta.numero_do_dia is not None and isinstance(parada, str):
        return parada
    dia_da_pesquisa = _dia_da_pesquisa(contexto, consulta)
    destino = _destino_da_pesquisa(contexto, texto, dia_da_pesquisa)
    if cidade and (cidade_externa_aceita or cidade_da_viagem(contexto, cidade)):
        destino = cidade.strip()[:120]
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
    centro = None if dia_da_pesquisa is None else _centro_do_dia(dia_da_pesquisa)
    if centro is not None:
        # Sem parada de referência, a vizinhança do dia (centro e raio das atividades com coordenada).
        return PedidoDePesquisa(
            texto=texto,
            destino=destino,
            latitude=centro[0],
            longitude=centro[1],
            raio_metros=centro[2],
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


def _dia_da_pesquisa(contexto: ContextoDaViagem, consulta: ConsultaGeografica) -> DiaDoContexto | None:
    """Dia pedido; sem número, o único dia da proposta. Vários dias sem número: nenhum."""

    proposta = contexto.proposta
    if proposta is None or not proposta.dias:
        return None
    if consulta.numero_do_dia is None:
        return proposta.dias[0] if len(proposta.dias) == 1 else None
    resultado = _dia(contexto, consulta.numero_do_dia)
    return None if isinstance(resultado, str) else resultado


def _destino_da_pesquisa(
    contexto: ContextoDaViagem,
    texto: str | None,
    dia: DiaDoContexto | None,
) -> str | None:
    """Cidade da busca: a citada no texto, depois a do dia, depois o primeiro destino da viagem.

    Antes valia sempre `destinos[0]`: numa viagem com vários destinos, uma busca para o dia 5 em outra
    cidade saía no primeiro destino.
    """

    citado = _destino_citado(contexto, texto)
    if citado is not None:
        return citado
    if dia is not None:
        cidade = _cidade_do_dia(dia)
        if cidade is not None:
            return cidade
    return _destino(contexto)


def _destino_citado(contexto: ContextoDaViagem, texto: str | None) -> str | None:
    if not texto:
        return None
    normal = _normalizar(texto)
    for destino in contexto.destinos:
        for nome in (destino.cidade, destino.nome_destino):
            if nome and _normalizar(nome) in normal:
                return nome
    return None


def _cidade_do_dia(dia: DiaDoContexto) -> str | None:
    cidades = Counter(parada.cidade.strip() for parada in dia.paradas if parada.cidade and parada.cidade.strip())
    if not cidades:
        return None
    return cidades.most_common(1)[0][0]


def _centro_do_dia(dia: DiaDoContexto) -> tuple[Decimal, Decimal, int] | None:
    """Centro e raio (m) das atividades do dia que têm coordenada confiável. Nunca inventa ponto."""

    pontos = [
        (float(parada.lugar.latitude), float(parada.lugar.longitude))
        for parada in dia.paradas
        if parada.lugar is not None
        and parada.lugar.latitude is not None
        and parada.lugar.longitude is not None
    ]
    if not pontos:
        return None
    latitude = sum(ponto[0] for ponto in pontos) / len(pontos)
    longitude = sum(ponto[1] for ponto in pontos) / len(pontos)
    maior = max(_distancia_em_metros(latitude, longitude, *ponto) for ponto in pontos)
    raio = int(min(max(maior + 500, _RAIO_METROS), _RAIO_MAXIMO_DO_DIA))
    return Decimal(str(round(latitude, 6))), Decimal(str(round(longitude, 6))), raio


def _distancia_em_metros(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    raio_da_terra = 6371000.0
    delta_lat = math.radians(lat_b - lat_a)
    delta_lon = math.radians(lon_b - lon_a)
    base = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(math.radians(lat_a)) * math.cos(math.radians(lat_b)) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * raio_da_terra * math.asin(min(1.0, math.sqrt(base)))


def _dia(contexto: ContextoDaViagem, numero: int | None) -> DiaDoContexto | str:
    proposta = contexto.proposta
    if proposta is None or not proposta.dias:
        return "A viagem não tem um dia de roteiro para consultar."
    if numero is None:
        if len(proposta.dias) == 1:
            return proposta.dias[0]
        return "A viagem tem mais de um dia. Diga de qual dia você quer saber. Nenhuma consulta externa foi feita."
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


def _texto_dos_lugares(candidatos: tuple[Candidato, ...]) -> str:
    """Lista numerada só com o que a pesquisa devolveu: nome, categoria do Google e endereço.

    Nota, preço e horário não entram: a máscara paga não foi ampliada nem aproveitada (decisão pendente).
    """

    if not candidatos:
        return "A pesquisa não devolveu estabelecimento com nome utilizável. Nenhum lugar foi confirmado."
    linhas = []
    for candidato in candidatos:
        nome = candidato.nome if not candidato.categoria else f"{candidato.nome} ({candidato.categoria})"
        complemento = candidato.endereco or candidato.cidade
        linhas.append(f"{candidato.numero}. {nome if not complemento else f'{nome} — {complemento}'}")
    lista = "\n".join(linhas)
    return (
        "Estes lugares vieram da pesquisa no mapa e não foram gravados no roteiro:\n"
        f"{lista}"
    )


def _texto_do_deslocamento(numero: int, distancia: int, tempo: int, guardado: bool) -> str:
    origem = "já gravado no roteiro" if guardado else "medido agora e não gravado"
    return (
        f"O deslocamento do dia {numero}, de carro, soma {distancia} metros e {tempo} segundos. "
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
