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

import time
from dataclasses import dataclass
from urllib.parse import quote

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.localidade import PedidoDePesquisaDePontoTuristico, PontoTuristicoSaida
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES
from app.mapas.cliente import classificar_falha, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada
from app.mapas.texto import menciona_cidade, sem_acento
from app.mapas.uso import consulta_interna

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


_sem_acento = sem_acento  # fonte única em app/mapas/texto.py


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
    # I7: a busca por tecla reaproveita o contexto lido há pouco (6 h) em vez de reler a cidade a cada letra.
    em_cache = contexto_em_cache(pedido.id_google_cidade)
    retangulo = em_cache.retangulo if em_cache is not None else await retangulo_da_cidade(cliente, pedido.id_google_cidade)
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


_VALIDADE_DO_CONTEXTO_EM_SEGUNDOS = 6 * 3600
_TETO_DO_CACHE_DE_CONTEXTOS = 500
_contextos: dict[str, tuple[float, "ContextoDaCidade"]] = {}


@dataclass(frozen=True)
class ContextoDaCidade:
    """Viewport, centro, estado e país do Place ID da cidade. Uma única leitura (Essentials) serve aos quatro."""

    retangulo: tuple[float, float, float, float]
    centro: tuple[float, float] | None = None
    estado: str | None = None
    sigla_do_pais: str | None = None
    estado_sigla: str | None = None


def limpar_cache_de_contexto() -> None:
    _contextos.clear()


def contexto_em_cache(id_google_cidade: str) -> ContextoDaCidade | None:
    """O contexto lido há pouco, sem chamar o Google. Vencido ou ausente: `None`."""

    guardado = _contextos.get(id_google_cidade)
    if guardado is None:
        return None
    if time.monotonic() - guardado[0] > _VALIDADE_DO_CONTEXTO_EM_SEGUNDOS:
        _contextos.pop(id_google_cidade, None)
        return None
    return guardado[1]


async def retangulo_da_cidade(
    cliente: object,
    id_google_cidade: str,
) -> tuple[float, float, float, float]:
    """Lê o viewport da cidade. Sem esse retângulo a sugestão não é pedida.

    A mesma requisição traz centro, estado e país (campos Essentials, mesma faixa), guardados por até 6 h
    (`contexto_em_cache`, lido logo após esta chamada por quem precisa de centro/estado). É consulta interna do ViaGen: não gasta a cota diária da pessoa (U2).
    """

    endereco = f"https://places.googleapis.com/v1/places/{quote(id_google_cidade, safe='')}"
    try:
        with consulta_interna():
            resposta = await cliente.get(
                endereco, headers={"X-Goog-FieldMask": "viewport,location,addressComponents"}
            )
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
    contexto = ler_contexto(corpo)
    agora = time.monotonic()
    if len(_contextos) >= _TETO_DO_CACHE_DE_CONTEXTOS:  # m6: sem crescer sem limite; vencidos saem primeiro
        for chave in [c for c, (quando, _) in _contextos.items() if agora - quando > _VALIDADE_DO_CONTEXTO_EM_SEGUNDOS]:
            _contextos.pop(chave, None)
        while len(_contextos) >= _TETO_DO_CACHE_DE_CONTEXTOS:
            _contextos.pop(next(iter(_contextos)))
    _contextos[id_google_cidade] = (agora, contexto)
    return contexto.retangulo


def ler_contexto(corpo: object) -> ContextoDaCidade:
    """Viewport obrigatório; centro, estado e país são opcionais e nunca derrubam a leitura."""

    retangulo = ler_viewport(corpo)
    assert isinstance(corpo, dict)
    localizacao = corpo.get("location")
    centro = None
    if isinstance(localizacao, dict):
        latitude = _coordenada(localizacao.get("latitude"), 90)
        longitude = _coordenada(localizacao.get("longitude"), 180)
        if latitude is not None and longitude is not None:
            centro = (latitude, longitude)
    estado = sigla = uf = None
    componentes = corpo.get("addressComponents")
    if isinstance(componentes, list):
        for item in componentes:
            tipos = item.get("types") if isinstance(item, dict) else None
            if not isinstance(tipos, list):
                continue
            if "administrative_area_level_1" in tipos and estado is None:
                texto = item.get("longText")
                estado = texto.strip() if isinstance(texto, str) and texto.strip() else None
                curta_uf = item.get("shortText")
                uf = curta_uf.strip().upper() if isinstance(curta_uf, str) and curta_uf.strip() else None
            if "country" in tipos and sigla is None:
                curta = item.get("shortText")
                sigla = curta.strip().upper() if isinstance(curta, str) and len(curta.strip()) == 2 else None
    return ContextoDaCidade(retangulo=retangulo, centro=centro, estado=estado, sigla_do_pais=sigla, estado_sigla=uf)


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
        if cidade is not None and not menciona_cidade(ponto.local, cidade):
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
