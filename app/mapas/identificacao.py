"""Escolhe um lugar já devolvido pelo Google sem inventar coordenada.

A geração e o cálculo usam estas regras quando a parada ainda não tem
o par de coordenadas. Atividade genérica não entra na busca.
"""

import logging
import re
from decimal import Decimal

from app.esquemas.lugar import CadastroDeLugar
from app.esquemas.parada import TIPOS_COM_LUGAR, TIPOS_SEM_LUGAR
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.modelos.destino import Destino
from app.modelos.parada import Parada
from app.mapas.resolucao import LIMIAR_DE_NOME, Regiao, aceito_na_regiao, distancia_em_km, endereco_no_municipio
from app.mapas.texto import pedido_inteiro_no_candidato, similaridade_de_nome
from app.mapas.tipos import BAIRRO, BALADA, BAR, HOSPEDAGEM
from app.mapas.texto import menciona_cidade, normalizar  # noqa: F401 - reexportados (fonte única em texto.py)
from app.modelos.ponto_destino import PontoDestino

Retangulo = tuple[float, float, float, float]
_registro = logging.getLogger("viagen.identificacao")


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
) | BAR | {"night_club", "dance_hall", "live_music_venue"}  # I1/n2: bar, balada e casa de show; sem salão de festas
_TIPOS_DE_HOSPEDAGEM = HOSPEDAGEM  # fonte única em tipos.py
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


# Residência e imóvel: nunca são atração nem restaurante. "Lago Negro" foi confirmado como um apartamento em
# condomínio homônimo a ~2 km do lago real (geração paga 2): o tipo de atração do Google não bastou.
# Estes tipos vetam pelo `types` OU pelo `primaryType`.
_TIPOS_RESIDENCIAIS = frozenset(
    {
        "apartment_building",
        "apartment_complex",
        "condominium_complex",
        "housing_complex",
        "real_estate_agency",
        "real_estate",
    }
)
# Endereço puro (premise, route...): o Google também os põe em marcos, edifícios históricos e ruas turísticas
# que TÊM `tourist_attraction`. Por isso só vetam quando são o `primaryType` (o que o lugar É), nunca só por
# aparecerem em `types` (G2).
_TIPOS_DE_ENDERECO = frozenset(
    {
        "premise",
        "subpremise",
        "street_address",
        "street_number",
        "route",
        "intersection",
        "plus_code",
    }
)


def tipo_residencial_ou_hospedagem(tipos: list[str] | None, tipo_principal: str | None) -> str | None:
    """Motivo se o lugar é residência, imóvel, endereço (só por `primaryType`) ou hospedagem. Sem dado, nada."""

    conjunto = set(tipos or [])
    if tipo_principal:
        conjunto.add(tipo_principal)
    if conjunto & _TIPOS_RESIDENCIAIS or (tipo_principal in _TIPOS_DE_ENDERECO):
        return "residencial_ou_endereco"
    # Hospedagem vale quando o que o lugar É (tipo principal) é hospedagem. `lodging` só como tipo secundário ("Rio
    # Sucuri Ecoturismo": `tourist_attraction` com `lodging`) não o transforma em pousada. Sem tipo principal, qualquer
    # tipo de hospedagem vale (não há como saber).
    if tipo_principal:
        eh_hospedagem = tipo_principal in _TIPOS_DE_HOSPEDAGEM or tipo_principal.endswith(("_hotel", "_lodging", "_hostel"))
    else:
        eh_hospedagem = bool(conjunto & _TIPOS_DE_HOSPEDAGEM) or any(t.endswith(("_hotel", "_lodging", "_hostel")) for t in conjunto)
    return "hospedagem" if eh_hospedagem else None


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
        return bool(conjunto & _TIPOS_DE_RESTAURANTE) or any(t.endswith(("_restaurant", "_bar", "_pub")) for t in conjunto)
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


