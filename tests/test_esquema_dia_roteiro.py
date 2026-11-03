import uuid
from datetime import date

import pytest
from pydantic import ValidationError

from app.esquemas.dia_roteiro import (
    AtualizacaoDeDiaRoteiro,
    CadastroDeDiaRoteiro,
    DiaRoteiroSaida,
)

_DIA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_PROPOSTA = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_dia_com_titulo_e_sem_titulo():
    com_titulo = CadastroDeDiaRoteiro.model_validate(
        {
            "numero_do_dia": "2",
            "data_dia": "2026-12-02",
            "titulo_do_dia": "  Olinda  ",
        }
    )
    assert com_titulo.numero_do_dia == 2
    assert com_titulo.data_dia == date(2026, 12, 2)
    assert com_titulo.titulo_do_dia == "Olinda"

    sem_titulo = CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=date(2026, 12, 1))
    assert sem_titulo.titulo_do_dia is None
    assert CadastroDeDiaRoteiro(
        numero_do_dia=1,
        data_dia=date(2026, 12, 1),
        titulo_do_dia="   ",
    ).titulo_do_dia is None

    texto = "a" * 10000
    assert (
        CadastroDeDiaRoteiro(
            numero_do_dia=1,
            data_dia=date(2026, 12, 1),
            titulo_do_dia=texto,
        ).titulo_do_dia
        == texto
    )
    assert "id_proposta" not in CadastroDeDiaRoteiro.model_fields


def test_rejeita_numero_data_e_proposta_no_corpo():
    with pytest.raises(ValidationError) as zero:
        CadastroDeDiaRoteiro(numero_do_dia=0, data_dia=date(2026, 12, 1))
    assert _tipo(zero.value) == "greater_than"

    with pytest.raises(ValidationError) as fracao:
        CadastroDeDiaRoteiro(numero_do_dia=1.5, data_dia=date(2026, 12, 1))
    assert _tipo(fracao.value) == "int_type"

    with pytest.raises(ValidationError) as hora:
        CadastroDeDiaRoteiro.model_validate(
            {"numero_do_dia": 1, "data_dia": "2026-12-01T10:00:00Z"}
        )
    assert _tipo(hora.value) == "date_from_datetime_inexact"

    with pytest.raises(ValidationError) as faltou:
        CadastroDeDiaRoteiro(numero_do_dia=1)
    assert _tipo(faltou.value) == "missing"

    with pytest.raises(ValidationError) as titulo:
        CadastroDeDiaRoteiro.model_validate(
            {"numero_do_dia": 1, "data_dia": "2026-12-01", "titulo_do_dia": 1}
        )
    assert _tipo(titulo.value) == "string_type"

    with pytest.raises(ValidationError) as protegido:
        CadastroDeDiaRoteiro.model_validate(
            {
                "numero_do_dia": 1,
                "data_dia": "2026-12-01",
                "id": str(_DIA),
                "id_proposta": str(_PROPOSTA),
            }
        )
    assert {item["type"] for item in protegido.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in protegido.value.errors()} == {
        ("id",),
        ("id_proposta",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeDiaRoteiro()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("numero_do_dia") is False
    assert vazio.foi_informado("data_dia") is False
    assert vazio.foi_informado("titulo_do_dia") is False
    assert vazio.numero_do_dia is None
    assert vazio.data_dia is None
    assert vazio.titulo_do_dia is None

    apaga_titulo = AtualizacaoDeDiaRoteiro.model_validate({"titulo_do_dia": "  "})
    assert apaga_titulo.campos_informados() == {"titulo_do_dia": None}

    troca = AtualizacaoDeDiaRoteiro.model_validate(
        {"numero_do_dia": 2, "data_dia": "2026-12-02", "titulo_do_dia": "Passeio"}
    )
    assert troca.campos_informados() == {
        "numero_do_dia": 2,
        "data_dia": date(2026, 12, 2),
        "titulo_do_dia": "Passeio",
    }

    with pytest.raises(ValidationError) as numero:
        AtualizacaoDeDiaRoteiro.model_validate({"numero_do_dia": None})
    assert _tipo(numero.value) == "int_type"

    with pytest.raises(ValidationError) as dia:
        AtualizacaoDeDiaRoteiro.model_validate({"data_dia": None})
    assert _tipo(dia.value) == "date_type"

    with pytest.raises(ValidationError) as proposta:
        AtualizacaoDeDiaRoteiro.model_validate({"id_proposta": str(_PROPOSTA)})
    assert _tipo(proposta.value) == "extra_forbidden"


def test_saida_serializa_proposta_e_titulo_opcional():
    assert set(DiaRoteiroSaida.model_fields) == {
        "id",
        "id_proposta",
        "numero_do_dia",
        "data_dia",
        "titulo_do_dia",
    }

    saida = DiaRoteiroSaida(
        id=_DIA,
        id_proposta=_PROPOSTA,
        numero_do_dia=1,
        data_dia=date(2026, 12, 1),
        titulo_do_dia=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_proposta": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "numero_do_dia": 1,
        "data_dia": "2026-12-01",
        "titulo_do_dia": None,
    }

    with pytest.raises(ValidationError) as parada:
        DiaRoteiroSaida.model_validate({**saida.para_json(), "paradas": []})
    assert _tipo(parada.value) == "extra_forbidden"
