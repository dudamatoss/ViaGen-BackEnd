"""Cidade, região e país não valem como coordenada exata de uma parada. Sem rede nem banco."""

import uuid
from decimal import Decimal

import pytest

from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas.identificacao import cadastro_aceito, e_area_administrativa, resultado_unico
from app.mapas.pesquisa import _MASCARA_DA_IDENTIFICACAO, _MASCARA_DO_DETALHE, _cadastro, ler_busca
from app.modelos.parada import Parada

_RIO = (-23.1, -43.8, -22.7, -43.0)


def _parada(nome: str) -> Parada:
    return Parada(
        id=uuid.uuid4(),
        id_do_dia=uuid.uuid4(),
        ordem_no_dia=1,
        nome_da_parada=nome,
        cidade="Rio de Janeiro",
        pais="Brasil",
    )


def _lugar_do_google(nome: str, tipos: list[str] | None, latitude=-22.9519, longitude=-43.2105) -> dict:
    corpo = {
        "id": "ChIJ-teste",
        "displayName": {"text": nome},
        "formattedAddress": f"{nome}, Rio de Janeiro - RJ, Brasil",
        "location": {"latitude": latitude, "longitude": longitude},
        "addressComponents": [
            {"longText": "Rio de Janeiro", "shortText": "Rio de Janeiro", "types": ["administrative_area_level_2"]},
            {"longText": "Brasil", "shortText": "BR", "types": ["country"]},
        ],
    }
    if tipos is not None:
        corpo["types"] = tipos
    return corpo


def _busca(nome: str, tipos: list[str] | None) -> ResultadoDePesquisa | None:
    resultados = ler_busca({"places": [_lugar_do_google(nome, tipos)]})
    return resultado_unico(resultados, _parada(nome), _RIO)


def _detalhe(nome: str, tipos: list[str] | None) -> bool:
    dados = _cadastro(_lugar_do_google(nome, tipos), "ChIJ-teste")
    return cadastro_aceito(dados, _parada(nome), _RIO)


def test_a_mascara_pede_os_tipos_na_busca_e_no_detalhe():
    assert "places.types" in _MASCARA_DA_IDENTIFICACAO.split(",")
    assert "types" in _MASCARA_DO_DETALHE.split(",")


def test_estabelecimento_e_aceito_na_busca_e_no_detalhe():
    tipos = ["restaurant", "food", "point_of_interest", "establishment"]

    assert _busca("Confeitaria Colombo", tipos) is not None
    assert _detalhe("Confeitaria Colombo", tipos) is True


def test_cristo_redentor_como_atracao_turistica_e_aceito():
    tipos = ["tourist_attraction", "point_of_interest", "establishment"]

    escolhido = _busca("Cristo Redentor", tipos)

    assert escolhido is not None
    assert escolhido.tipos == tipos
    assert (escolhido.latitude, escolhido.longitude) == (Decimal("-22.9519"), Decimal("-43.2105"))
    assert _detalhe("Cristo Redentor", tipos) is True


@pytest.mark.parametrize(
    "tipos",
    [
        ["locality", "political"],
        ["administrative_area_level_1", "political"],
        ["administrative_area_level_2", "political"],
        ["country", "political"],
        ["postal_code"],
        ["colloquial_area", "political"],
        ["political"],
        ["political", "geocode"],
    ],
)
def test_cidade_regiao_ou_pais_nao_vira_coordenada_exata(tipos):
    # Parada chamada "Rio de Janeiro": o nome, o país e o retângulo da cidade batem.
    assert _busca("Rio de Janeiro", tipos) is None
    assert _detalhe("Rio de Janeiro", tipos) is False
    assert e_area_administrativa(tipos) is True


@pytest.mark.parametrize(
    "tipos",
    [
        ["sublocality_level_1", "sublocality", "political"],
        ["neighborhood", "political"],
        ["tourist_attraction", "point_of_interest", "establishment"],
        ["park", "point_of_interest", "establishment"],
    ],
)
def test_bairro_e_ponto_de_interesse_continuam_aceitos(tipos):
    assert _busca("Copacabana", tipos) is not None
    assert _detalhe("Copacabana", tipos) is True
    assert e_area_administrativa(tipos) is False


@pytest.mark.parametrize("tipos", [None, []])
def test_sem_tipos_mantem_o_comportamento_atual(tipos):
    assert _busca("Rio de Janeiro", tipos) is not None
    assert _detalhe("Rio de Janeiro", tipos) is True
    assert e_area_administrativa(tipos) is False


def test_area_entre_resultados_nao_atrapalha_o_unico_ponto_de_interesse():
    resultados = ler_busca(
        {
            "places": [
                {**_lugar_do_google("Cristo Redentor", ["tourist_attraction", "point_of_interest"]), "id": "ChIJ-cristo"},
                {**_lugar_do_google("Rio de Janeiro", ["locality", "political"]), "id": "ChIJ-cidade"},
            ]
        }
    )

    escolhido = resultado_unico(resultados, _parada("Cristo Redentor"), _RIO)

    assert escolhido is not None and escolhido.id_google == "ChIJ-cristo"


