"""Identificação por tipo da parada (Tarefa 9). Sem rede e sem banco: o Google é um fake."""

import asyncio

import pytest

from app.mapas.erros import CotaDoGoogleExcedida, GoogleMapsIndisponivel
from app.mapas.identificacao import (
    dispensa_lugar,
    exige_lugar,
    tipo_do_google_compativel,
)
from tests.test_identificacao_de_parada import (
    _RETANGULO_RIO,
    _destino,
    _identificacao,
    _parada,
    _resultado,
    _VIAGEM,
)

_MODULO = "app.servicos.identificacao_de_parada"


def _com_tipos(resultado, tipos):
    resultado._tipos = list(tipos)
    return resultado


def _ligar(monkeypatch, resultados=None, erro=None):
    chamadas: list[tuple] = []

    async def viewport(*_args, **_kwargs):
        return _RETANGULO_RIO

    async def busca(_configuracao, pedido, **opcoes):
        chamadas.append((pedido.texto, opcoes))
        if erro is not None:
            raise erro
        return resultados or []

    monkeypatch.setattr(f"{_MODULO}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{_MODULO}.pesquisar_no_google", busca)
    return chamadas


def _tipada(nome, tipo, cidade="Rio de Janeiro"):
    parada = _parada(nome, cidade)
    parada.tipo_da_parada = tipo
    return parada


# --- regra de "genérico" por tipo -------------------------------------------------------------


@pytest.mark.parametrize("tipo", ["deslocamento", "chegada", "livre"])
def test_tipos_sem_estabelecimento_nunca_recebem_lugar(tipo):
    assert dispensa_lugar(tipo, "Museu do Amanhã") is True
    assert exige_lugar(tipo, "Museu do Amanhã") is False


@pytest.mark.parametrize("tipo", ["atracao", "restaurante", "hospedagem"])
def test_tipos_com_estabelecimento_nunca_sao_genericos_nem_por_nome(tipo):
    # Antes, "Almoço ..." era descartado pela regra de nome. Com tipo, o tipo decide.
    assert dispensa_lugar(tipo, "Almoço e pausa") is False
    assert exige_lugar(tipo, "Almoço e pausa") is True


def test_sem_tipo_vale_a_regra_antiga_por_nome():
    assert dispensa_lugar(None, "Almoço") is True
    assert dispensa_lugar(None, "Check-in no hotel") is True
    assert dispensa_lugar(None, "Museu do Amanhã") is False


# --- compatibilidade de tipo com o Google ------------------------------------------------------


@pytest.mark.parametrize(
    ("tipo", "google", "esperado"),
    [
        ("restaurante", ["restaurant", "food", "establishment"], True),
        ("restaurante", ["seafood_restaurant", "point_of_interest"], True),
        ("restaurante", ["cafe", "food"], True),
        ("restaurante", ["museum", "tourist_attraction"], False),
        ("restaurante", ["lodging", "point_of_interest"], False),
        ("hospedagem", ["lodging", "point_of_interest"], True),
        ("hospedagem", ["restaurant", "food"], False),
        ("atracao", ["tourist_attraction", "point_of_interest"], True),
        ("atracao", ["museum", "point_of_interest"], True),
        ("atracao", ["park", "tourist_attraction"], True),
        ("atracao", ["restaurant", "food"], False),
        ("atracao", ["lodging"], False),
        ("atracao", ["point_of_interest", "establishment"], False),  # só "estabelecimento" não basta
        ("atracao", [], False),
        ("deslocamento", ["restaurant"], True),  # sem exigência de tipo
        ("livre", ["lodging"], True),
        ("restaurante", None, True),  # tipos desconhecidos: nada é recusado por isto
        (None, ["restaurant"], True),
    ],
)
def test_tipo_do_google_compativel(tipo, google, esperado):
    assert tipo_do_google_compativel(tipo, google) is esperado


# --- identificação ponta a ponta com fakes -------------------------------------------------------


