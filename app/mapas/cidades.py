"""Autocomplete de cidades na Places API (New). Não pesquisa país e não grava."""

from app.configuracao import Configuracao
from app.esquemas.localidade import CidadeSaida, PedidoDePesquisaDeCidade
from app.mapas.cliente import classificar_falha, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada

_URL = "https://places.googleapis.com/v1/places:autocomplete"
_MASCARA = ",".join(
    (
        "suggestions.placePrediction.placeId",
        "suggestions.placePrediction.text.text",
        "suggestions.placePrediction.structuredFormat.mainText.text",
    )
)


def montar_consulta(pedido: PedidoDePesquisaDeCidade) -> dict[str, object]:
    """Monta o corpo do autocomplete. O nome do país não entra no texto."""

    return {
        "input": pedido.termo,
        "includedPrimaryTypes": ["(cities)"],
        "includedRegionCodes": [pedido.sigla_do_pais.lower()],
        "languageCode": "pt-BR",
    }


async def pesquisar_cidades(
    configuracao: Configuracao,
    pedido: PedidoDePesquisaDeCidade,
) -> list[CidadeSaida]:
    """Consulta cidades do país informado. Lista vazia é um resultado válido."""

    cliente = obter_cliente(configuracao)
    try:
        resposta = await cliente.post(
            _URL,
            headers={"X-Goog-FieldMask": _MASCARA},
            json=montar_consulta(pedido),
        )
        resposta.raise_for_status()
        corpo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_sugestoes(corpo)


def ler_sugestoes(corpo: object) -> list[CidadeSaida]:
    """Lê só previsões de lugar. Sugestão sem nome ou sem identificador fica de fora."""

    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    sugestoes = corpo.get("suggestions", [])
    if sugestoes is None:
        sugestoes = []
    if not isinstance(sugestoes, list):
        raise RespostaDoGoogleMapsInesperada()
    saida: list[CidadeSaida] = []
    vistas: set[str] = set()
    for item in sugestoes:
        cidade = _cidade(item)
        if cidade is None or cidade.id_google in vistas:
            continue
        vistas.add(cidade.id_google)
        saida.append(cidade)
    return saida


def _cidade(item: object) -> CidadeSaida | None:
    if not isinstance(item, dict):
        return None
    previsao = item.get("placePrediction")
    if not isinstance(previsao, dict):
        return None
    identificador = previsao.get("placeId")
    if not isinstance(identificador, str) or not identificador.strip():
        return None
    texto = _texto(previsao.get("text"))
    nome = _nome_principal(previsao) or texto
    if nome is None:
        return None
    return CidadeSaida(nome=nome, id_google=identificador.strip(), texto=texto)


def _nome_principal(previsao: dict[str, object]) -> str | None:
    formato = previsao.get("structuredFormat")
    if not isinstance(formato, dict):
        return None
    return _texto(formato.get("mainText"))


def _texto(valor: object) -> str | None:
    if not isinstance(valor, dict):
        return None
    texto = valor.get("text")
    if not isinstance(texto, str):
        return None
    limpo = texto.strip()
    return limpo or None