def test_tipos_nao_entram_no_contrato_publico():
    resultado = ler_busca({"places": [_lugar_do_google("Cristo Redentor", ["tourist_attraction"])]})[0]

    assert resultado.tipos == ["tourist_attraction"]
    assert "tipos" not in resultado.model_dump() and "_tipos" not in resultado.model_dump()
    assert "tipos" not in resultado.model_dump(mode="json")
    esquema = ResultadoDePesquisa.model_json_schema(mode="serialization")["properties"]
    assert "tipos" not in esquema and "_tipos" not in esquema


# ---- correções pós-revisão -------------------------------------------------

import asyncio
from unittest.mock import AsyncMock

from app.configuracao import Configuracao
from app.modelos.lugar import Lugar
from app.servicos.identificacao_de_parada import (
    IdentificacaoDeParada,
    _cadastro_da_busca,
    _coordenada_aceita,
)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32,
        viagen_jwt_minutos=30,
        openai_api_key="chave-de-teste",
        openai_model="modelo-de-teste",
        openai_timeout=30,
        google_maps_api_key="chave-de-teste",
    )


def _gravado(nome: str) -> Lugar:
    return Lugar(
        id=uuid.uuid4(),
        id_google="ChIJ-teste",
        nome_do_lugar=nome,
        endereco_completo=f"{nome}, Rio de Janeiro - RJ, Brasil",
        cidade="Rio de Janeiro",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal("-22.9519"),
        longitude=Decimal("-43.2105"),
        tipo_busca="busca_de_texto_no_google",
    )


def test_cadastro_da_busca_preserva_os_tipos_do_resultado():
    resultado = ler_busca({"places": [_lugar_do_google("Cristo Redentor", ["tourist_attraction", "establishment"])]})[0]

    cadastro = _cadastro_da_busca(resultado)

    assert cadastro.tipos == ["tourist_attraction", "establishment"]
    assert cadastro.tipos is not resultado.tipos


def test_cadastro_da_busca_com_area_e_recusado_sem_depender_de_outra_checagem():
    resultado = ler_busca({"places": [_lugar_do_google("Rio de Janeiro", ["locality", "political"])]})[0]

    assert cadastro_aceito(_cadastro_da_busca(resultado), _parada("Rio de Janeiro"), _RIO) is False


def test_lugar_existente_reutilizado_considera_os_tipos_da_busca_atual():
    existente = _gravado("Rio de Janeiro")
    parada = _parada("Rio de Janeiro")

    assert _coordenada_aceita(existente, parada, _RIO) is True  # sem tipos: como antes
    assert _coordenada_aceita(existente, parada, _RIO, ["locality", "political"]) is False
    assert _coordenada_aceita(existente, parada, _RIO, ["tourist_attraction", "point_of_interest"]) is True


def test_busca_que_reutiliza_lugar_existente_recusa_resultado_de_area(monkeypatch):
    sessao, lugares, paradas, destinos, pontos = (AsyncMock() for _ in range(5))
    existente = _gravado("Rio de Janeiro")
    lugares.buscar_por_ids.return_value = []
    lugares.buscar_por_id_google.return_value = existente
    destinos.listar.return_value = []
    pontos.listar_dos_destinos.return_value = []
    servico = IdentificacaoDeParada(sessao, lugares, paradas, destinos, pontos, _configuracao())
    parada = _parada("Rio de Janeiro")
    area = ler_busca({"places": [_lugar_do_google("Rio de Janeiro", ["locality", "political"])]})[0]

    async def busca(*_args, **_kwargs):
        return [area]

    # Isola o ramo "lugar já gravado": a escolha única entrega o resultado de área.
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.resultado_unico", lambda *_a, **_k: area)

    asyncio.run(servico.associar(uuid.uuid4(), [parada]))

    assert parada.id_lugar is None
    paradas.atualizar.assert_not_called()
    lugares.adicionar.assert_not_called()


@pytest.mark.parametrize(
    "tipos",
    [
        ["colloquial_area", "point_of_interest", "establishment"],
        ["political", "point_of_interest"],
    ],
)
def test_colloquial_area_e_political_junto_de_ponto_de_interesse_sao_aceitos(tipos):
    assert e_area_administrativa(tipos) is False
    assert _busca("Parque Nacional da Tijuca", tipos) is not None
    assert _detalhe("Parque Nacional da Tijuca", tipos) is True


@pytest.mark.parametrize("tipos", [["locality", "political"], ["colloquial_area", "political"], ["country"]])
def test_area_sem_ponto_de_interesse_continua_recusada(tipos):
    assert e_area_administrativa(tipos) is True


@pytest.mark.parametrize(
    "tipos",
    [
        ["locality", "tourist_attraction"],
        ["locality", "political", "tourist_attraction", "point_of_interest"],
        ["administrative_area_level_2", "establishment"],
        ["administrative_area_level_1", "point_of_interest"],
        ["country", "point_of_interest"],
        ["postal_code", "establishment"],
        ["postal_town", "tourist_attraction"],
    ],
)
def test_cidade_regiao_ou_pais_e_recusado_mesmo_com_ponto_de_interesse(tipos):
    # Regra de revisão: 'Paraty' (locality + tourist_attraction) segue sendo a cidade.
    assert e_area_administrativa(tipos) is True
    assert _busca("Paraty", tipos) is None
    assert _detalhe("Paraty", tipos) is False
