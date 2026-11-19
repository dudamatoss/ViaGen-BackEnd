"""Pesquisa de lugares na Places API (New). Não calcula rota e não grava o catálogo."""

from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.lugar import (
    TETO_DE_CIDADE_E_PAIS,
    TETO_DO_ENDERECO,
    TETO_DO_NOME,
    CadastroDeLugar,
    aparar,
)
from app.esquemas.pesquisa_lugar import FotoDeLugar, PedidoDePesquisa, ResultadoDePesquisa
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES
from app.mapas.cliente import classificar_falha, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada

_URL_DA_BUSCA = "https://places.googleapis.com/v1/places:searchText"
_NOMES_DE_PAIS = {sigla: nome for sigla, nome in CATALOGO_DE_PAISES}
_MASCARA_DA_BUSCA = ",".join(
    (
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.addressComponents",
        "places.location",
        "places.primaryType",
        "places.types",
        "places.primaryTypeDisplayName",
        "places.rating",
        "places.userRatingCount",
        "places.priceLevel",
        "places.regularOpeningHours",
        "places.internationalPhoneNumber",
        "places.websiteUri",
        "places.photos.name",
        "places.photos.widthPx",
        "places.photos.heightPx",
    )
)
# Pesquisa do assistente (Tarefa 10, B2): decisão da responsável de ampliar para avaliação, faixa de preço e
# horário de funcionamento. Pede só o que o assistente exibe: sem telefone, site nem foto (a máscara
# completa de `_MASCARA_DA_BUSCA` os traz e não são usados aqui). Nota, número de avaliações, preço e
# horário estão na faixa de cobrança Enterprise do Text Search (Places API New); o nível da busca é o do
# campo mais caro pedido, então o custo por busca sobe em relação à máscara de identificação (Pro).
# Valores em dólar: ver a tabela oficial do Google na data da cobrança. Não são calculados aqui.
_MASCARA_DO_ASSISTENTE = ",".join(
    (
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.addressComponents",
        "places.location",
        "places.primaryType",
        "places.types",
        "places.primaryTypeDisplayName",
        "places.rating",
        "places.userRatingCount",
        "places.priceLevel",
        "places.regularOpeningHours",
    )
)
# Identificação automática de parada: só o que decide o lugar. Sem avaliação, horário, telefone,
# site nem foto, para não elevar a faixa de cobrança de cada busca (R1.4).
_MASCARA_DA_IDENTIFICACAO = ",".join(
    (
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.addressComponents",
        "places.location",
        "places.types",
        "places.primaryType",
    )
)
_MASCARA_DO_DETALHE = ",".join(
    (
        "id",
        "displayName",
        "formattedAddress",
        "addressComponents",
        "location",
        "types",
        "primaryType",
    )
)
# Categoria do ViaGen -> `includedType` da Places API (New, Tabela A). O Places casa o tipo com qualquer
# um dos tipos do lugar (não só o principal). `atividade` e `outros` não filtram por tipo: a busca fica
# só no texto. Antes `atividade`/`atracao` viravam `tourist_attraction`, que exclui bar e casa noturna.
_TIPOS = {
    "restaurante": "restaurant",
    "cafeteria": "cafe",
    "bar": "bar",
    "balada": "night_club",
    "museu": "museum",
    "parque": "park",
    "compras": "shopping_mall",
    "hospedagem": "lodging",
    "ponto_turistico": "tourist_attraction",
    "atracao": "tourist_attraction",
}
_ROTULOS = {
    "restaurante": "restaurante",
    "cafeteria": "cafeteria",
    "bar": "bar",
    "balada": "balada casa noturna",
    "museu": "museu",
    "parque": "parque",
    "compras": "compras",
    "hospedagem": "hospedagem",
    "ponto_turistico": "ponto turístico",
    "atracao": "atração",
    "atividade": "atividade",
    "outros": "lugares",
}
_PRECOS = frozenset(
    {
        "PRICE_LEVEL_FREE",
        "PRICE_LEVEL_INEXPENSIVE",
        "PRICE_LEVEL_MODERATE",
        "PRICE_LEVEL_EXPENSIVE",
        "PRICE_LEVEL_VERY_EXPENSIVE",
    }
)
_FOTOS_NO_MAXIMO = 5
_PRECISAO = Decimal("0.000001")


