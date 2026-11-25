"""B4.4: a busca não envia `includedType`; a categoria é filtrada no servidor por família de tipos (prova real:
`includedType=museum` devolvia zero para o Museu Nacional do Azulejo, cujo tipo principal é `art_museum`)."""

import asyncio
import json
import logging

import pytest

from app.esquemas.pesquisa_lugar import PedidoDePesquisa, ResultadoDePesquisa
from app.servicos import recomendacoes
from app.ia.ferramentas import NOME_PESQUISAR, ExecutorDeFerramentas
from app.mapas.pesquisa import (
    busca_por_categoria,
    corpo_para_log,
    filtrar_por_categoria,
    montar_consulta,
)
from tests.test_assistente_b1 import _com_coordenadas
from tests.test_assistente_b2 import _pesquisa
from tests.test_ia_assistente import _configuracao, _contexto_com_proposta


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _lugar(nome, principal, tipos=(), id_google=None):
    resultado = ResultadoDePesquisa(id_google=id_google or f"g-{nome}", nome_do_lugar=nome)
    resultado._tipo_principal = principal
    resultado._tipos = list(tipos)
    return resultado


def _pedido(**campos):
    dados = {"destino": "Lisboa"}
    dados.update(campos)
    return PedidoDePesquisa(**dados)


def _nomes(resultados):
    return [r.nome_do_lugar for r in resultados]


# ---------- corpo ----------


@pytest.mark.parametrize("categoria", ["museu", "bar", "balada", "restaurante", "cafeteria", "parque", "compras", "hospedagem", "atracao", "atividade", "outros"])
def test_o_corpo_nunca_leva_includedtype_nem_regioncode(categoria):
    for texto in (None, "Museu do Azulejo", "música ao vivo"):
        corpo = montar_consulta(_pedido(categoria=categoria, texto=texto))
        assert "includedType" not in corpo and "regionCode" not in corpo and "includedPrimaryTypes" not in corpo


def test_corpo_do_b27_e_so_o_texto_com_a_cidade():
    corpo = montar_consulta(_pedido(categoria="museu", texto="Museu do Azulejo"))

    assert corpo == {"textQuery": "Museu do Azulejo em Lisboa", "pageSize": 10, "languageCode": "pt-BR"}


# ---------- por categoria x por nome ----------


@pytest.mark.parametrize(
    ("texto", "por_categoria"),
    [(None, True), ("", True), ("jazz", True), ("música ao vivo", True), ("rooftop bar", True),
     ("Museu do Azulejo", False), ("Skye", False), ("Bar do Zé", False), ("bar do Zé", False)],
)
def test_distingue_busca_por_categoria_de_busca_por_nome(texto, por_categoria):
    assert busca_por_categoria(_pedido(categoria="bar", texto=texto)) is por_categoria


def test_sem_categoria_nao_ha_filtro():
    assert busca_por_categoria(_pedido(texto="museu")) is False
    resultados = [_lugar("Hotel X", "hotel", ["lodging"])]
    assert filtrar_por_categoria(resultados, _pedido(texto="museu")) == resultados


# ---------- filtro por família ----------


def test_museu_aceita_art_museum_e_history_museum_e_o_b27_nao_depende_do_tipo_tabela_a():
    resultados = [
        _lugar("Museu Nacional do Azulejo", "art_museum", ["art_museum", "museum", "place_of_worship", "point_of_interest"]),
        _lugar("Museu da Cidade", "history_museum", ["history_museum", "museum"]),
        _lugar("Museu Qualquer", "museum", ["museum"]),
        _lugar("Padaria", "bakery", ["bakery", "food"]),
        _lugar("Hotel Museu", "hotel", ["lodging", "museum"]),
    ]

    mantidos = filtrar_por_categoria(resultados, _pedido(categoria="museu"))

    assert _nomes(mantidos) == ["Museu Nacional do Azulejo", "Museu da Cidade", "Museu Qualquer"]


def test_bar_aceita_pub_wine_bar_cocktail_bar_e_descarta_hotel():
    resultados = [
        _lugar("Bar A", "bar", ["bar"]),
        _lugar("Pub B", "pub", ["pub", "bar"]),
        _lugar("Vinho C", "wine_bar", ["wine_bar"]),
        _lugar("Coquetel D", "cocktail_bar", ["cocktail_bar"]),
        _lugar("Irish E", "irish_pub", ["irish_pub"]),
        _lugar("Hotel Teste", "hotel", ["hotel", "lodging", "bar", "restaurant"]),  # o hotel do B07 rep 2
        _lugar("Restaurante com bar", "restaurant", ["restaurant", "bar"]),
    ]

    mantidos = _nomes(filtrar_por_categoria(resultados, _pedido(categoria="bar")))

    assert mantidos == ["Bar A", "Pub B", "Vinho C", "Coquetel D", "Irish E", "Restaurante com bar"]
    assert "Hotel Teste" not in mantidos


