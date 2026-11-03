import uuid
from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida

_DONO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_LUGAR = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _pedido(**alteracoes: object) -> dict[str, object]:
    dados: dict[str, object] = {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": "2026-12-01",
        "faixa_de_orcamento": "até 3.000",
    }
    dados.update(alteracoes)
    return dados


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_pedido_valido_e_opcionais():
    pedido = CadastroDeViagem.model_validate(
        {
            **_pedido(),
            "local_de_partida": "  São Paulo  ",
            "id_lugar_partida": str(_LUGAR),
            "atracoes": "  museus  ",
            "observacoes": "",
            "link_da_imagem_de_capa": "   ",
        }
    )

    assert pedido.local_de_partida == "São Paulo"
    assert pedido.id_lugar_partida == _LUGAR
    assert pedido.quantidade_de_dias == 4
    assert pedido.quantidade_de_viajantes == 2
    assert pedido.data_de_inicio == date(2026, 12, 1)
    assert pedido.faixa_de_orcamento == "ate_3000"
    assert pedido.moeda == "BRL"
    assert pedido.atracoes == "museus"
    assert pedido.observacoes is None
    assert pedido.link_da_imagem_de_capa is None
    assert pedido.resumo_do_roteiro is None

    rotulo = CadastroDeViagem(
        local_de_partida="Rio",
        quantidade_de_dias=1,
        quantidade_de_viajantes=1,
        data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="acima de 12.000",
    )
    assert rotulo.faixa_de_orcamento == "acima_12000"
    assert rotulo.moeda == "BRL"


def test_cadastro_exige_os_campos_obrigatorios():
    for campo in (
        "local_de_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
    ):
        dados = _pedido()
        dados.pop(campo)
        with pytest.raises(ValidationError) as erro:
            CadastroDeViagem.model_validate(dados)
        assert _tipo(erro.value) == "missing"
        assert erro.value.errors()[0]["loc"] == (campo,)


def test_rejeita_faixa_moeda_limites_e_tipos():
    with pytest.raises(ValidationError) as faixa:
        CadastroDeViagem.model_validate(_pedido(faixa_de_orcamento="barato"))
    assert _tipo(faixa.value) == "literal_error"

    with pytest.raises(ValidationError) as moeda:
        CadastroDeViagem.model_validate(_pedido(moeda="USD"))
    assert _tipo(moeda.value) == "literal_error"

    with pytest.raises(ValidationError) as dias:
        CadastroDeViagem.model_validate(_pedido(quantidade_de_dias=0))
    assert _tipo(dias.value) == "greater_than"

    with pytest.raises(ValidationError) as pessoas:
        CadastroDeViagem.model_validate(_pedido(quantidade_de_viajantes=True))
    assert _tipo(pessoas.value) == "int_type"

    with pytest.raises(ValidationError) as partida:
        CadastroDeViagem.model_validate(_pedido(local_de_partida="   "))
    assert _tipo(partida.value) == "string_too_short"

    with pytest.raises(ValidationError) as dia:
        CadastroDeViagem.model_validate(_pedido(data_de_inicio="2026-12-01T10:00:00Z"))
    assert _tipo(dia.value) == "date_from_datetime_inexact"

    texto = "a" * 10000
    assert CadastroDeViagem.model_validate(_pedido(atracoes=texto)).atracoes == texto


def test_dono_e_datas_do_banco_nao_entram_no_corpo():
    with pytest.raises(ValidationError) as erro:
        CadastroDeViagem.model_validate(
            {
                **_pedido(),
                "id": str(_VIAGEM),
                "id_do_usuario": str(_DONO),
                "data_criacao": "2026-11-03T19:00:00Z",
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert {item["type"] for item in erro.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in erro.value.errors()} == {
        ("id",),
        ("id_do_usuario",),
        ("data_criacao",),
        ("data_atualizacao",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeViagem()
    assert vazio.campos_informados() == {}
    assert vazio.moeda == "BRL"
    assert vazio.foi_informado("local_de_partida") is False
    assert vazio.foi_informado("moeda") is False
    assert vazio.local_de_partida is None

    apaga = AtualizacaoDeViagem.model_validate(
        {
            "id_lugar_partida": None,
            "atracoes": "",
            "observacoes": "  ",
        }
    )
    assert apaga.campos_informados() == {
        "id_lugar_partida": None,
        "atracoes": None,
        "observacoes": None,
    }
    assert apaga.foi_informado("faixa_de_orcamento") is False
    assert apaga.moeda == "BRL"

    troca = AtualizacaoDeViagem.model_validate(
        {"faixa_de_orcamento": "Ainda não defini", "quantidade_de_dias": "3"}
    )
    assert troca.campos_informados() == {
        "faixa_de_orcamento": "nao_definido",
        "quantidade_de_dias": 3,
    }

    with pytest.raises(ValidationError) as partida:
        AtualizacaoDeViagem.model_validate({"local_de_partida": None})
    assert _tipo(partida.value) == "string_type"

    with pytest.raises(ValidationError) as dias:
        AtualizacaoDeViagem.model_validate({"quantidade_de_dias": None})
    assert _tipo(dias.value) == "int_type"

    with pytest.raises(ValidationError) as faixa:
        AtualizacaoDeViagem.model_validate({"faixa_de_orcamento": None})
    assert _tipo(faixa.value) == "literal_error"

    with pytest.raises(ValidationError) as moeda:
        AtualizacaoDeViagem.model_validate({"moeda": None})
    assert _tipo(moeda.value) == "literal_error"

    with pytest.raises(ValidationError) as dono:
        AtualizacaoDeViagem.model_validate({"id_do_usuario": str(_DONO)})
    assert _tipo(dono.value) == "extra_forbidden"


def test_saida_serializa_o_pedido_e_o_dono():
    assert set(ViagemSaida.model_fields) == {
        "id",
        "id_do_usuario",
        "local_de_partida",
        "id_lugar_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
        "moeda",
        "atracoes",
        "observacoes",
        "link_da_imagem_de_capa",
        "resumo_do_roteiro",
        "data_criacao",
        "data_atualizacao",
    }

    saida = ViagemSaida(
        id=_VIAGEM,
        id_do_usuario=_DONO,
        local_de_partida="São Paulo",
        id_lugar_partida=None,
        quantidade_de_dias=4,
        quantidade_de_viajantes=2,
        data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="ate_3000",
        moeda="BRL",
        atracoes="museus",
        observacoes=None,
        link_da_imagem_de_capa=None,
        resumo_do_roteiro=None,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )

    assert saida.para_json() == {
        "id": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "id_do_usuario": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "local_de_partida": "São Paulo",
        "id_lugar_partida": None,
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": "2026-12-01",
        "faixa_de_orcamento": "ate_3000",
        "moeda": "BRL",
        "atracoes": "museus",
        "observacoes": None,
        "link_da_imagem_de_capa": None,
        "resumo_do_roteiro": None,
        "data_criacao": "2026-11-03T19:00:00Z",
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }

    with pytest.raises(ValidationError) as extra:
        ViagemSaida.model_validate({**saida.para_json(), "destinos": []})
    assert _tipo(extra.value) == "extra_forbidden"