def montar_consulta(pedido: PedidoDePesquisa) -> dict[str, object]:
    """Monta o corpo da busca textual. A chave não entra neste dicionário."""

    texto = pedido.texto or ""
    destino = pedido.destino or ""
    if not texto and pedido.categoria:
        texto = _ROTULOS[pedido.categoria]
    if destino and destino.casefold() not in texto.casefold():
        texto = f"{texto} em {destino}".strip() if texto else destino
    corpo: dict[str, object] = {
        "textQuery": texto,
        "pageSize": pedido.limite,
        "languageCode": "pt-BR",
    }
    if pedido.categoria and pedido.categoria in _TIPOS:
        corpo["includedType"] = _TIPOS[pedido.categoria]
    if pedido.latitude is not None and pedido.longitude is not None and pedido.raio_metros is not None:
        corpo["locationBias"] = {
            "circle": {
                "center": {
                    "latitude": float(pedido.latitude),
                    "longitude": float(pedido.longitude),
                },
                "radius": float(pedido.raio_metros),
            }
        }
    return corpo


async def pesquisar_no_google(
    configuracao: Configuracao,
    pedido: PedidoDePesquisa,
    *,
    para_identificacao: bool = False,
    para_assistente: bool = False,
) -> list[ResultadoDePesquisa]:
    """Consulta a busca textual. Não grava lugar e não baixa fotografia.

    `para_identificacao` usa a máscara mínima (identificar a parada). `para_assistente` usa a máscara
    do assistente (nota, preço e horário, sem telefone, site e foto). A pesquisa do usuário segue com a
    máscara completa.
    """

    cliente = obter_cliente(configuracao)
    try:
        resposta = await cliente.post(
            _URL_DA_BUSCA,
            headers={
                "X-Goog-FieldMask": _MASCARA_DA_IDENTIFICACAO
                if para_identificacao
                else _MASCARA_DO_ASSISTENTE
                if para_assistente
                else _MASCARA_DA_BUSCA
            },
            json=montar_consulta(pedido),
        )
        resposta.raise_for_status()
        corpo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_busca(corpo)