def nome_confere(
    nome: str,
    nome_da_parada: str,
    alvos: tuple[str, ...] = (),
    limiar: float = LIMIAR_DE_NOME,
    ignorar: tuple[str, ...] = (),
    brando: bool = False,
    tipos: list[str] | None = None,
) -> bool:
    """O nome devolvido pelo Google é o da parada (ou de um alvo: nome local, variante limpa)?

    Cobertura BIDIRECIONAL dos tokens distintivos (ver `texto.similaridade_de_nome`): o "nome contido" da regra
    lexical antiga (menor dentro do maior) deixou de bastar, porque confirmava "Zia Restaurant" para "Trattoria
    da Zia Bellatrix". `ignorar` leva a cidade da parada: "Estância Mimosa - Bonito MS" = "Estância Mimosa".
    `brando` (candidato único, passada final) aceita também o nome popular de um título longo.
    """

    for referencia in (nome_da_parada, *alvos):
        if similaridade_de_nome(referencia, nome, ignorar) >= limiar:
            return True
        if brando and pedido_inteiro_no_candidato(referencia, nome, ignorar, tipos):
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
    """Place ID escolhido no destino quando nome e cidade combinam uma vez.

    G7: o desvio do "ponto da pessoa" só vale para atração (ou parada sem tipo) e com nome normalizado IGUAL
    ao do ponto. Antes bastava um nome conter o outro: "Café do Lago Negro" (restaurante) e "Pousada Lago Negro"
    (hospedagem) recebiam o Place ID do LAGO que a pessoa escolheu. Restaurante e hospedagem seguem sempre a
    identificação normal, com tipo do Google compatível.
    """

    if getattr(parada, "tipo_da_parada", None) not in (None, "atracao"):
        return None
    nome_da_parada = normalizar(parada.nome_da_parada)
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
        if normalizar(ponto.nome) != nome_da_parada:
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


def motivo_da_recusa(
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
    tipo_principal: str | None = None,
    checar_tipo: bool = True,
    regiao: Regiao | None = None,
    alvos: tuple[str, ...] = (),
    limiar_nome: float = LIMIAR_DE_NOME,
    ponto_da_pessoa: bool = False,
    brando: bool = False,
) -> str | None:
    """Por que o lugar não vale para a parada, ou `None` se vale. O motivo é só um código curto (log).

    `alvos` são nomes alternativos da parada (nome local da IA, variantes limpas): o nome do Google vale se bater
    com qualquer um. `limiar_nome` é a similaridade mínima entre idiomas (0,8 na regra normal). `regiao` habilita o
    aceite fora do município até o raio regional, só para atração natural/turística (M4).

    `checar_tipo=False` serve à contagem de candidatos da ambiguidade: lá o tipo não pode esconder um
    homônimo, senão o único "aceito" seria escolhido por exclusão dos outros (o caso do Lago Negro).
    """

    if latitude is None or longitude is None:
        return "sem_coordenada"
    if e_area_administrativa(tipos):
        return "area_administrativa"
    tipo = getattr(parada, "tipo_da_parada", None)
    if checar_tipo:
        if tipo in {"atracao", "restaurante"} and (
            motivo := tipo_residencial_ou_hospedagem(tipos, tipo_principal)
        ):
            return motivo
        if not tipo_do_google_compativel(tipo, tipos):
            # M8: bairro vale como lugar de passeio quando o nome confere de forma ESTRITA (e está na cidade, abaixo).
            estrito = nome_confere(nome, parada.nome_da_parada, alvos, 0.95, (parada.cidade or "",))
            if not (tipo == "atracao" and set(tipos or []) & BAIRRO and estrito):
                return "tipo_incompativel"
    if exigir_nome and not nome_confere(
        nome, parada.nome_da_parada, alvos, limiar_nome, (parada.cidade or "",), brando=brando, tipos=tipos
    ):
        return "nome"
    if pais and parada.pais and not compativel(pais, parada.pais):
        return "pais"
    if retangulo is not None:
        dentro = dentro_do_retangulo(latitude, longitude, retangulo)
    else:
        dentro = (
            menciona_cidade(endereco, parada.cidade)
            or menciona_cidade(cidade, parada.cidade)
            or compativel(cidade, parada.cidade)
        )
    if dentro:
        return None
    if aceito_na_regiao(
        regiao, float(latitude), float(longitude), tipo, tipos, ponto_da_pessoa=ponto_da_pessoa,
        nomes=(nome, parada.nome_da_parada),
    ):
        return None  # natureza/ecoturismo no raio regional (outro município): o endereço do Google a rotula
    if _endereco_do_municipio(regiao, endereco, parada, latitude, longitude):
        return None  # M9: o próprio endereço do Google traz o município e a UF da parada, fora do viewport urbano
    return "fora_da_cidade"


