import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaSaida
from app.esquemas.conversa import ConversaSaida

_CONVERSA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def _corpo() -> dict[str, str]:
    return {
        "id": str(_CONVERSA),
        "id_da_viagem": str(_VIAGEM),
        "data_criacao": "2026-11-03T19:00:00Z",
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }


def test_so_ha_resposta():
    import app.esquemas.conversa as modulo

    assert issubclass(ConversaSaida, EsquemaSaida)
    assert not hasattr(modulo, "CadastroDeConversa")
    assert not hasattr(modulo, "AtualizacaoDeConversa")
    assert set(ConversaSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "data_criacao",
        "data_atualizacao",
    }


def test_saida_serializa_viagem_e_instantes():
    saida = ConversaSaida(
        id=_CONVERSA,
        id_da_viagem=_VIAGEM,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "data_criacao": "2026-11-03T19:00:00Z",
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }

    texto = ConversaSaida.model_validate(_corpo())
    assert texto.id == _CONVERSA
    assert texto.id_da_viagem == _VIAGEM
    assert texto.data_criacao == _INSTANTE
    assert texto.data_atualizacao == _INSTANTE


def test_rejeita_campo_protegido_instante_ingenuo_e_mensagem_aninhada():
    with pytest.raises(ValidationError) as falta:
        ConversaSaida.model_validate({"id": str(_CONVERSA), "id_da_viagem": str(_VIAGEM)})
    assert _tipo(falta.value) == "missing"

    with pytest.raises(ValidationError) as viagem:
        ConversaSaida.model_validate({**_corpo(), "id_da_viagem": "nao-e-uuid"})
    assert _tipo(viagem.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as numero:
        ConversaSaida.model_validate({**_corpo(), "id": 1})
    assert _tipo(numero.value) == "uuid_type"

    with pytest.raises(ValidationError) as ingenuo:
        ConversaSaida(
            id=_CONVERSA,
            id_da_viagem=_VIAGEM,
            data_criacao=datetime(2026, 11, 3, 19, 0),
            data_atualizacao=_INSTANTE,
        )
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as instante:
        ConversaSaida.model_validate({**_corpo(), "data_atualizacao": 1})
    assert _tipo(instante.value) == "datetime_type"

    with pytest.raises(ValidationError) as aninhada:
        ConversaSaida.model_validate({**_corpo(), "mensagens": [], "viagem": {}})
    assert _tipo(aninhada.value) == "extra_forbidden"
