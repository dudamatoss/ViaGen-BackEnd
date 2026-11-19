"""B4.5: achados da Revisão B4.4 (rótulo da categoria no textQuery; heurística de nome; hotel; famílias)."""

import pytest

from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.mapas.pesquisa import busca_por_categoria, filtrar_por_categoria, montar_consulta
from tests.test_assistente_b44 import _lugar, _nomes


def _pedido(**campos):
    dados = {"destino": "Lisboa"}
    dados.update(campos)
    return PedidoDePesquisa(**dados)


def _consulta(**campos):
    return montar_consulta(_pedido(**campos))["textQuery"]


# ---------- M-B44a: o rótulo da categoria entra no textQuery ----------


@pytest.mark.parametrize(
    ("categoria", "texto", "esperado"),
    [
        ("bar", "jazz", "bar jazz em Lisboa"),
        ("bar", "rooftop bar", "rooftop bar em Lisboa"),  # já contém o rótulo: sem duplicar
        ("bar", "bares com jazz", "bares com jazz em Lisboa"),  # plural também conta
        ("balada", "música ao vivo", "balada casa noturna música ao vivo em Lisboa"),
        ("museu", "azulejos", "museu azulejos em Lisboa"),
        ("restaurante", "frutos do mar", "restaurante frutos do mar em Lisboa"),
        ("cafeteria", "café da manhã", "café da manhã em Lisboa"),  # "café" = a categoria
        ("parque", "para crianças", "parque para crianças em Lisboa"),
        ("atividade", "música ao vivo", "música ao vivo em Lisboa"),  # sem família: texto como veio
        ("outros", "jazz", "jazz em Lisboa"),
    ],
)
def test_texto_generico_com_categoria_leva_o_rotulo_sem_duplicar(categoria, texto, esperado):
    assert _consulta(categoria=categoria, texto=texto) == esperado


def test_busca_por_nome_nao_recebe_rotulo_e_sem_texto_continua_igual():
    assert _consulta(categoria="museu", texto="Museu do Azulejo") == "Museu do Azulejo em Lisboa"
    assert _consulta(categoria="bar", texto="Bar do Zé") == "Bar do Zé em Lisboa"
    assert _consulta(categoria="bar") == "bar em Lisboa"
    assert _consulta(texto="jazz") == "jazz em Lisboa"  # sem categoria não há rótulo a acrescentar


# ---------- M-B44b: rótulo/plural de categoria é busca genérica ----------


@pytest.mark.parametrize(
    "texto",
    ["Museu", "Museus", "Bares", "Bar", "Hotel", "Restaurantes", "Cafés", "Parques", "bares no Bairro Alto", "Bares em Alfama", "Museus de Lisboa"],
)
def test_rotulo_ou_plural_de_categoria_e_busca_generica(texto):
    assert busca_por_categoria(_pedido(categoria="bar", texto=texto)) is True


@pytest.mark.parametrize(
    "texto",
    ["Museu Nacional do Azulejo", "Time Out Market", "Bar Alto", "Bar do Zé", "A Brasileira", "LX Factory", "Skye", "Museu do Azulejo"],
)
def test_nome_real_continua_sendo_nome_sem_filtro_de_familia(texto):
    assert busca_por_categoria(_pedido(categoria="bar", texto=texto)) is False


def test_museu_capitalizado_pelo_modelo_filtra_e_leva_rotulo():
    pedido = _pedido(categoria="museu", texto="Museu")
    resultados = [_lugar("Museu X", "museum", ["museum"]), _lugar("Hotel", "hotel", ["lodging"]), _lugar("Padaria", "bakery", ["bakery"])]

    assert _nomes(filtrar_por_categoria(resultados, pedido)) == ["Museu X"]
    assert _consulta(categoria="museu", texto="Museu") == "Museu em Lisboa"  # já é o rótulo


