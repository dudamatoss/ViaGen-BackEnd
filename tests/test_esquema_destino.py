import uuid

import pytest
from pydantic import ValidationError

from app.esquemas.destino import (
    AtualizacaoDeDestino,
    CadastroDeDestino,
    DestinoSaida,
    ReordenacaoDeDestinos,
)

_DESTINO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_LUGAR = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_OUTRO = uuid.UUID("9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e")


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_nome_com_lugar_e_sem_lugar():
    com_lugar = CadastroDeDestino.model_validate(
        {"nome_destino": "  Paris  ", "id_lugar": str(_LUGAR)}
    )
    assert com_lugar.nome_destino == "Paris"
    assert com_lugar.id_lugar == _LUGAR

    sem_lugar = CadastroDeDestino(nome_destino="Paris, Londres")
    assert sem_lugar.nome_destino == "Paris, Londres"
    assert sem_lugar.id_lugar is None

    texto = "a" * 10000
    assert CadastroDeDestino(nome_destino=texto).nome_destino == texto


def test_rejeita_nome_vazio_e_identificadores_protegidos():
    with pytest.raises(ValidationError) as vazio:
        CadastroDeDestino(nome_destino="   ")
    assert _tipo(vazio.value) == "string_too_short"

    with pytest.raises(ValidationError) as lugar:
        CadastroDeDestino.model_validate({"nome_destino": "Paris", "id_lugar": "nao-e-uuid"})
    assert _tipo(lugar.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as protegido:
        CadastroDeDestino.model_validate(
            {
                "nome_destino": "Paris",
                "id": str(_DESTINO),
                "id_da_viagem": str(_VIAGEM),
                "ordem_do_destino": 1,
            }
        )
    assert {item["type"] for item in protegido.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in protegido.value.errors()} == {
        ("id",),
        ("id_da_viagem",),
        ("ordem_do_destino",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeDestino()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("nome_destino") is False
    assert vazio.foi_informado("id_lugar") is False
    assert vazio.nome_destino is None
    assert vazio.id_lugar is None

    apaga_lugar = AtualizacaoDeDestino.model_validate({"id_lugar": None})
    assert apaga_lugar.campos_informados() == {"id_lugar": None}
    assert apaga_lugar.foi_informado("nome_destino") is False

    troca = AtualizacaoDeDestino.model_validate(
        {"nome_destino": "  Roma  ", "id_lugar": str(_LUGAR)}
    )
    assert troca.campos_informados() == {
        "nome_destino": "Roma",
        "id_lugar": _LUGAR,
    }

    with pytest.raises(ValidationError) as nome:
        AtualizacaoDeDestino.model_validate({"nome_destino": None})
    assert _tipo(nome.value) == "string_type"

    with pytest.raises(ValidationError) as viagem:
        AtualizacaoDeDestino.model_validate(
            {"nome_destino": "Lisboa", "id_da_viagem": str(_VIAGEM)}
        )
    assert _tipo(viagem.value) == "extra_forbidden"

    with pytest.raises(ValidationError) as ordem:
        AtualizacaoDeDestino.model_validate({"ordem_do_destino": 1})
    assert _tipo(ordem.value) == "extra_forbidden"


def test_reordenacao_aceita_identificadores_e_rejeita_texto():
    pedido = ReordenacaoDeDestinos(ids=[_OUTRO, _DESTINO])
    assert pedido.ids == [_OUTRO, _DESTINO]
    assert ReordenacaoDeDestinos(ids=[]).ids == []

    with pytest.raises(ValidationError) as erro:
        ReordenacaoDeDestinos.model_validate({"ids": ["nao-e-uuid"]})
    assert _tipo(erro.value) == "uuid_parsing"


def test_saida_serializa_viagem_ordem_e_lugar_opcional():
    assert set(DestinoSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "ordem_do_destino",
        "nome_destino",
        "id_lugar",
    }

    saida = DestinoSaida(
        id=_DESTINO,
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino="Paris",
        id_lugar=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "ordem_do_destino": 1,
        "nome_destino": "Paris",
        "id_lugar": None,
    }

    com_lugar = DestinoSaida(
        id=_DESTINO,
        id_da_viagem=_VIAGEM,
        ordem_do_destino=2,
        nome_destino="Roma",
        id_lugar=_LUGAR,
    )
    assert com_lugar.para_json()["id_lugar"] == "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d"

    with pytest.raises(ValidationError) as extra:
        DestinoSaida.model_validate({**saida.para_json(), "viagem": {}})
    assert _tipo(extra.value) == "extra_forbidden"