def _endereco_do_municipio(
    regiao: Regiao | None, endereco: str | None, parada: Parada, latitude: Decimal, longitude: Decimal
) -> bool:
    """M7/M9: fora do viewport urbano, o lugar ainda vale se o endereço cita o município e a UF da parada.

    Restaurante e hospedagem rurais de Bonito (Zagaia, Olho d'Água) entram por aqui, sem raio. Mesmo município e
    UF, não 60 km: "Jardim - MS" ou "São João del Rei - MG" não valem para Bonito nem Tiradentes. Teto de 100 km
    do centro como segurança contra endereço malformado.
    """

    if regiao is None or not regiao.estado_sigla:
        return False
    if not endereco_no_municipio(endereco, parada.cidade, regiao.estado_sigla):
        return False
    centro = regiao.centro_efetivo
    return centro is None or distancia_em_km(centro, (float(latitude), float(longitude))) <= 100.0


def lugar_aceito(**dados) -> bool:
    """Coordenada só entra se o lugar estiver na cidade da parada (e, com tipo, no tipo certo)."""

    return motivo_da_recusa(**dados) is None


_PREFERIDOS = {"cultural_landmark": 0, "historical_landmark": 0, "natural_feature": 0, "historical_place": 1, "tourist_attraction": 2}
RAIO_DO_MESMO_LUGAR_KM = {"comercio": 0.3, "atracao": 2.0}


def endereco_generico(endereco: str | None) -> bool:
    """Endereço que é só "Município - UF[, CEP]" (cadastro genérico: o Google põe um pino padrão). Sem rua, sem bairro."""

    base = _CEP_GENERICO.sub("", normalizar(endereco)).strip(" ,-–")
    partes = [parte for parte in re.split(r"\s*[,]\s*|\s+[-–]\s+", base) if parte]
    return 0 < len(partes) <= 2 and not any(char.isdigit() for char in base)


_CEP_GENERICO = re.compile(r"[\s,\-–]*\b\d{5}-?\d{3}\s*$")


def chave_da_coordenada(latitude, longitude) -> tuple[str, str]:
    """Coordenada com 4 casas (~11 m): o pino padrão da Gruta (-21,144546) e o do Rio Sucuri (-21,144495) diferem na 5ª."""

    return f"{float(latitude):.4f}", f"{float(longitude):.4f}"


def _pino_padrao(
    resultado: ResultadoDePesquisa,
    candidatos: list[ResultadoDePesquisa],
    coordenadas: dict[tuple[str, str], str] | None,
    regiao: Regiao | None,
) -> bool:
    """Cadastro genérico cuja coordenada coincide com a de outro lugar (já aceito ou candidato da mesma busca) ou com
    o centro da cidade. Só vale para endereço genérico: lugar com endereço de rua nunca é descartado por isto."""

    if resultado.latitude is None or resultado.longitude is None or not endereco_generico(resultado.endereco_completo):
        return False
    chave = chave_da_coordenada(resultado.latitude, resultado.longitude)
    dono = (coordenadas or {}).get(chave)
    if dono is not None and dono != resultado.id_google:
        return True
    if any(
        outro.id_google != resultado.id_google
        and outro.latitude is not None
        and not endereco_generico(outro.endereco_completo)  # o pino caiu em cima de um lugar com endereço de verdade
        and chave_da_coordenada(outro.latitude, outro.longitude) == chave
        for outro in candidatos
    ):
        return True
    # Centro da cidade: o `location` do Place ID da cidade, em IGUALDADE (4 casas). Um endereço genérico "perto" do
    # centro (Largo das Forras a ~50 m) é lugar de verdade; só o pino idêntico ao da cidade é o padrão do Google.
    centro = regiao.centro if regiao is not None else None
    return centro is not None and chave == chave_da_coordenada(centro[0], centro[1])


def _melhor_cadastro(grupo: list[ResultadoDePesquisa]) -> ResultadoDePesquisa:
    """Entre cadastros do mesmo lugar, o mais adequado: tipo principal mais específico (marco, natureza), depois
    o que traz mais tipos; empate fica com o primeiro que o Google devolveu (a máscara de identificação não traz
    avaliações para desempatar). Só age DENTRO de um grupo de duplicatas (mesmo lugar, <= 2 km): nunca decide entre
    lugares distintos."""

    return min(
        enumerate(grupo),
        key=lambda par: (
            _PREFERIDOS.get(par[1].tipo_principal or "", 3),
            endereco_generico(par[1].endereco_completo),  # no MESMO lugar, o cadastro com endereço de rua é o melhor
            -len(par[1].tipos),
            par[0],
        ),
    )[1]


