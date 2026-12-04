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
from app.mapas.cliente import classificar_falha, enviar, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada
from app.mapas.texto import sem_acento
from app.mapas.tipos import BALADA, BAR, HOSPEDAGEM
from app.mapas.uso import consulta_interna

_URL_DA_BUSCA = "https://places.googleapis.com/v1/places:searchText"
_NOMES_DE_PAIS = {sigla: nome for sigla, nome in CATALOGO_DE_PAISES}
# Pesquisa do assistente (Tarefa 10, B2): decisão da responsável de ampliar para avaliação, faixa de preço e
# horário de funcionamento. Pede só o que o assistente exibe: sem telefone, site nem foto (a busca de identificação
# também não os pede). Nota, número de avaliações, preço e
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
        # Tarefa 16 (M1): `websiteUri` está na mesma faixa de cobrança Enterprise do Text Search que nota, preço e horário
        # (docs do Google: campos Enterprise); a faixa da busca NÃO muda. Serve de link oficial quando não há busca web.
        "places.websiteUri",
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
# T18 (R2, autorizada pela responsável): a identificação feita PELA GERAÇÃO também pede o horário de funcionamento
# (`regularOpeningHours`, faixa Enterprise do Text Search: o custo por busca sobe de Pro para Enterprise). Serve para
# detectar conflito de funcionamento com dado verificado. As demais identificações (confirmação, cálculo de deslocamento)
# seguem com a máscara mínima. Valores em dólar: tabela oficial do Google na data da cobrança; não são calculados aqui.
_MASCARA_DA_GERACAO = _MASCARA_DA_IDENTIFICACAO + ",places.regularOpeningHours"


