"""Escolhe um lugar já devolvido pelo Google sem inventar coordenada.

A geração e o cálculo usam estas regras quando a parada ainda não tem
o par de coordenadas. Atividade genérica não entra na busca.
"""

import unicodedata
from decimal import Decimal

from app.esquemas.lugar import CadastroDeLugar
from app.esquemas.parada import TIPOS_COM_LUGAR, TIPOS_SEM_LUGAR
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.modelos.destino import Destino
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino

Retangulo = tuple[float, float, float, float]


class EscolhaAmbiguo:
    """Mais de um Place ID combina com a parada. Nenhum deles é escolhido."""


AMBIGUO = EscolhaAmbiguo()


_GENERICAS = frozenset(
    {
        "almoco",
        "jantar",
        "cafe",
        "lanche",
        "brunch",
        "pausa",
        "descanso",
        "caminhada",
        "passeio",
        "livre",
    }
)
_INICIOS_GENERICOS = (
    "almoco",
    "jantar",
    "lanche",
    "brunch",
    "pausa",
    "descanso",
    "caminhada",
    "tempo livre",
    "manha livre",
    "tarde livre",
    "noite livre",
    "check-in",
    "check-out",
    "check in",
    "check out",
    "traslado",
    "deslocamento",
    "passeio pela",
    "passeio pelo",
    "passeio a pe",
    "volta ao hotel",
    "retorno ao hotel",
    "cafe da manha",
    "cafe da tarde",
)


# Fonte única dos tipos (esquema da parada): sem estabelecimento nunca recebem lugar nem marcador.
_SEM_LUGAR = TIPOS_SEM_LUGAR
_COM_LUGAR = TIPOS_COM_LUGAR


def dispensa_lugar(tipo: str | None, nome: str | None) -> bool:
    """A parada não precisa de lugar. Com tipo, o tipo decide; sem tipo (parada antiga), vale a regra legada."""

    if tipo in _SEM_LUGAR:
        return True
    if tipo in _COM_LUGAR:
        return False
    return eh_atividade_generica(nome)


def exige_lugar(tipo: str | None, nome: str | None) -> bool:
    return not dispensa_lugar(tipo, nome)


_TIPOS_DE_RESTAURANTE = frozenset(
    {
        "restaurant",
        "food",
        "cafe",
        "coffee_shop",
        "bakery",
        "bar",
        "pub",
        "meal_takeaway",
        "meal_delivery",
        "ice_cream_shop",
        "food_court",
        "bar_and_grill",
        "steak_house",
        "sandwich_shop",
        "pizza_restaurant",
    }
)
_TIPOS_DE_HOSPEDAGEM = frozenset(
    {
        "lodging",
        "hotel",
        "hostel",
        "bed_and_breakfast",
        "guest_house",
        "inn",
        "motel",
        "resort_hotel",
        "extended_stay_hotel",
        "cottage",
        "campground",
        "farmstay",
        "private_guest_room",
        "japanese_inn",
    }
)
_TIPOS_DE_ATRACAO = frozenset(
    {
        "tourist_attraction",
        "museum",
        "art_gallery",
        "art_museum",
        "history_museum",
        "park",
        "city_park",
        "national_park",
        "state_park",
        "garden",
        "botanical_garden",
        "church",
        "place_of_worship",
        "hindu_temple",
        "mosque",
        "synagogue",
        "amusement_park",
        "water_park",
        "aquarium",
        "zoo",
        "wildlife_park",
        "wildlife_refuge",
        "stadium",
        "library",
        "natural_feature",
        "landmark",
        "historical_landmark",
        "historical_place",
        "cultural_landmark",
        "cultural_center",
        "monument",
        "sculpture",
        "plaza",
        "fountain",
        "castle",
        "bridge",
        "observation_deck",
        "visitor_center",
        "tourist_information_center",
        "performing_arts_theater",
        "opera_house",
        "concert_hall",
        "amphitheatre",
        "hiking_area",
        "beach",
        "marina",
        "market",
        "city_hall",
    }
)


