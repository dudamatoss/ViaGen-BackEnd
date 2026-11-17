import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.aviso_roteiro import (
    AtualizacaoDeAvisoRoteiro,
    AvisoRoteiroSaida,
    CadastroDeAvisoRoteiro,
)
from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida

_AVISO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_PROPOSTA = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_CHAMADA = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_PARADA = uuid.UUID("9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def _minimo() -> dict[str, str]:
    return {
        "conferencia": "formato",
        "decisao": "mostrar_com_aviso",
        "problema": "formato_incompleto",
        "mensagem": "Falta um dia no roteiro.",
    }


def test_papeis_e_campos():
    assert issubclass(CadastroDeAvisoRoteiro, EsquemaCadastro)
    assert issubclass(AtualizacaoDeAvisoRoteiro, EsquemaAtualizacao)
    assert issubclass(AvisoRoteiroSaida, EsquemaSaida)
    assert set(CadastroDeAvisoRoteiro.model_fields) == {
        "conferencia",
        "decisao",
        "problema",
        "mensagem",
        "id_chamada",
        "id_parada",
    }
    assert "id_proposta" not in CadastroDeAvisoRoteiro.model_fields
    assert "id_proposta" not in AtualizacaoDeAvisoRoteiro.model_fields
    assert set(AvisoRoteiroSaida.model_fields) == {
        "id",
        "id_proposta",
        "id_chamada",
        "id_parada",
        "conferencia",
        "decisao",
        "problema",
        "mensagem",
        "data_criacao",
    }


def test_cadastro_aceita_codigos_e_vinculos_opcionais():
    aviso = CadastroDeAvisoRoteiro.model_validate(
        {
            **_minimo(),
            "conferencia": "  lugar  ",
            "decisao": " nao_mostrar ",
            "problema": " dia_sem_parada ",
            "mensagem": "  A parada não tem dia.  ",
            "id_chamada": str(_CHAMADA),
            "id_parada": None,
        }
    )
    assert aviso.conferencia == "lugar"
    assert aviso.decisao == "nao_mostrar"
    assert aviso.problema == "dia_sem_parada"
    assert aviso.mensagem == "A parada não tem dia."
    assert aviso.id_chamada == _CHAMADA
    assert aviso.id_parada is None
    assert "id_parada" in aviso.model_fields_set

    sem_vinculo = CadastroDeAvisoRoteiro(**_minimo())
    assert sem_vinculo.id_chamada is None
    assert "id_chamada" not in sem_vinculo.model_fields_set

    frase = "a" * 1000
    assert CadastroDeAvisoRoteiro(**{**_minimo(), "mensagem": frase}).mensagem == frase
    with pytest.raises(ValidationError) as longa:
        CadastroDeAvisoRoteiro(**{**_minimo(), "mensagem": frase + "a"})
    assert _tipo(longa.value) == "string_too_long"
    assert CadastroDeAvisoRoteiro(**{**_minimo(), "problema": "a" * 64}).problema == "a" * 64


def test_rejeita_codigos_frase_vazia_e_a_proposta_no_cadastro():
    with pytest.raises(ValidationError) as falta:
        CadastroDeAvisoRoteiro.model_validate({k: v for k, v in _minimo().items() if k != "mensagem"})
    assert _tipo(falta.value) == "missing"

    with pytest.raises(ValidationError) as conferencia:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "conferencia": "mapa"})
    assert _tipo(conferencia.value) == "literal_error"

    with pytest.raises(ValidationError) as decisao:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "decisao": "mostrar"})
    assert _tipo(decisao.value) == "literal_error"

    with pytest.raises(ValidationError) as problema:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "problema": "Falta um dia"})
    assert _tipo(problema.value) == "literal_error"

    with pytest.raises(ValidationError) as longo:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "problema": "a" * 65})
    assert _tipo(longo.value) == "literal_error"

    with pytest.raises(ValidationError) as vazio:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "mensagem": "   "})
    assert _tipo(vazio.value) == "string_too_short"

    with pytest.raises(ValidationError) as chamada:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "id_chamada": "nao-e-uuid"})
    assert _tipo(chamada.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as numero:
        CadastroDeAvisoRoteiro.model_validate({**_minimo(), "id_parada": 1})
    assert _tipo(numero.value) == "uuid_type"

    with pytest.raises(ValidationError) as proposta:
        CadastroDeAvisoRoteiro.model_validate(
            {**_minimo(), "id_proposta": str(_PROPOSTA), "gravidade": "alta"}
        )
    assert _tipo(proposta.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_recusa_a_proposta():
    vazio = AtualizacaoDeAvisoRoteiro()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("conferencia") is False
    assert vazio.id_chamada is None

    so_frase = AtualizacaoDeAvisoRoteiro.model_validate(
        {"mensagem": "  A visita fica fora do horário.  "}
    )
    assert so_frase.campos_informados() == {"mensagem": "A visita fica fora do horário."}
    assert so_frase.decisao is None

    apaga = AtualizacaoDeAvisoRoteiro.model_validate({"id_chamada": None, "id_parada": None})
    assert apaga.campos_informados() == {"id_chamada": None, "id_parada": None}

    with pytest.raises(ValidationError) as conferencia:
        AtualizacaoDeAvisoRoteiro.model_validate({"conferencia": None})
    assert _tipo(conferencia.value) == "literal_error"

    with pytest.raises(ValidationError) as decisao:
        AtualizacaoDeAvisoRoteiro(decisao="mostrar")
    assert _tipo(decisao.value) == "literal_error"

    with pytest.raises(ValidationError) as problema:
        AtualizacaoDeAvisoRoteiro(problema="Falta um dia")
    assert _tipo(problema.value) == "literal_error"

    with pytest.raises(ValidationError) as mensagem:
        AtualizacaoDeAvisoRoteiro.model_validate({"mensagem": None})
    assert _tipo(mensagem.value) == "string_type"

    with pytest.raises(ValidationError) as vinculo:
        AtualizacaoDeAvisoRoteiro.model_validate(
            {
                "mensagem": "Certo",
                "id_proposta": str(_PROPOSTA),
                "data_criacao": "2026-11-03T19:00:00Z",
                "status_exibicao": "bloqueado",
            }
        )
    assert _tipo(vinculo.value) == "extra_forbidden"


def test_saida_serializa_proposta_chamada_e_criacao():
    saida = AvisoRoteiroSaida(
        id=_AVISO,
        id_proposta=_PROPOSTA,
        id_chamada=_CHAMADA,
        id_parada=_PARADA,
        conferencia="horario",
        decisao="nao_mostrar",
        problema="fora_do_horario",
        mensagem="A visita fica fora do horário.",
        data_criacao=_INSTANTE,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_proposta": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "id_chamada": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
        "id_parada": "9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e",
        "conferencia": "horario",
        "decisao": "nao_mostrar",
        "problema": "fora_do_horario",
        "mensagem": "A visita fica fora do horário.",
        "data_criacao": "2026-11-03T19:00:00Z",
    }

    sem_vinculo = AvisoRoteiroSaida(
        id=_AVISO,
        id_proposta=_PROPOSTA,
        id_chamada=None,
        id_parada=None,
        conferencia="formato",
        decisao="mostrar_com_aviso",
        problema="formato_incompleto",
        mensagem="Falta um dia no roteiro.",
        data_criacao=_INSTANTE,
    )
    assert sem_vinculo.para_json()["id_chamada"] is None

    with pytest.raises(ValidationError) as ingenuo:
        AvisoRoteiroSaida(
            id=_AVISO,
            id_proposta=_PROPOSTA,
            id_chamada=None,
            id_parada=None,
            conferencia="formato",
            decisao="mostrar_com_aviso",
            problema="formato_incompleto",
            mensagem="Falta um dia no roteiro.",
            data_criacao=datetime(2026, 11, 3, 19, 0),
        )
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as aninhada:
        AvisoRoteiroSaida.model_validate(
            {**saida.para_json(), "proposta": {}, "chamada": {}, "parada": {}}
        )
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco():
    texto = Path("app/esquemas/aviso_roteiro.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