def _mascara_da_busca(pedido: PedidoDePesquisa, para_identificacao: bool) -> str:
    if not para_identificacao:
        return _MASCARA_DO_ASSISTENTE
    return _MASCARA_DA_GERACAO if getattr(pedido, "com_horario", False) else _MASCARA_DA_IDENTIFICACAO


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
# Categoria do ViaGen -> família de tipos do Google (Places API New, Tabelas A e B). O `includedType` do Text Search
# só aceita tipos da Tabela A e compara com o tipo PRINCIPAL do lugar: o Museu Nacional do Azulejo tem `museum`
# em `types`, mas o principal é `art_museum` (Tabela B), e `includedType=museum` devolvia zero (prova real da
# Tarefa 10, B4.4). Por isso a busca NÃO envia `includedType`: o texto traz a categoria e o servidor filtra o
# resultado pela família abaixo (`filtrar_por_categoria`). Sem família (`ponto_turistico`, `atracao`,
# `atividade`, `outros`) não há filtro de tipo, só a exclusão de hospedagem.
_FAMILIAS: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {
    # categoria: (tipos exatos, sufixos aceitos)
    "museu": (frozenset({"museum", "art_museum", "history_museum", "art_gallery"}), ("_museum",)),
    "bar": (BAR, ("_bar", "_pub")),
    "balada": (BALADA, ()),
    "restaurante": (
        frozenset({"restaurant", "steak_house", "bistro", "diner", "food_court", "gastropub", "buffet_restaurant"}),
        ("_restaurant",),
    ),
    "cafeteria": (
        frozenset(
            {"cafe", "coffee_shop", "coffee_stand", "coffee_roastery", "cafeteria", "tea_house", "cat_cafe",
             "dog_cafe", "bakery", "pastry_shop", "cake_shop", "dessert_shop"}
        ),
        ("_cafe",),
    ),
    "parque": (
        frozenset(
            {"park", "national_park", "state_park", "city_park", "dog_park", "garden", "botanical_garden",
             "picnic_ground", "hiking_area", "nature_preserve", "wildlife_park", "wildlife_refuge"}
        ),
        ("_park",),
    ),
    "compras": (
        frozenset({"shopping_mall", "department_store", "market", "farmers_market", "flea_market", "store",
                   "supermarket", "hypermarket", "grocery_store", "gift_shop"}),
        ("_store",),
    ),
    "hospedagem": (HOSPEDAGEM, ()),
    # Tarefa 12: aeroporto de chegada/saída. Tipos da Tabela A/B do Places (airport e international_airport).
    "aeroporto": (frozenset({"airport", "international_airport"}), ("_airport",)),
}
_HOSPEDAGEM = _FAMILIAS["hospedagem"][0]
# Tipos que o sufixo da família aceitaria sem ser da categoria (lanchonete não é bar, lan house não é cafeteria,
# parque de diversões não é parque).
_EXCLUIDOS = {
    "bar": frozenset({"snack_bar"}),
    "cafeteria": frozenset({"internet_cafe"}),
    "parque": frozenset({"amusement_park"}),
}
# Palavras (sem acento, minúsculas) que são a própria categoria: texto assim é busca genérica, nunca nome de lugar.
_PALAVRAS_DA_CATEGORIA = {
    "museu": {"museu", "museus"},
    "bar": {"bar", "bares", "pub", "pubs", "boteco", "botecos"},
    "balada": {"balada", "baladas", "boate", "boates", "clube", "clubes", "nightclub"},
    "restaurante": {"restaurante", "restaurantes"},
    "cafeteria": {"cafeteria", "cafeterias", "cafe", "cafes"},
    "parque": {"parque", "parques", "jardim", "jardins"},
    "compras": {"compras", "shopping", "shoppings", "loja", "lojas"},
    "hospedagem": {"hospedagem", "hotel", "hoteis", "hostel", "hostels", "pousada", "pousadas"},
    "aeroporto": {"aeroporto", "aeroportos", "airport"},
    "ponto_turistico": {"turismo", "turistico", "turisticos"},
    "atracao": {"atracao", "atracoes"},
    "atividade": {"atividade", "atividades", "passeio", "passeios"},
}
_PLURAIS_DE_CATEGORIA = frozenset(
    {"museus", "bares", "pubs", "botecos", "baladas", "boates", "clubes", "restaurantes", "cafeterias", "cafes",
     "parques", "jardins", "shoppings", "lojas", "hoteis", "hostels", "pousadas", "aeroportos", "atracoes", "atividades", "passeios"}
)