def _agrupar_duplicatas(
    candidatos: list[ResultadoDePesquisa], tipo_da_parada: str | None, elegivel
) -> list[list[ResultadoDePesquisa]]:
    """C1: cadastros do MESMO lugar (Cristo Redentor estátua e estação do trem, Largo das Forras duplicado,
    Estância Mimosa x Estância Mimosa Ecoturismo) não são ambiguidade. Agrupa por proximidade (<= 300 m para
    restaurante/hospedagem, <= 2 km para atração). Só junta o que passou em TODOS os testes (tipo, residencial,
    nome, cidade): o condomínio homônimo do lago (residencial) fica fora de qualquer grupo e continua tornando
    o caso ambíguo. Homônimos reais distantes continuam em grupos separados."""

    limite = RAIO_DO_MESMO_LUGAR_KM["comercio" if tipo_da_parada in ("restaurante", "hospedagem") else "atracao"]
    grupos: list[list[ResultadoDePesquisa]] = []
    for candidato in candidatos:
        destino = None
        if elegivel(candidato):
            for grupo in grupos:
                if all(elegivel(outro) for outro in grupo) and all(
                    distancia_em_km(
                        (float(candidato.latitude), float(candidato.longitude)),
                        (float(outro.latitude), float(outro.longitude)),
                    )
                    <= limite
                    for outro in grupo
                ):
                    destino = grupo
                    break
        if destino is None:
            grupos.append([candidato])
        else:
            destino.append(candidato)
    return grupos