@pytest.mark.parametrize(
    ("categoria", "aceitos", "recusados"),
    [
        ("balada", [("Clube", "night_club", ["night_club"]), ("Dança", "dance_hall", ["dance_hall"])], [("Padaria", "bakery", ["bakery"])]),
        ("restaurante", [("Pizzaria", "pizza_restaurant", ["pizza_restaurant"]), ("Sushi", "japanese_restaurant", ["japanese_restaurant"])], [("Museu", "museum", ["museum"])]),
        ("cafeteria", [("Café", "coffee_shop", ["coffee_shop"]), ("Padoca", "bakery", ["bakery"])], [("Bar", "bar", ["bar"])]),
        ("parque", [("Jardim", "botanical_garden", ["botanical_garden"]), ("Parque", "park", ["park"])], [("Shopping", "shopping_mall", ["shopping_mall"])]),
        ("compras", [("Mall", "shopping_mall", ["shopping_mall"]), ("Sapatos", "shoe_store", ["shoe_store"])], [("Museu", "museum", ["museum"])]),
    ],
)
def test_familias_das_outras_categorias(categoria, aceitos, recusados):
    resultados = [_lugar(n, p, t) for n, p, t in [*aceitos, *recusados]]

    assert _nomes(filtrar_por_categoria(resultados, _pedido(categoria=categoria))) == [n for n, *_ in aceitos]


def test_hospedagem_so_aceita_hospedagem_e_hotel_aparece_so_nela():
    resultados = [_lugar("Hotel", "hotel", ["hotel", "lodging"]), _lugar("Hostel", "hostel", ["hostel", "lodging"]), _lugar("Bar", "bar", ["bar"])]

    assert _nomes(filtrar_por_categoria(resultados, _pedido(categoria="hospedagem"))) == ["Hotel", "Hostel"]


@pytest.mark.parametrize("categoria", ["ponto_turistico", "atracao", "atividade", "outros"])
def test_categorias_sem_familia_nao_filtram_tipo_mas_descartam_hospedagem(categoria):
    resultados = [_lugar("Torre", "tourist_attraction", ["tourist_attraction"]), _lugar("Jazz Club", "bar", ["bar"]), _lugar("Hotel", "hotel", ["lodging"])]

    assert _nomes(filtrar_por_categoria(resultados, _pedido(categoria=categoria))) == ["Torre", "Jazz Club"]


def test_resultado_sem_tipo_nenhum_nao_e_descartado():
    sem_tipo = _lugar("Sem tipo", None, [])

    assert filtrar_por_categoria([sem_tipo], _pedido(categoria="bar")) == [sem_tipo]


# ---------- busca por nome: sem filtro ----------


def test_busca_por_nome_nao_e_filtrada_por_familia_mas_nao_devolve_hospedagem_para_outra_categoria():
    museu = _lugar("Museu Nacional do Azulejo", "art_museum", ["art_museum"])
    feira = _lugar("Time Out Market", "food_court", ["food_court"])
    hotel = _lugar("Hotel Museu do Azulejo", "hotel", ["lodging"])

    assert filtrar_por_categoria([museu, hotel], _pedido(categoria="museu", texto="Museu do Azulejo")) == [museu]
    assert filtrar_por_categoria([feira], _pedido(categoria="bar", texto="Time Out Market")) == [feira]  # sem família
    # com a categoria hospedagem (ou sem categoria) o hotel nomeado continua acessível
    assert filtrar_por_categoria([hotel], _pedido(categoria="hospedagem", texto="Hotel Museu do Azulejo")) == [hotel]
    assert filtrar_por_categoria([hotel], _pedido(texto="Hotel Museu do Azulejo")) == [hotel]


# ---------- executor: filtro, sem resultado honesto, tentativas e log ----------


def _executor(pesquisar, contexto=None):
    return ExecutorDeFerramentas(configuracao=_configuracao(), contexto=contexto or _contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=pesquisar)


def _roda(executor, **args):
    return json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(**args))))


def test_b27_busca_por_nome_traz_o_museu_mesmo_com_categoria_museu():
    pedidos = []

    async def pesquisar(_c, pedido):
        pedidos.append(pedido)
        return [_lugar("Museu Nacional do Azulejo", "art_museum", ["art_museum", "museum"])]

    executor = _executor(pesquisar)

    resposta = _roda(executor, categoria="museu", texto="Museu do Azulejo", cidade="Salvador")

    assert resposta["candidatos"][0]["nome"] == "Museu Nacional do Azulejo" and executor.pesquisas == 1


def test_b07_hotel_unico_para_bar_vira_sem_resultado_honesto_nunca_o_hotel():
    async def pesquisar(_c, _p):
        return [_lugar("Hotel Teste", "hotel", ["hotel", "lodging", "bar"])]

    executor = _executor(pesquisar)

    resposta = _roda(executor, categoria="bar")

    assert resposta["candidatos"] == [] and "erro" not in resposta
    assert "NÃO é falha do mapa" in resposta["instrucao"] and executor.sem_resultado is True