_sem_acento = sem_acento  # fonte única em app/mapas/texto.py
_ROTULOS = {
    "restaurante": "restaurante",
    "cafeteria": "cafeteria",
    "bar": "bar",
    "balada": "balada casa noturna",
    "museu": "museu",
    "parque": "parque",
    "compras": "compras",
    "hospedagem": "hospedagem",
    "aeroporto": "aeroporto",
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


# Palavra que entra no texto da busca por NOME com categoria forte (hospedagem vira "hotel", que o Google entende melhor).
_ROTULO_DA_BUSCA_POR_NOME = {"hospedagem": "hotel", "aeroporto": "aeroporto"}


class PedidoDeIdentificacao(PedidoDePesquisa):
    """Busca interna de identificação de parada. Subclasse privada: não aparece na API nem no OpenAPI.

    Acrescenta o idioma da resposta e o código de região (sigla do país do destino). O viés geográfico usa os
    campos de coordenada e raio que o pedido da pesquisa já tem.
    """

    idioma: str | None = None
    codigo_de_regiao: str | None = None
    com_horario: bool = False  # T18/R2: só a identificação da geração pede `regularOpeningHours`


def montar_consulta(pedido: PedidoDePesquisa) -> dict[str, object]:
    """Monta o corpo da busca textual. A chave não entra neste dicionário."""

    texto = pedido.texto or ""
    destino = pedido.destino or ""
    if not texto and pedido.categoria:
        texto = _ROTULOS[pedido.categoria]
    elif texto and busca_por_categoria(pedido) and pedido.categoria in _FAMILIAS and not _cita_a_categoria(texto, pedido.categoria):
        # Texto genérico + categoria ("bar" + "jazz"): o rótulo da categoria entra no texto, porque o tipo não é
        # mais enviado e sem ele a busca gastaria os resultados em outras categorias.
        texto = f"{_ROTULOS[pedido.categoria]} {texto}"
    elif texto and pedido.categoria in _ROTULO_DA_BUSCA_POR_NOME and not _cita_a_categoria(texto, pedido.categoria):
        # D5: busca por NOME com categoria forte ("Leblon", "Santa Teresa", "Galeão", "Copacabana Palace"): o Google devolvia só
        # o próprio bairro/localidade e o filtro de tipo esvaziava tudo. A categoria entra no texto ("hotel Leblon em Rio de
        # Janeiro"); nome que já a cita ("Hotel Fasano Rio", "Aeroporto Internacional do Galeão") segue como está.
        texto = f"{_ROTULO_DA_BUSCA_POR_NOME[pedido.categoria]} {texto}"
    if destino and destino.casefold() not in texto.casefold():
        texto = f"{texto} em {destino}".strip() if texto else destino
    corpo: dict[str, object] = {
        "textQuery": texto,
        "pageSize": pedido.limite,
        "languageCode": getattr(pedido, "idioma", None) or "pt-BR",
    }
    if getattr(pedido, "codigo_de_regiao", None):
        corpo["regionCode"] = pedido.codigo_de_regiao  # type: ignore[attr-defined]
    # Sem `includedType`: ver o comentário de `_FAMILIAS`. O filtro por categoria é do servidor. `regionCode` só
    # na identificação (sigla do país do destino); a pesquisa da pessoa e a do assistente seguem sem ele.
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


def _cita_a_categoria(texto: str, categoria: str) -> bool:
    palavras = set(_sem_acento(texto).split())
    return bool(palavras & _PALAVRAS_DA_CATEGORIA.get(categoria, set())) or _sem_acento(_ROTULOS[categoria]) in _sem_acento(texto)


def _texto_generico(texto: str | None) -> bool:
    """True quando o texto é um tipo ou assunto ("jazz", "música ao vivo", "bares", "Museu") e não o nome de um lugar.

    Nome próprio = palavra com inicial maiúscula depois da primeira ("Museu do Azulejo", "Bar do Zé") ou uma palavra
    única capitalizada ("Skye"). Palavra única que é rótulo ou sinônimo de categoria ("Museu", "Bares") e texto que
    começa por um plural de categoria ("bares no Bairro Alto") são genéricos. Na dúvida é nome: busca por nome não é
    filtrada por família (mas nunca devolve hospedagem para outra categoria).
    """

    palavras = (texto or "").split()
    if not palavras:
        return True
    primeira = _sem_acento(palavras[0]).strip(".,;:!?")
    if len(palavras) == 1:
        if any(primeira in conjunto for conjunto in _PALAVRAS_DA_CATEGORIA.values()):
            return True
        return not palavras[0][:1].isupper()
    if primeira in _PLURAIS_DE_CATEGORIA:
        return True
    return not any(palavra[:1].isupper() for palavra in palavras[1:])


def busca_por_categoria(pedido: PedidoDePesquisa) -> bool:
    """A busca é por categoria (e não por nome de lugar): há categoria e o texto, se existe, é genérico."""

    return pedido.categoria is not None and _texto_generico(pedido.texto)


def _na_familia(tipo: str, familia: tuple[frozenset[str], tuple[str, ...]]) -> bool:
    exatos, sufixos = familia
    return tipo in exatos or any(tipo.endswith(sufixo) for sufixo in sufixos)


def _aceito(resultado: ResultadoDePesquisa, categoria: str) -> bool:
    return categoria_aceita(categoria, resultado.tipo_principal, list(resultado.tipos))


def categoria_aceita(categoria: str, principal: str | None, tipos: list[str]) -> bool:
    """O lugar (tipo principal e tipos do Google) é da categoria? A MESMA regra do filtro da busca e da validação do plano
    (hotel/aeroporto): duas regras diferentes deixavam passar na busca o que o plano depois recusava (reteste da bateria real).
    Sem tipo nenhum: o Google não disse, não há como julgar e não se descarta."""

    if principal is None and not tipos:
        return True  # o Google não disse o tipo: não há como julgar, não se descarta
    todos = [principal, *tipos] if principal else tipos
    hospedagem = principal in _HOSPEDAGEM or "lodging" in tipos
    familia = _FAMILIAS.get(categoria)
    if familia is None:
        return categoria == "hospedagem" or not hospedagem  # sem família: só a hospedagem é excluída
    if categoria == "hospedagem":
        return any(_na_familia(tipo, familia) for tipo in todos)
    if principal in _HOSPEDAGEM:
        return False  # hospedagem (inclusive rv_park e mobile_home_park) nunca é de outra categoria
    excluidos = _EXCLUIDOS.get(categoria, frozenset())
    if principal is not None and principal in excluidos:
        return False
    if principal is not None and _na_familia(principal, familia):
        return True  # restaurante com `lodging` só secundário continua sendo restaurante
    return not hospedagem and any(_na_familia(tipo, familia) and tipo not in excluidos for tipo in tipos)


def filtrar_por_categoria(resultados: list[ResultadoDePesquisa], pedido: PedidoDePesquisa) -> list[ResultadoDePesquisa]:
    """Mantém só o que é da categoria pedida (busca por categoria). Busca por nome passa inteira.

    O filtro é do servidor: usa `primaryType`/`types` que já vêm na máscara. Esvaziar tudo é "sem resultado", nunca
    resultado de outra categoria. Hospedagem só aparece quando a categoria é hospedagem.
    """

    if not busca_por_categoria(pedido):
        if pedido.categoria in ("aeroporto", "hospedagem"):
            # Busca por NOME ("Galeão") com categoria forte: o plano só aceita hotel/aeroporto de verdade, então o filtro
            # de tipo vale também aqui (senão um "Galeão" qualquer passava na busca e o plano o recusava depois).
            return [resultado for resultado in resultados if _aceito(resultado, pedido.categoria)]
        if pedido.categoria is not None and pedido.categoria != "hospedagem":
            # Busca por nome com outra categoria: sem filtro de família (o nome manda), mas um lugar cujo tipo
            # principal é de hospedagem não responde a "bar", "museu"… ("bar perto do Hotel X" não lista o hotel).
            return [r for r in resultados if r.tipo_principal not in _HOSPEDAGEM]
        return list(resultados)
    return [resultado for resultado in resultados if _aceito(resultado, pedido.categoria)]  # type: ignore[arg-type]


def corpo_para_log(pedido: PedidoDePesquisa) -> dict[str, object]:
    """O corpo enviado ao Google, para diagnóstico: sem chave, texto cortado e coordenadas a 2 casas."""

    corpo = montar_consulta(pedido)
    corpo["textQuery"] = str(corpo.get("textQuery", ""))[:80]
    bias = corpo.get("locationBias")
    if isinstance(bias, dict):
        circulo = bias["circle"]  # type: ignore[index]
        centro = circulo["center"]
        corpo["locationBias"] = {
            "circle": {
                "center": {"latitude": round(centro["latitude"], 2), "longitude": round(centro["longitude"], 2)},
                "radius": circulo["radius"],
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

    A finalidade é obrigatória: `para_identificacao` usa a máscara mínima (identificar a parada) e
    `para_assistente` usa a máscara do assistente (nota, preço e horário, sem telefone, site e foto). Não há
    mais pesquisa de usuário com a máscara completa (a rota `POST /lugares/pesquisa` foi aposentada).
    """

    if not (para_identificacao or para_assistente):
        raise ValueError("informe a finalidade da pesquisa: para_identificacao ou para_assistente")

    cliente = obter_cliente(configuracao)
    try:
        resposta = await enviar(
            cliente,
            "post",
            _URL_DA_BUSCA,
            tipo="places_texto",
            repetir=para_identificacao,  # a pessoa espera a pesquisa do assistente: sem repetição escondida
            headers={"X-Goog-FieldMask": _mascara_da_busca(pedido, para_identificacao)},
            json=montar_consulta(pedido),
        )
        resposta.raise_for_status()
        corpo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_busca(corpo)


_URL_DO_AUTOCOMPLETE = "https://places.googleapis.com/v1/places:autocomplete"
_MASCARA_DO_AUTOCOMPLETE = ",".join(
    (
        "suggestions.placePrediction.placeId",
        "suggestions.placePrediction.text.text",
        "suggestions.placePrediction.structuredFormat.mainText.text",
        "suggestions.placePrediction.types",
    )
)


class SugestaoDeLugar:
    """Previsão do autocomplete: Place ID, nome principal e tipos. Sem coordenada (vem do detalhe)."""

    __slots__ = ("id_google", "nome", "tipos")

    def __init__(self, id_google: str, nome: str, tipos: list[str]) -> None:
        self.id_google = id_google
        self.nome = nome
        self.tipos = tipos


async def autocompletar_lugar(
    configuracao: Configuracao,
    texto: str,
    *,
    idioma: str,
    sigla_do_pais: str | None,
    latitude: float | None,
    longitude: float | None,
    raio_metros: int,
    limite: int = 5,
) -> list[SugestaoDeLugar]:
    """Autocomplete de estabelecimento com viés geográfico: tolera erro de digitação ("Coliseo").

    Consulta interna da resolução de lugares: não gasta a cota diária da pessoa (U2). Devolve só Place ID, nome
    e tipos; a coordenada vem do detalhe, que o chamador valida como qualquer outro candidato.
    """

    corpo: dict[str, object] = {"input": texto[:200], "languageCode": idioma}
    if sigla_do_pais:
        corpo["includedRegionCodes"] = [sigla_do_pais.lower()]
    if latitude is not None and longitude is not None:
        corpo["locationBias"] = {
            "circle": {"center": {"latitude": latitude, "longitude": longitude}, "radius": float(raio_metros)}
        }
    cliente = obter_cliente(configuracao)
    try:
        with consulta_interna():
            resposta = await enviar(
                cliente,
                "post",
                _URL_DO_AUTOCOMPLETE,
                tipo="places_autocomplete",
                headers={"X-Goog-FieldMask": _MASCARA_DO_AUTOCOMPLETE},
                json=corpo,
            )
        resposta.raise_for_status()
        dados = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    if not isinstance(dados, dict):
        raise RespostaDoGoogleMapsInesperada()
    sugestoes = dados.get("suggestions")
    if sugestoes is None:
        return []
    if not isinstance(sugestoes, list):
        raise RespostaDoGoogleMapsInesperada()
    saida: list[SugestaoDeLugar] = []
    for item in sugestoes:
        previsao = item.get("placePrediction") if isinstance(item, dict) else None
        if not isinstance(previsao, dict):
            continue
        identificador = _texto(previsao.get("placeId"))
        nome = _texto_nomeado((previsao.get("structuredFormat") or {}).get("mainText")) or _texto_nomeado(
            previsao.get("text")
        )
        if identificador is None or nome is None:
            continue
        saida.append(SugestaoDeLugar(identificador, nome, _tipos_do_google(previsao.get("types"))))
        if len(saida) == limite:
            break
    return saida


async def horarios_do_lugar(configuracao: Configuracao, id_google: str) -> list[str] | None:
    """Horário de funcionamento (7 linhas, pt-BR) de um Place ID. Só a geração usa (R2): serve a detectar dia fechado.

    Leitura de detalhe só com `regularOpeningHours` (faixa Enterprise). Falha ou lugar sem horário devolve `None`/erro de mapas."""

    cliente = obter_cliente(configuracao)
    endereco = f"https://places.googleapis.com/v1/places/{quote(id_google, safe='')}?languageCode=pt-BR"
    try:
        resposta = await enviar(
            cliente, "get", endereco, tipo="places_detalhe", headers={"X-Goog-FieldMask": "id,regularOpeningHours,location"}
        )
        if resposta.status_code == 404:
            return None
        resposta.raise_for_status()
        corpo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    _guardar_coordenada(configuracao, id_google, corpo.get("location"))
    return _horarios(corpo.get("regularOpeningHours"))


def _guardar_coordenada(configuracao: Configuracao, id_google: str, local: object) -> None:
    """Coordenada do ponto, vinda do mesmo detalhe do horário, só em memória (mesma validade do cache de horários)."""

    from app.mapas.cache import cache_de_coordenadas

    if not isinstance(local, dict):
        return
    latitude, longitude = _numero(local.get("latitude")), _numero(local.get("longitude"))
    if latitude is None or longitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return
    cache_de_coordenadas.guardar(id_google, (latitude, longitude), float(getattr(configuracao, "viagen_google_cache_segundos", 21600)))


async def detalhar_lugar(configuracao: Configuracao, id_google: str) -> CadastroDeLugar:
    """Lê só o que a tabela `lugares` pode guardar. Não pede horário, foto nem avaliação."""

    cliente = obter_cliente(configuracao)
    endereco = f"https://places.googleapis.com/v1/places/{quote(id_google, safe='')}"
    try:
        resposta = await enviar(
            cliente,
            "get",
            endereco,
            tipo="places_detalhe",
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
    return rotulo_do_tipo(_texto(item.get("primaryType")), estrito=True)


_ROTULOS_DE_TIPO = {
    "tourist_attraction": "ponto turístico", "cafe": "café", "coffee_shop": "café", "restaurant": "restaurante", "bar": "bar",
    "museum": "museu", "park": "parque", "church": "igreja", "hotel": "hotel", "lodging": "hospedagem", "bakery": "padaria",
    "art_gallery": "galeria de arte", "shopping_mall": "shopping", "market": "mercado", "night_club": "casa noturna",
    "historical_landmark": "marco histórico", "cultural_landmark": "marco cultural", "natural_feature": "atração natural",
    "historical_place": "local histórico", "beach": "praia", "plaza": "praça", "zoo": "zoológico", "aquarium": "aquário",
    "monument": "monumento", "store": "loja", "pub": "bar", "pizza_restaurant": "pizzaria", "brazilian_restaurant": "restaurante brasileiro",
    "seafood_restaurant": "restaurante de frutos do mar", "fast_food_restaurant": "lanchonete", "ice_cream_shop": "sorveteria",
}


def rotulo_do_tipo(tipo: str | None, estrito: bool = False) -> str | None:
    """Tipo do Google em português para a pessoa ler. `estrito` (o `primaryType` cru): fora do dicionário = nulo ("library",
    "stadium"). Sem `estrito` (texto já exibido, possivelmente o nome de exibição do Google): só some o que tem cara de código."""

    if not tipo:
        return None
    if tipo in _ROTULOS_DE_TIPO:
        return _ROTULOS_DE_TIPO[tipo]
    if estrito:
        return None
    return None if "_" in tipo or (tipo.isascii() and tipo.isalpha() and tipo.islower() and tipo not in _PALAVRAS_EM_PT) else tipo


_PALAVRAS_EM_PT = frozenset({"restaurante", "museu", "parque", "igreja", "hotel", "bar", "padaria", "praia", "mercado", "loja", "pousada", "teatro", "cinema", "hostel", "monumento", "farmacia"})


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