def resultado_unico(
    resultados: list[ResultadoDePesquisa],
    parada: Parada,
    retangulo: Retangulo | None,
    *,
    regiao: Regiao | None = None,
    alvos: tuple[str, ...] = (),
    limiar_nome: float = LIMIAR_DE_NOME,
    exigir_tipos: bool = False,
    brando: bool = False,
    motivos: list[str] | None = None,
    coordenadas: dict[tuple[str, str], str] | None = None,
) -> ResultadoDePesquisa | None:
    """Um único Place ID para o nome, dentro da cidade, e do tipo certo. Vários ou nenhum não viram escolha.

    Os homônimos são contados **antes** do filtro de tipo: se dois lugares da cidade têm o nome da parada, o
    sistema não escolhe um (nem o que "passa" no tipo), porque o outro pode ser o lugar certo (D: "Lago
    Negro" era o lago e também um condomínio). Cada aceitação e cada recusa vai ao log só com códigos e tipos
    do Google, sem nome nem endereço.
    """

    def dados(resultado: ResultadoDePesquisa, *, checar_tipo: bool) -> dict:
        return dict(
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
            tipo_principal=resultado.tipo_principal,
            checar_tipo=checar_tipo,
            regiao=regiao,
            alvos=alvos,
            limiar_nome=limiar_nome,
            brando=brando,
        )

    nome_da_parada = normalizar(parada.nome_da_parada)
    tipo_da_parada = getattr(parada, "tipo_da_parada", None)

    def plausivel_ou_residencial(resultado: ResultadoDePesquisa) -> bool:
        return (
            tipo_do_google_compativel(tipo_da_parada, resultado.tipos)
            or tipo_residencial_ou_hospedagem(resultado.tipos, resultado.tipo_principal) is not None
        )

    def elegivel(resultado: ResultadoDePesquisa) -> bool:
        return motivo_da_recusa(**dados(resultado, checar_tipo=True)) is None

    # Pino padrão do Google (Rio Sucuri): cadastro de endereço genérico ("Bonito - MS, CEP") cuja coordenada é a de OUTRO
    # lugar (já aceito na viagem ou candidato desta mesma busca) ou o centro da cidade não é o lugar. É descarte de
    # um dado sabidamente falso, não escolha entre lugares: o resto da contagem de homônimos segue igual. Nunca
    # descarta por "ter endereço pior" nem muda quem é homônimo exato.
    resultados = [r for r in resultados if not _pino_padrao(r, resultados, coordenadas, regiao)]

    # Homônimo de verdade (G1): nome normalizado IGUAL ao da parada, na cidade, e que seja do tipo da parada
    # OU residência/hospedagem (o condomínio "Lago Negro"). "Pousada/Estacionamento/Café do Lago Negro" só
    # CONTÊM o nome: não são o mesmo lugar e não tornam o lago ambíguo.
    homonimos = [
        r
        for r in resultados
        if normalizar(r.nome_do_lugar) == nome_da_parada
        and motivo_da_recusa(**dados(r, checar_tipo=False)) is None
        and plausivel_ou_residencial(r)
    ]
    identificadores = {r.id_google for r in homonimos}
    if len(identificadores) > 1:
        grupos = _agrupar_duplicatas(
            [r for i, r in enumerate(homonimos) if r.id_google not in {x.id_google for x in homonimos[:i]}],
            tipo_da_parada,
            elegivel,
        )
        if len(grupos) > 1:
            if motivos is not None:
                motivos.append("ambiguo")
            _registro.info(
                "identificacao recusada motivo=ambiguo homonimos=%s tipo_da_parada=%s", len(identificadores), tipo_da_parada
            )
            return None
        homonimos = [_melhor_cadastro(grupos[0])]
        _registro.info("identificacao agrupou cadastros do mesmo lugar duplicatas=%s", len(identificadores))
    if not identificadores:
        # Sem homônimo exato: vale o único lugar que passa em TUDO (nome compatível, cidade, tipo, sem
        # residência). Vários aceitos = ambíguo.
        aceitos = [r for r in resultados if motivo_da_recusa(**dados(r, checar_tipo=True)) is None]
        distintos = {r.id_google for r in aceitos}
        if len(distintos) > 1:
            grupos = _agrupar_duplicatas(
                [r for i, r in enumerate(aceitos) if r.id_google not in {x.id_google for x in aceitos[:i]}],
                tipo_da_parada,
                elegivel,
            )
            if len(grupos) == 1:
                aceitos = [_melhor_cadastro(grupos[0])]
                distintos = {aceitos[0].id_google}
                _registro.info("identificacao agrupou cadastros do mesmo lugar duplicatas=%s", len(grupos[0]))
        if len(distintos) != 1:
            if motivos is not None:
                motivos.append("ambiguo" if distintos else "sem_candidato")
            _registro.info(
                "identificacao recusada motivo=%s candidatos=%s tipo_da_parada=%s",
                "ambiguo" if distintos else "sem_candidato",
                len(distintos),
                tipo_da_parada,
            )
            return None
        homonimos = aceitos
    escolhido = homonimos[0]
    if exigir_tipos and not escolhido.tipos:
        if motivos is not None:
            motivos.append("sem_tipos")
        return None  # m4: a exigência vale para o ESCOLHIDO; a contagem de homônimos já considerou todos
    motivo = motivo_da_recusa(**dados(escolhido, checar_tipo=True))
    if motivo is not None:
        _registro.info(
            "identificacao recusada motivo=%s tipo_da_parada=%s primary=%s tipos=%s",
            motivo,
            tipo_da_parada,
            escolhido.tipo_principal,
            escolhido.tipos,
        )
        return None
    _registro.info(
        "identificacao aceita motivo=unico_homonimo_no_tipo tipo_da_parada=%s primary=%s tipos=%s",
        tipo_da_parada,
        escolhido.tipo_principal,
        escolhido.tipos,
    )
    return escolhido


def cadastro_aceito(
    dados: CadastroDeLugar,
    parada: Parada,
    retangulo: Retangulo | None,
    *,
    ponto_da_pessoa: bool = False,
    regiao: Regiao | None = None,
) -> bool:
    """O Place Details já traz o identificador. O nome não precisa repetir o da parada.

    `ponto_da_pessoa=True` é o Place ID que a PESSOA escolheu em `pontos_destino`: só valem os checks de área,
    país e cidade. Nem o veto residencial nem o tipo do Google recusam uma escolha explícita (G2).
    """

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
        tipo_principal=dados.tipo_principal,
        checar_tipo=not ponto_da_pessoa,
        regiao=regiao,
        ponto_da_pessoa=ponto_da_pessoa,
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