def test_filtro_que_esvazia_a_proximidade_tenta_a_cidade_uma_vez_e_filtra_de_novo():
    pedidos = []

    async def pesquisar(_c, pedido):
        pedidos.append(pedido)
        if pedido.latitude is not None:
            return [_lugar("Hotel Teste", "hotel", ["lodging", "bar"])]  # tudo filtrado
        return [_lugar("Hotel Outro", "hotel", ["lodging"]), _lugar("Pub Bom", "pub", ["pub", "bar"])]

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))

    resposta = _roda(executor, categoria="bar", numero_do_dia=1)

    assert [p.latitude is not None for p in pedidos] == [True, False] and executor.pesquisas == 2
    assert [c["nome"] for c in resposta["candidatos"]] == ["Pub Bom"] and "cidade inteira" in resposta["aviso"]


def test_filtro_que_esvazia_tambem_a_cidade_e_sem_resultado_dentro_do_teto():
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        return [_lugar("Hotel", "hotel", ["lodging"])]

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))

    resposta = _roda(executor, categoria="bar", numero_do_dia=1)

    assert len(chamadas) == 2 and resposta["candidatos"] == [] and executor.sem_resultado is True
    again = _roda(executor, categoria="bar", numero_do_dia=1)
    assert "Limite de pesquisas" in again["erro"] and len(chamadas) == 2


# ---------- log de diagnóstico ----------


def test_log_mostra_args_corpo_arredondado_e_contagens_sem_chave(caplog):
    async def pesquisar(_c, pedido):
        return [_lugar("Pub Bom", "pub", ["pub"]), _lugar("Hotel", "hotel", ["lodging"])]

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.971234", "-38.501234")]))
    chave = _configuracao().google_maps_api_key
    # T14-44 (Etapa 5): o texto da pessoa e o corpo enviado só aparecem em DEBUG; em INFO ficam categoria, tamanhos e contagens.
    with caplog.at_level(logging.INFO, logger="viagen.ia"):
        _roda(executor, categoria="bar", texto="música ao vivo", cidade="Salvador", numero_do_dia=1)
    em_info = "\n".join(r.getMessage() for r in caplog.records if r.name == "viagen.ia")
    assert "música ao vivo" not in em_info and "tamanho_do_texto=14" in em_info and "brutos=2 filtrados=1" in em_info
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="viagen.ia"):
        _roda(executor, categoria="bar", texto="música ao vivo", cidade="Salvador", numero_do_dia=1)

    texto = "\n".join(r.getMessage() for r in caplog.records if r.name == "viagen.ia")
    assert "tentativa=proximidade" in texto and "categoria=bar" in texto and "texto=música ao vivo" in texto
    assert "dia=1" in texto and "brutos=2 filtrados=1" in texto
    assert '"textQuery": "bar música ao vivo em Salvador"' in texto and '"locationBias"' in texto
    assert "-12.971234" not in texto and "-12.97" in texto  # coordenada a 2 casas
    assert "includedType" not in texto
    if chave:
        assert chave not in texto
    assert "key" not in texto.lower() or "key=" not in texto.lower()


def test_log_do_caminho_zero_para_cidade_existe(caplog):
    async def pesquisar(_c, pedido):
        return [] if pedido.latitude is not None else [_lugar("Pub Bom", "pub", ["pub"])]

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))
    with caplog.at_level(logging.INFO, logger="viagen.ia"):
        _roda(executor, categoria="bar", numero_do_dia=1)

    texto = "\n".join(r.getMessage() for r in caplog.records)
    assert "tentando a cidade inteira" in texto and "tentativa=cidade_apos_zero" in texto and "brutos=1 filtrados=1" in texto


def test_corpo_para_log_corta_o_texto_e_nao_tem_chave():
    corpo = corpo_para_log(_pedido(texto="x" * 150, destino=None, categoria="bar", latitude="38.713909", longitude="-9.133476", raio_metros=2000))

    assert len(corpo["textQuery"]) == 80
    assert corpo["locationBias"]["circle"]["center"] == {"latitude": 38.71, "longitude": -9.13}
    assert not any("key" in str(k).lower() for k in corpo)


# ---------- schema da ferramenta ----------


def test_descricao_do_texto_manda_so_o_nome():
    from app.ia.ferramentas import FERRAMENTAS

    pesquisar = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    descricao = pesquisar["parameters"]["properties"]["texto"]["description"]
    assert "NOME" in descricao and "perto do hotel" in descricao


# ---------- pesquisa do usuário ----------


def test_pesquisa_do_usuario_por_categoria_tambem_filtra(monkeypatch):
    from unittest.mock import AsyncMock

    from app.servicos.pesquisa_lugar import PesquisaLugarServico

    async def google(_c, _p, **_k):
        return [_lugar("Pub", "pub", ["pub"], "g1"), _lugar("Hotel", "hotel", ["lodging"], "g2")]

    monkeypatch.setattr("app.servicos.pesquisa_lugar.pesquisar_no_google", google)
    servico = PesquisaLugarServico(AsyncMock())
    servico._lugares = AsyncMock()
    servico._lugares.ids_google_existentes.return_value = set()

    resultados = asyncio.run(servico.pesquisar(_configuracao(), PedidoDePesquisa(destino="Lisboa", categoria="bar")))

    assert [r.nome_do_lugar for r in resultados] == ["Pub"]