def test_restaurante_compativel_e_confirmado_mesmo_com_nome_de_refeicao(monkeypatch):
    servico, _sessao, lugares, _paradas = _identificacao(_destino())
    parada = _tipada("Restaurante Colombo", "restaurante")
    achado = _com_tipos(
        _resultado("ChIJ-colombo", "Restaurante Colombo", "Rio de Janeiro", "-22.903", "-43.179"),
        ["restaurant", "food", "establishment"],
    )
    chamadas = _ligar(monkeypatch, [achado])

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert resultado.confirmadas == [parada.id]
    assert resultado.nao_confirmadas == []
    assert parada.id_lugar is not None
    # A busca da identificação usa a máscara reduzida (Etapa D).
    assert chamadas == [("Restaurante Colombo", {"para_identificacao": True})]
    lugares.adicionar.assert_awaited_once()


def test_tipo_incompativel_nao_associa_mesmo_com_nome_igual(monkeypatch):
    servico, _sessao, lugares, paradas = _identificacao(_destino())
    parada = _tipada("Museu do Amanhã", "restaurante")
    museu = _com_tipos(
        _resultado("ChIJ-amanha", "Museu do Amanhã", "Rio de Janeiro", "-22.894", "-43.179"),
        ["museum", "tourist_attraction"],
    )
    _ligar(monkeypatch, [museu])

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert parada.id_lugar is None
    assert resultado.confirmadas == []
    assert resultado.nao_confirmadas == [parada]
    lugares.adicionar.assert_not_called()
    paradas.atualizar.assert_not_called()


def test_hospedagem_aceita_so_lodging(monkeypatch):
    servico, *_ = _identificacao(_destino())
    parada = _tipada("Hotel Copacabana Palace", "hospedagem")
    hotel = _com_tipos(
        _resultado("ChIJ-cop", "Hotel Copacabana Palace", "Rio de Janeiro", "-22.966", "-43.178"),
        ["lodging", "point_of_interest"],
    )
    _ligar(monkeypatch, [hotel])

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada]))

    assert resultado.confirmadas == [parada.id]


def test_deslocamento_chegada_e_livre_nao_consultam_o_google_nem_ficam_sem_local(monkeypatch):
    servico, *_ = _identificacao(_destino())
    paradas = [_tipada("Chegada ao Rio", "chegada"), _tipada("Tempo livre", "livre"), _tipada("Traslado", "deslocamento")]
    chamadas = _ligar(monkeypatch, [])

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert chamadas == []
    assert resultado.confirmadas == []
    assert resultado.nao_confirmadas == []  # não são "locais não confirmados": nunca tiveram marcador


def test_parada_sem_tipo_segue_a_regra_antiga(monkeypatch):
    servico, *_ = _identificacao(_destino())
    generica = _parada("Almoço", "Rio de Janeiro")
    chamadas = _ligar(monkeypatch, [])

    resultado = asyncio.run(servico.associar(_VIAGEM, [generica]))

    assert chamadas == []
    assert resultado.nao_confirmadas == []


# --- falha do Google não é engolida em silêncio -------------------------------------------------


def test_cota_do_google_e_sinalizada_e_para_as_consultas(monkeypatch):
    servico, *_ = _identificacao(_destino())
    paradas = [_tipada("Museu A", "atracao"), _tipada("Museu B", "atracao"), _tipada("Museu C", "atracao")]
    chamadas = _ligar(monkeypatch, erro=CotaDoGoogleExcedida())

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert resultado.cota_esgotada is True
    assert resultado.falhas_do_google == 1
    assert len(chamadas) == 1  # depois da cota, nenhuma consulta nova
    assert resultado.nao_confirmadas == paradas  # todas continuam pedindo lugar


def test_falha_comum_do_google_e_contada_sem_parar_as_demais(monkeypatch):
    servico, *_ = _identificacao(_destino())
    paradas = [_tipada("Museu A", "atracao"), _tipada("Museu B", "atracao")]
    chamadas = _ligar(monkeypatch, erro=GoogleMapsIndisponivel())

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert resultado.cota_esgotada is False
    assert resultado.falhas_do_google == 2
    assert len(chamadas) == 2
