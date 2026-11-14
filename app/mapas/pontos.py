"""Autocomplete de pontos turísticos na Places API (New). Não grava o catálogo.

O país e a cidade já escolhidos delimitam a consulta. O retângulo vem do
Place ID da cidade. Fora dele, o Google não devolve sugestão. O nome da
cidade não entra no texto digitado.

O Google aceita no máximo cinco valores em `includedPrimaryTypes` e esse
parâmetro exclui qualquer lugar cujo tipo primário fique de fora. A lista
abaixo reúne ponto turístico, museu, parque, marco histórico e local de
interesse sem categoria mais específica. Igreja, praia, zoológico, monumento,
praça e parque nacional continuam de fora quando o tipo primário é outro:
a sexta entrada seria recusada pela API.
"""

import unicodedata
from urllib.parse import quote

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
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


def _canto(valor: object) -> tuple[float | None, float | None]:
    if not isinstance(valor, dict):
        return None, None
    return _coordenada(valor.get("latitude"), 90), _coordenada(valor.get("longitude"), 180)


def _coordenada(valor: object, limite: float) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    if valor < -limite or valor > limite:
        return None
    return float(valor)


def _sem_acento(texto: str) -> str:
    normalizado = unicodedata.normalize("NFD", texto.casefold())
    return "".join(caractere for caractere in normalizado if unicodedata.category(caractere) != "Mn")


_PAISES = {_sem_acento(nome): nome for _sigla, nome in CATALOGO_DE_PAISES}


def montar_consulta(
    pedido: PedidoDePesquisaDePontoTuristico,
    retangulo: tuple[float, float, float, float],
) -> dict[str, object]:
    """Monta o autocomplete do termo, preso ao país e ao retângulo da cidade."""

    sul, oeste, norte, leste = retangulo
    return {
        "input": pedido.termo,
        "includedPrimaryTypes": list(_TIPOS),
        "includedRegionCodes": [pedido.sigla_do_pais.lower()],
        "languageCode": "pt-BR",
        "locationRestriction": {
            "rectangle": {
                "low": {"latitude": sul, "longitude": oeste},
                "high": {"latitude": norte, "longitude": leste},
            }
        },
    }


async def pesquisar_pontos(
    configuracao: Configuracao,
    pedido: PedidoDePesquisaDePontoTuristico,
) -> list[PontoTuristicoSaida]:
    """Consulta sugestões do termo dentro da cidade escolhida. Não grava lugar."""

    cliente = obter_cliente(configuracao)
    retangulo = await retangulo_da_cidade(cliente, pedido.id_google_cidade)
    try:
        resposta = await cliente.post(
            _URL,
            headers={"X-Goog-FieldMask": _MASCARA},
            json=montar_consulta(pedido, retangulo),
        )
        resposta.raise_for_status()
        corpo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_sugestoes(corpo, pedido.cidade)


async def retangulo_da_cidade(
    cliente: object,
    id_google_cidade: str,
) -> tuple[float, float, float, float]:
    """Lê o viewport da cidade. Sem esse retângulo a sugestão não é pedida."""

    endereco = f"https://places.googleapis.com/v1/places/{quote(id_google_cidade, safe='')}"
    try:
        resposta = await cliente.get(endereco, headers={"X-Goog-FieldMask": "viewport"})
        if resposta.status_code == 404:
            raise RecursoNaoEncontrado()
        resposta.raise_for_status()
        corpo = resposta.json()
    except RecursoNaoEncontrado:
        raise
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_viewport(corpo)


def ler_viewport(corpo: object) -> tuple[float, float, float, float]:
    """Lê o retângulo sul, oeste, norte e leste. Canto incompleto não vira área."""

    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    viewport = corpo.get("viewport")
    if not isinstance(viewport, dict):
        raise RespostaDoGoogleMapsInesperada()
    sul, oeste = _canto(viewport.get("low"))
    norte, leste = _canto(viewport.get("high"))
    if sul is None or oeste is None or norte is None or leste is None or sul > norte:
        raise RespostaDoGoogleMapsInesperada()
    return sul, oeste, norte, leste


def ler_sugestoes(corpo: object, cidade: str | None = None) -> list[PontoTuristicoSaida]:
    """Lê só previsões de lugar. Sugestão sem nome ou sem identificador fica de fora.

    Com o nome da cidade, o retângulo do Google não basta: ele é alinhado aos
    eixos e alcança municípios vizinhos. A sugestão só entra se o endereço
    cita essa cidade, e o limite conta só essas.
    """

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
        if cidade is not None and not _menciona_cidade(ponto.local, cidade):
            continue
        vistas.add(ponto.id_google)
        saida.append(ponto)
        if len(saida) == LIMITE_DE_PONTOS:
            break
    return saida


def _menciona_cidade(local: str | None, cidade: str) -> bool:
    """Reconhece o nome da cidade num trecho do endereço, sem pegar outro município."""

    if not local:
        return False
    esperada = _sem_acento(cidade)
    for parte in local.split(","):
        trecho = _sem_acento(parte.strip())
        if trecho == esperada or trecho.startswith(f"{esperada} - "):
            return True
    return False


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
