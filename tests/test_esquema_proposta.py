import uuid
from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.proposta import (
    AtualizacaoDeProposta,
    CadastroDeProposta,
    DiaDeProposta,
    PropostaDetalhe,
    PropostaSaida,
)

_PROPOSTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_DIA = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_INSTANTE = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_rascunho_e_os_codigos_do_check():
    padrao = CadastroDeProposta(data_inicio=date(2026, 12, 1), quantidade_de_dias=4)
    assert padrao.data_inicio == date(2026, 12, 1)
    assert padrao.quantidade_de_dias == 4
    assert padrao.status_exibicao == "rascunho"
    assert "atual" not in CadastroDeProposta.model_fields
    assert "id_da_viagem" not in CadastroDeProposta.model_fields
    assert "numero_da_proposta" not in CadastroDeProposta.model_fields

    explicito = CadastroDeProposta.model_validate(
        {
            "data_inicio": "2026-12-01",
            "quantidade_de_dias": "4",
            "status_exibicao": "  aprovado_com_ressalvas  ",
        }
    )
    assert explicito.status_exibicao == "aprovado_com_ressalvas"
    assert CadastroDeProposta.model_validate(
        {
            "data_inicio": "2026-12-01",
            "quantidade_de_dias": 1,
            "status_exibicao": "aprovado",
        }
    ).status_exibicao == "aprovado"
    assert CadastroDeProposta.model_validate(
        {
            "data_inicio": "2026-12-01",
            "quantidade_de_dias": 1,
            "status_exibicao": "bloqueado",
        }
    ).status_exibicao == "bloqueado"


def test_rejeita_status_fora_da_lista_e_limites():
    with pytest.raises(ValidationError) as status:
        CadastroDeProposta(
            data_inicio=date(2026, 12, 1),
            quantidade_de_dias=4,
            status_exibicao="Aprovado",
        )
    assert _tipo(status.value) == "literal_error"

    with pytest.raises(ValidationError) as rotulo:
        CadastroDeProposta.model_validate(
            {
                "data_inicio": "2026-12-01",
                "quantidade_de_dias": 4,
                "status_exibicao": "aprovado com ressalvas",
            }
        )
    assert _tipo(rotulo.value) == "literal_error"

    with pytest.raises(ValidationError) as dias:
        CadastroDeProposta(data_inicio=date(2026, 12, 1), quantidade_de_dias=0)
    assert _tipo(dias.value) == "greater_than"

    with pytest.raises(ValidationError) as fracao:
        CadastroDeProposta(data_inicio=date(2026, 12, 1), quantidade_de_dias=4.0)
    assert _tipo(fracao.value) == "int_type"

    with pytest.raises(ValidationError) as hora:
        CadastroDeProposta.model_validate(
            {"data_inicio": "2026-12-01T10:00:00Z", "quantidade_de_dias": 4}
        )
    assert _tipo(hora.value) == "date_from_datetime_inexact"

    with pytest.raises(ValidationError) as faltou:
        CadastroDeProposta.model_validate({"status_exibicao": "rascunho"})
    assert {item["loc"] for item in faltou.value.errors()} == {
        ("data_inicio",),
        ("quantidade_de_dias",),
    }

    with pytest.raises(ValidationError) as protegido:
        CadastroDeProposta.model_validate(
            {
                "data_inicio": "2026-12-01",
                "quantidade_de_dias": 4,
                "id": str(_PROPOSTA),
                "id_da_viagem": str(_VIAGEM),
                "numero_da_proposta": 2,
                "atual": True,
                "data_criacao": "2026-12-01T15:00:00Z",
            }
        )
    assert {item["type"] for item in protegido.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in protegido.value.errors()} == {
        ("id",),
        ("id_da_viagem",),
        ("numero_da_proposta",),
        ("atual",),
        ("data_criacao",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeProposta()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("status_exibicao") is False
    assert vazio.status_exibicao is None
    assert vazio.data_inicio is None
    assert vazio.quantidade_de_dias is None

    troca = AtualizacaoDeProposta.model_validate(
        {"status_exibicao": "  bloqueado  ", "quantidade_de_dias": 3}
    )
    assert troca.campos_informados() == {
        "status_exibicao": "bloqueado",
        "quantidade_de_dias": 3,
    }
    assert troca.foi_informado("data_inicio") is False

    with pytest.raises(ValidationError) as status:
        AtualizacaoDeProposta.model_validate({"status_exibicao": None})
    assert _tipo(status.value) == "literal_error"

    with pytest.raises(ValidationError) as dia:
        AtualizacaoDeProposta.model_validate({"data_inicio": None})
    assert _tipo(dia.value) == "date_type"

    with pytest.raises(ValidationError) as dias:
        AtualizacaoDeProposta.model_validate({"quantidade_de_dias": None})
    assert _tipo(dias.value) == "int_type"

    with pytest.raises(ValidationError) as viagem:
        AtualizacaoDeProposta.model_validate({"id_da_viagem": str(_VIAGEM)})
    assert _tipo(viagem.value) == "extra_forbidden"

    with pytest.raises(ValidationError) as atual:
        AtualizacaoDeProposta.model_validate({"atual": True, "status_exibicao": "aprovado"})
    assert _tipo(atual.value) == "extra_forbidden"


def test_saida_serializa_status_atual_e_viagem():
    assert set(PropostaSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "numero_da_proposta",
        "status_exibicao",
        "atual",
        "data_inicio",
        "quantidade_de_dias",
        "data_criacao",
    }

    saida = PropostaSaida(
        id=_PROPOSTA,
        id_da_viagem=_VIAGEM,
        numero_da_proposta=1,
        status_exibicao="aprovado",
        atual=True,
        data_inicio=date(2026, 12, 1),
        quantidade_de_dias=4,
        data_criacao=_INSTANTE,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "numero_da_proposta": 1,
        "status_exibicao": "aprovado",
        "atual": True,
        "data_inicio": "2026-12-01",
        "quantidade_de_dias": 4,
        "data_criacao": "2026-12-01T15:00:00Z",
    }

    detalhe = PropostaDetalhe(
        **saida.model_dump(),
        dias=[
            DiaDeProposta(
                id=_DIA,
                numero_do_dia=1,
                data_dia=date(2026, 12, 1),
                titulo_do_dia="Chegada",
            )
        ],
    )
    corpo = detalhe.para_json()
    assert corpo["atual"] is True
    assert corpo["dias"] == [
        {
            "id": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
            "numero_do_dia": 1,
            "data_dia": "2026-12-01",
            "titulo_do_dia": "Chegada",
        }
    ]
    assert "viagem" not in corpo
    assert "avisos" not in corpo
    assert "geracao" not in corpo

    with pytest.raises(ValidationError) as ingênuo:
        PropostaSaida(
            id=_PROPOSTA,
            id_da_viagem=_VIAGEM,
            numero_da_proposta=1,
            status_exibicao="rascunho",
            atual=True,
            data_inicio=date(2026, 12, 1),
            quantidade_de_dias=4,
            data_criacao=datetime(2026, 12, 1, 15, 0),
        )
    assert _tipo(ingênuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as marca:
        PropostaSaida(
            id=_PROPOSTA,
            id_da_viagem=_VIAGEM,
            numero_da_proposta=1,
            status_exibicao="rascunho",
            atual=1,
            data_inicio=date(2026, 12, 1),
            quantidade_de_dias=4,
            data_criacao=_INSTANTE,
        )
    assert _tipo(marca.value) == "bool_type"