def tipo_do_google_compativel(tipo: str | None, tipos: list[str] | None) -> bool:
    """O tipo do Google confirma o tipo da parada. Só vale para atração, restaurante e hospedagem.

    `tipos` nulo significa "não sei" (lugar já gravado não guarda tipos): nada é recusado por isto.
    Lista presente (mesmo vazia) é exigida. Nome parecido não basta: o Google precisa classificar o
    lugar como estabelecimento do tipo pedido.
    """

    if tipo not in _COM_LUGAR or tipos is None:
        return True
    conjunto = set(tipos)
    if tipo == "restaurante":
        return bool(conjunto & _TIPOS_DE_RESTAURANTE) or any(t.endswith("_restaurant") for t in conjunto)
    if tipo == "hospedagem":
        return bool(conjunto & _TIPOS_DE_HOSPEDAGEM) or any(
            t.endswith(("_hotel", "_lodging", "_hostel")) for t in conjunto
        )
    return bool(conjunto & _TIPOS_DE_ATRACAO)


def eh_atividade_generica(nome: str | None) -> bool:
    """Refeição, pausa ou passeio sem estabelecimento. Não vira o primeiro resultado."""

    normal = normalizar(nome)
    if not normal or normal in _GENERICAS:
        return True
    return any(normal == inicio or normal.startswith(f"{inicio} ") for inicio in _INICIOS_GENERICOS)


def normalizar(texto: str | None) -> str:
    if not texto:
        return ""
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(letra for letra in decomposto if not unicodedata.combining(letra))
    return " ".join(sem_acento.casefold().split())


def compativel(esquerda: str | None, direita: str | None) -> bool:
    """Nome ou cidade iguais, ou um contido no outro quando os dois são específicos."""

    primeira = normalizar(esquerda)
    segunda = normalizar(direita)
    if not primeira or not segunda:
        return False
    if primeira == segunda:
        return True
    menor, maior = sorted((primeira, segunda), key=len)
    if len(menor) >= 4 and menor in maior:
        return True
    tokens_menores = menor.split()
    tokens_maiores = set(maior.replace("-", " ").split())
    return bool(tokens_menores) and all(len(token) >= 4 and token in tokens_maiores for token in tokens_menores)


def menciona_cidade(texto: str | None, cidade: str) -> bool:
    """Reconhece a cidade num trecho do endereço, sem pegar outro município."""

    if not texto:
        return False
    esperada = normalizar(cidade)
    if not esperada:
        return False
    for parte in texto.split(","):
        trecho = normalizar(parte)
        if trecho == esperada or trecho.startswith(f"{esperada} - "):
            return True
    return False


def dentro_do_retangulo(latitude: Decimal, longitude: Decimal, retangulo: Retangulo) -> bool:
    sul, oeste, norte, leste = retangulo
    lat = float(latitude)
    lng = float(longitude)
    if lat < sul or lat > norte:
        return False
    if oeste <= leste:
        return oeste <= lng <= leste
    return lng >= oeste or lng <= leste


def destino_da_parada(parada: Parada, destinos: list[Destino]) -> Destino | EscolhaAmbiguo | None:
    """Destino cuja cidade combina com a parada. Cidades diferentes ficam de fora."""

    compativeis = []
    for destino in destinos:
        nomes = [destino.cidade or "", destino.nome_destino]
        if not any(compativel(nome, parada.cidade) for nome in nomes):
            continue
        if destino.pais and parada.pais and not compativel(destino.pais, parada.pais):
            continue
        compativeis.append(destino)
    if not compativeis:
        return None
    identificadores = {destino.id_google_cidade for destino in compativeis if destino.id_google_cidade}
    if len(compativeis) == 1 or len(identificadores) <= 1:
        return compativeis[0]
    return AMBIGUO


def ponto_da_parada(
    parada: Parada,
    pontos: list[PontoDestino],
    destinos: dict[object, Destino],
) -> PontoDestino | EscolhaAmbiguo | None:
    """Place ID escolhido no destino quando nome e cidade combinam uma vez."""

    achados: list[PontoDestino] = []
    for ponto in pontos:
        destino = destinos.get(ponto.id_do_destino)
        if destino is None:
            continue
        if destino_da_parada(parada, [destino]) is None:
            continue
        cidade = ponto.cidade or destino.cidade or destino.nome_destino
        if cidade and not compativel(cidade, parada.cidade) and not compativel(
            destino.nome_destino,
            parada.cidade,
        ):
            continue
        if ponto.pais and parada.pais and not compativel(ponto.pais, parada.pais):
            continue
        if not compativel(ponto.nome, parada.nome_da_parada):
            continue
        achados.append(ponto)
    identificadores = {ponto.id_google for ponto in achados}
    if len(identificadores) == 1:
        return achados[0]
    if identificadores:
        return AMBIGUO
    return None


