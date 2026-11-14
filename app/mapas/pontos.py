"""Autocomplete de pontos turísticos na Places API (New). Não grava o catálogo.

O Google aceita no máximo cinco valores em `includedPrimaryTypes` e esse
parâmetro exclui qualquer lugar cujo tipo primário fique de fora. A lista
abaixo reúne ponto turístico, museu, parque, marco histórico e local de
interesse sem categoria mais específica. Igreja, praia, zoológico, monumento,
praça e parque nacional continuam de fora quando o tipo primário é outro:
a sexta entrada seria recusada pela API.
"""

import unicodedata

from app.configuracao import Configuracao
from app.esquemas.localidade import PedidoDePesquisaDePontoTuristico, PontoTuristicoSaida
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES
from app.mapas.cliente import classificar_falha, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada

_URL = "https://places.googleapis.com/v1/places:autocomplete"
_MASCARA = ",".join(
    (
        "suggestions.placePrediction.placeId",
        "suggestions.placePrediction.text.text",
        "suggestions.placePrediction.structuredFormat.mainText.text",
        "suggestions.placePrediction.structuredFormat.secondaryText.text",
    )
)
_TIPOS = (
    "tourist_attraction",
    "museum",
    "park",
    "historical_landmark",
    "point_of_interest",
)
LIMITE_DE_PONTOS = 5


def _sem_acento(texto: str) -> str:
    normalizado = unicodedata.normalize("NFD", texto.casefold())
    return "".join(caractere for caractere in normalizado if unicodedata.category(caractere) != "Mn")


_PAISES = {_sem_acento(nome): nome for _sigla, nome in CATALOGO_DE_PAISES}


def montar_consulta(pedido: PedidoDePesquisaDePontoTuristico) -> dict[str, object]:
    """Monta o corpo do autocomplete. O nome do país não entra no texto."""

    corpo: dict[str, object] = {
        "input": pedido.termo,
        "includedPrimaryTypes": list(_TIPOS),
        "languageCode": "pt-BR",
    }
    if pedido.sigla_do_pais is not None:
        corpo["includedRegionCodes"] = [pedido.sigla_do_pais.lower()]
    return corpo


async def pesquisar_pontos(
    configuracao: Configuracao,
    pedido: PedidoDePesquisaDePontoTuristico,
) -> list[PontoTuristicoSaida]:
    """Consulta sugestões do termo. Não grava lugar e não pede o detalhe de cada uma."""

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


def ler_sugestoes(corpo: object) -> list[PontoTuristicoSaida]:
    """Lê só previsões de lugar. Sugestão sem nome ou sem identificador fica de fora."""

    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    sugestoes = corpo.get("suggestions", [])
    if sugestoes is None:
        sugestoes = []
    if not isinstance(sugestoes, list):
        raise RespostaDoGoogleMapsInesperada()
    saida: list[PontoTuristicoSaida] = []
    vistas: set[str] = set()
    for item in sugestoes:
        ponto = _ponto(item)
        if ponto is None or ponto.id_google in vistas:
            continue
        vistas.add(ponto.id_google)
        saida.append(ponto)
        if len(saida) == LIMITE_DE_PONTOS:
            break
    return saida


def _ponto(item: object) -> PontoTuristicoSaida | None:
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
    local = _texto_secundario(previsao)
    cidade, pais = _cidade_e_pais(local)
    return PontoTuristicoSaida(
        nome=nome,
        id_google=identificador.strip(),
        texto=texto,
        local=local,
        cidade=cidade,
        pais=pais,
    )


def _nome_principal(previsao: dict[str, object]) -> str | None:
    formato = previsao.get("structuredFormat")
    if not isinstance(formato, dict):
        return None
    return _texto(formato.get("mainText"))


def _texto_secundario(previsao: dict[str, object]) -> str | None:
    formato = previsao.get("structuredFormat")
    if not isinstance(formato, dict):
        return None
    return _texto(formato.get("secondaryText"))


def _texto(valor: object) -> str | None:
    if not isinstance(valor, dict):
        return None
    texto = valor.get("text")
    if not isinstance(texto, str):
        return None
    limpo = texto.strip()
    return limpo or None


def _cidade_e_pais(local: str | None) -> tuple[str | None, str | None]:
    """Preenche o país quando o último trecho está no catálogo. A cidade só entra num par."""

    if local is None:
        return None, None
    partes = [parte.strip() for parte in local.split(",") if parte.strip()]
    if len(partes) < 2:
        return None, None
    pais = _PAISES.get(_sem_acento(partes[-1]))
    if pais is None or len(partes) != 2:
        return None, pais
    return partes[0], pais