def test_bar_perto_do_hotel_x_nao_lista_o_hotel_mesmo_sendo_busca_por_nome():
    pedido = _pedido(categoria="bar", texto="bar perto do Hotel Avenida")
    assert busca_por_categoria(pedido) is False  # nome próprio ("Hotel Avenida") liga o modo por nome
    resultados = [_lugar("Hotel Avenida", "hotel", ["hotel", "lodging", "bar"]), _lugar("Pub Bom", "pub", ["pub"])]

    assert _nomes(filtrar_por_categoria(resultados, pedido)) == ["Pub Bom"]


@pytest.mark.parametrize("categoria", ["bar", "museu", "balada", "restaurante", "cafeteria", "parque", "compras", "atracao", "outros"])
def test_busca_por_nome_nunca_devolve_hospedagem_para_outra_categoria(categoria):
    hotel = _lugar("Hotel Nome", "hotel", ["lodging"])
    hostel = _lugar("Hostel Nome", "hostel", ["lodging"])
    sem_principal = _lugar("Sem principal", None, ["lodging"])  # sem principal: o nome pode ser do que a pessoa pediu

    mantidos = filtrar_por_categoria([hotel, hostel, sem_principal], _pedido(categoria=categoria, texto="Nome Especial"))

    assert _nomes(mantidos) == ["Sem principal"]


def test_busca_por_nome_com_hospedagem_ou_sem_categoria_devolve_o_hotel():
    hotel = _lugar("Hotel Nome", "hotel", ["lodging"])

    assert filtrar_por_categoria([hotel], _pedido(categoria="hospedagem", texto="Hotel Nome")) == [hotel]
    assert filtrar_por_categoria([hotel], _pedido(texto="Hotel Nome")) == [hotel]


def test_o_filtro_de_nome_vale_para_a_pesquisa_do_usuario(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from app.servicos.pesquisa_lugar import PesquisaLugarServico
    from tests.test_ia_assistente import _configuracao

    async def google(_c, _p, **_k):
        return [_lugar("Hotel Nome", "hotel", ["lodging"], "g1"), _lugar("Bar Nome", "bar", ["bar"], "g2")]

    monkeypatch.setattr("app.servicos.pesquisa_lugar.pesquisar_no_google", google)
    servico = PesquisaLugarServico(AsyncMock())
    servico._lugares = AsyncMock()
    servico._lugares.ids_google_existentes.return_value = set()

    resultados = asyncio.run(servico.pesquisar(_configuracao(), PedidoDePesquisa(destino="Lisboa", categoria="bar", texto="Nome Especial")))

    assert [r.nome_do_lugar for r in resultados] == ["Bar Nome"]


# ---------- Baixos: famílias ----------


@pytest.mark.parametrize(
    ("categoria", "principal", "tipos"),
    [
        ("parque", "rv_park", ["rv_park", "lodging"]),
        ("parque", "mobile_home_park", ["mobile_home_park"]),
        ("parque", "amusement_park", ["amusement_park"]),
        ("bar", "snack_bar", ["snack_bar", "restaurant"]),
        ("cafeteria", "internet_cafe", ["internet_cafe"]),
    ],
)
def test_vizinhos_por_sufixo_ficam_de_fora(categoria, principal, tipos):
    assert filtrar_por_categoria([_lugar("X", principal, tipos)], _pedido(categoria=categoria)) == []


@pytest.mark.parametrize(
    ("categoria", "principal", "tipos"),
    [
        ("museu", "art_gallery", ["art_gallery"]),
        ("balada", "event_venue", ["event_venue"]),
        ("museu", "art_museum", ["art_museum"]),
        ("parque", "city_park", ["city_park"]),
        ("bar", "wine_bar", ["wine_bar"]),
    ],
)
def test_baixos_incluidos_na_familia(categoria, principal, tipos):
    resultado = _lugar("X", principal, tipos)

    assert filtrar_por_categoria([resultado], _pedido(categoria=categoria)) == [resultado]


def test_hospedagem_secundaria_com_principal_de_outra_categoria_continua_aceita_e_sem_tipo_passa():
    restaurante = _lugar("Rest", "restaurant", ["restaurant", "lodging"])
    sem_tipo = _lugar("Sem tipo", None, [])

    assert filtrar_por_categoria([restaurante, sem_tipo], _pedido(categoria="restaurante")) == [restaurante, sem_tipo]