_TIPOS_DE_AREA = frozenset(
    {
        "locality",
        "country",
        "postal_code",
        "postal_town",
        "administrative_area_level_1",
        "administrative_area_level_2",
        "administrative_area_level_3",
        "administrative_area_level_4",
        "administrative_area_level_5",
        "administrative_area_level_6",
        "administrative_area_level_7",
    }
)


# O Google marca todo estabelecimento ou ponto de interesse com ao menos um destes tipos.
_TIPOS_DE_PONTO = frozenset({"point_of_interest", "establishment", "tourist_attraction"})


def e_area_administrativa(tipos: list[str] | None) -> bool:
    """Cidade, região ou país nunca é ponto exato, mesmo com tipo de ponto de interesse.

    Uma cidade turística (locality + tourist_attraction) continua sendo a cidade. A
    exceção do ponto de interesse vale só para colloquial_area e para `political`,
    que o Google também põe em parques e bairros. Sem tipos, nada é recusado.
    """

    if not tipos:
        return False
    conjunto = set(tipos)
    if conjunto & _TIPOS_DE_AREA:
        return True
    if conjunto & _TIPOS_DE_PONTO:
        return False
    if "colloquial_area" in conjunto:
        return True
    # Só "political" (com ou sem "geocode"): área sem tipo mais específico.
    return "political" in conjunto and conjunto <= {"political", "geocode"}


def lugar_aceito(
    *,
    nome: str,
    endereco: str | None,
    cidade: str | None,
    pais: str | None,
    latitude: Decimal | None,
    longitude: Decimal | None,
    parada: Parada,
    retangulo: Retangulo | None,
    exigir_nome: bool,
    tipos: list[str] | None = None,
) -> bool:
    """Coordenada só entra se o lugar estiver na cidade da parada."""

    if latitude is None or longitude is None:
        return False
    if e_area_administrativa(tipos):
        return False
    if not tipo_do_google_compativel(getattr(parada, "tipo_da_parada", None), tipos):
        return False
    if exigir_nome and not compativel(nome, parada.nome_da_parada):
        return False
    if pais and parada.pais and not compativel(pais, parada.pais):
        return False
    if retangulo is not None:
        return dentro_do_retangulo(latitude, longitude, retangulo)
    return (
        menciona_cidade(endereco, parada.cidade)
        or menciona_cidade(cidade, parada.cidade)
        or compativel(cidade, parada.cidade)
    )


def resultado_unico(
    resultados: list[ResultadoDePesquisa],
    parada: Parada,
    retangulo: Retangulo | None,
) -> ResultadoDePesquisa | None:
    """Um único Place ID dentro da cidade. Vários ou nenhum não viram escolha."""

    aceitos = [
        resultado
        for resultado in resultados
        if lugar_aceito(
            nome=resultado.nome_do_lugar,
            endereco=resultado.endereco_completo,
            cidade=resultado.cidade,
            pais=resultado.pais,
            latitude=resultado.latitude,
            longitude=resultado.longitude,
            parada=parada,
            retangulo=retangulo,
            exigir_nome=True,
            tipos=resultado.tipos,
        )
    ]
    identificadores = {resultado.id_google for resultado in aceitos}
    if len(identificadores) == 1:
        return aceitos[0]
    return None


def cadastro_aceito(
    dados: CadastroDeLugar,
    parada: Parada,
    retangulo: Retangulo | None,
) -> bool:
    """O Place Details já traz o identificador. O nome não precisa repetir o da parada."""

    return lugar_aceito(
        nome=dados.nome_do_lugar,
        endereco=dados.endereco_completo,
        cidade=dados.cidade,
        pais=dados.pais,
        latitude=dados.latitude,
        longitude=dados.longitude,
        parada=parada,
        retangulo=retangulo,
        exigir_nome=False,
        tipos=dados.tipos,
    )


def mensagem_de_paradas_sem_lugar(nomes: list[str]) -> str:
    unicos = list(dict.fromkeys(nome for nome in nomes if nome))
    if not unicos:
        return (
            "Não foi possível identificar o local de uma parada com segurança. "
            "O cálculo não foi feito e nenhuma coordenada foi inventada."
        )
    if len(unicos) == 1:
        return (
            f"Não foi possível identificar o local da parada {unicos[0]} com segurança. "
            "O cálculo não foi feito para esse local e nenhuma coordenada foi inventada."
        )
    texto = "; ".join(unicos)
    return (
        f"Não foi possível identificar com segurança as paradas: {texto}. "
        "O cálculo não foi feito para esses locais e nenhuma coordenada foi inventada."
    )