async def detalhar_lugar(configuracao: Configuracao, id_google: str) -> CadastroDeLugar:
    """Lê só o que a tabela `lugares` pode guardar. Não pede horário, foto nem avaliação."""

    cliente = obter_cliente(configuracao)
    endereco = f"https://places.googleapis.com/v1/places/{quote(id_google, safe='')}"
    try:
        resposta = await cliente.get(
            endereco,
            headers={"X-Goog-FieldMask": _MASCARA_DO_DETALHE},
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
    return _cadastro(corpo, id_google)


def ler_busca(corpo: object) -> list[ResultadoDePesquisa]:
    """Lê a lista devolvida. Zero resultado é resultado válido, não falha.

    Sem nenhum lugar, o Places (New) responde o corpo `{}`, sem a chave `places` (confirmado com chamada real na
    bateria B, D-7). Chave ausente ou nula é lista vazia. Continua erro o que não é objeto (`[]`, texto, nulo) e
    `places` que não seja lista.
    """

    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    lugares = corpo.get("places")
    if lugares is None:
        return []
    if not isinstance(lugares, list):
        raise RespostaDoGoogleMapsInesperada()
    resultados = []
    for item in lugares:
        lugar = _resultado(item)
        if lugar is not None:
            resultados.append(lugar)
    return resultados


def _resultado(item: object) -> ResultadoDePesquisa | None:
    if not isinstance(item, dict):
        return None
    identificador = item.get("id")
    nome = _texto_nomeado(item.get("displayName"))
    if not isinstance(identificador, str) or not identificador.strip() or nome is None:
        return None
    cidade, pais, sigla = _endereco(item.get("addressComponents"))
    latitude, longitude = _par(item.get("location"))
    resultado = ResultadoDePesquisa(
        id_google=identificador.strip(),
        nome_do_lugar=nome,
        endereco_completo=_texto(item.get("formattedAddress")),
        cidade=cidade,
        pais=pais,
        sigla_do_pais=sigla,
        latitude=latitude,
        longitude=longitude,
        categoria=_categoria(item),
        avaliacao=_numero(item.get("rating")),
        quantidade_de_avaliacoes=_inteiro(item.get("userRatingCount")),
        faixa_de_preco=_preco(item.get("priceLevel")),
        horarios=_horarios(item.get("regularOpeningHours")),
        telefone=_texto(item.get("internationalPhoneNumber")),
        site=_texto(item.get("websiteUri")),
        fotografias=_fotos(item.get("photos")),
    )
    resultado._tipos = _tipos_do_google(item.get("types"))
    resultado._tipo_principal = _texto(item.get("primaryType"))
    return resultado


def _cadastro(item: object, id_esperado: str) -> CadastroDeLugar:
    if not isinstance(item, dict):
        raise RespostaDoGoogleMapsInesperada()
    identificador = item.get("id")
    nome = _texto_nomeado(item.get("displayName"))
    if identificador != id_esperado or nome is None:
        raise RespostaDoGoogleMapsInesperada()
    cidade, pais, sigla = _endereco(item.get("addressComponents"))
    latitude, longitude = _par(item.get("location"))
    cadastro = CadastroDeLugar(
        id_google=id_esperado,
        nome_do_lugar=aparar(nome, TETO_DO_NOME),
        endereco_completo=aparar(_texto(item.get("formattedAddress")), TETO_DO_ENDERECO),
        cidade=aparar(cidade, TETO_DE_CIDADE_E_PAIS),
        pais=aparar(pais, TETO_DE_CIDADE_E_PAIS),
        sigla_do_pais=sigla,
        latitude=latitude,
        longitude=longitude,
        tipo_busca="busca_de_texto_no_google",
    )
    cadastro._tipos = _tipos_do_google(item.get("types"))
    cadastro._tipo_principal = _texto(item.get("primaryType"))
    return cadastro


def _tipos_do_google(valor: object) -> list[str]:
    if not isinstance(valor, list):
        return []
    return [item.strip() for item in valor if isinstance(item, str) and item.strip()]


def _texto(valor: object) -> str | None:
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    return texto or None


def _texto_nomeado(valor: object) -> str | None:
    if not isinstance(valor, dict):
        return None
    return _texto(valor.get("text"))


def _categoria(item: dict[str, object]) -> str | None:
    exibicao = _texto_nomeado(item.get("primaryTypeDisplayName"))
    if exibicao is not None:
        return exibicao
    return _texto(item.get("primaryType"))


def _numero(valor: object) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return float(valor)


def _inteiro(valor: object) -> int | None:
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    return valor


def _preco(valor: object) -> str | None:
    if isinstance(valor, str) and valor in _PRECOS:
        return valor
    return None


def _horarios(valor: object) -> list[str] | None:
    if not isinstance(valor, dict) or not isinstance(valor.get("weekdayDescriptions"), list):
        return None
    descricoes = [item.strip() for item in valor["weekdayDescriptions"] if isinstance(item, str) and item.strip()]
    return descricoes or None


def _fotos(valor: object) -> list[FotoDeLugar]:
    if not isinstance(valor, list):
        return []
    fotos = []
    for item in valor:
        if len(fotos) == _FOTOS_NO_MAXIMO or not isinstance(item, dict):
            continue
        referencia = _texto(item.get("name"))
        if referencia is None:
            continue
        fotos.append(
            FotoDeLugar(
                referencia=referencia,
                largura=_inteiro(item.get("widthPx")),
                altura=_inteiro(item.get("heightPx")),
            )
        )
    return fotos


def _endereco(valor: object) -> tuple[str | None, str | None, str | None]:
    if not isinstance(valor, list):
        return None, None, None
    cidade = _componente(valor, ("locality", "postal_town", "administrative_area_level_2"))
    pais = _componente(valor, ("country",))
    sigla = None
    if isinstance(pais, dict):
        curta = _texto(pais.get("shortText"))
        if curta is not None and len(curta) == 2:
            sigla = curta.upper()
    nome_google = _texto(pais.get("longText")) if isinstance(pais, dict) else None
    return (
        _texto(cidade.get("longText")) if isinstance(cidade, dict) else None,
        _NOMES_DE_PAIS.get(sigla, nome_google) if sigla else nome_google,
        sigla,
    )


def _componente(componentes: list[object], tipos: tuple[str, ...]) -> dict[str, object] | None:
    for tipo in tipos:
        for item in componentes:
            marcados = item.get("types") if isinstance(item, dict) else None
            if isinstance(marcados, list) and tipo in marcados:
                return item
    return None


def _par(valor: object) -> tuple[Decimal | None, Decimal | None]:
    if not isinstance(valor, dict):
        return None, None
    latitude = _coordenada(valor.get("latitude"), Decimal(90))
    longitude = _coordenada(valor.get("longitude"), Decimal(180))
    if latitude is None or longitude is None:
        return None, None
    return latitude, longitude


def _coordenada(valor: object, limite: Decimal) -> Decimal | None:
    numero = _numero(valor)
    if numero is None:
        return None
    quantizado = Decimal(str(numero)).quantize(_PRECISAO, rounding=ROUND_HALF_UP)
    if quantizado < -limite or quantizado > limite:
        return None
    return quantizado
