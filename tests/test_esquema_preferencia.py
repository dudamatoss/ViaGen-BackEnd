import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.preferencia import (
    AtualizacaoDePreferencia,
    CadastroDePreferencia,
    PreferenciaSaida,
)

_ID = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_codigo_rotulo_e_campos_opcionais():
    pedido = CadastroDePreferencia.model_validate(
        {
            "estilo_de_viagem": "  Econômico  ",
            "tipo_de_acomodacao": "Hotel",
            "interesses": "  museus  ",
            "destinos_que_quer_evitar": "",
        }
    )

    assert pedido.estilo_de_viagem == "economico"
    assert pedido.tipo_de_acomodacao == "hotel"
    assert pedido.interesses == "museus"
    assert pedido.destinos_que_quer_evitar is None

    vazio = CadastroDePreferencia()
    assert vazio.estilo_de_viagem is None
    assert vazio.tipo_de_acomodacao is None
    assert vazio.interesses is None
    assert vazio.destinos_que_quer_evitar is None

    codigo = CadastroDePreferencia(
        estilo_de_viagem="relaxante",
        tipo_de_acomodacao="pousada",
    )
    assert codigo.estilo_de_viagem == "relaxante"
    assert codigo.tipo_de_acomodacao == "pousada"


def test_rejeita_codigo_fora_do_check_e_campo_protegido():
    with pytest.raises(ValidationError) as estilo:
        CadastroDePreferencia(estilo_de_viagem="ECONÔMICO")
    assert _tipo(estilo.value) == "literal_error"

    with pytest.raises(ValidationError) as acomodacao:
        CadastroDePreferencia(tipo_de_acomodacao="Pousada luxo")
    assert _tipo(acomodacao.value) == "literal_error"

    with pytest.raises(ValidationError) as numero:
        CadastroDePreferencia.model_validate({"estilo_de_viagem": 1})
    assert _tipo(numero.value) == "literal_error"

    with pytest.raises(ValidationError) as protegido:
        CadastroDePreferencia.model_validate(
            {
                "estilo_de_viagem": "cultural",
                "id_do_usuario": str(_ID),
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert {erro["type"] for erro in protegido.value.errors()} == {"extra_forbidden"}
    assert {erro["loc"] for erro in protegido.value.errors()} == {
        ("id_do_usuario",),
        ("data_atualizacao",),
    }


def test_texto_livre_tem_teto_de_500_e_vazio_fica_nulo():
    texto = "a" * 500
    pedido = CadastroDePreferencia(interesses=texto, destinos_que_quer_evitar="   ")

    assert pedido.interesses == texto
    assert pedido.destinos_que_quer_evitar is None


def test_atualizacao_separa_campo_omitido_de_nulo():
    vazio = AtualizacaoDePreferencia()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("estilo_de_viagem") is False
    assert vazio.estilo_de_viagem is None

    apaga = AtualizacaoDePreferencia.model_validate(
        {
            "estilo_de_viagem": None,
            "tipo_de_acomodacao": "",
            "interesses": "  ",
        }
    )
    assert apaga.campos_informados() == {
        "estilo_de_viagem": None,
        "tipo_de_acomodacao": None,
        "interesses": None,
    }
    assert apaga.foi_informado("destinos_que_quer_evitar") is False

    troca = AtualizacaoDePreferencia.model_validate({"estilo_de_viagem": "Cultural"})
    assert troca.campos_informados() == {"estilo_de_viagem": "cultural"}
    assert troca.foi_informado("tipo_de_acomodacao") is False


def test_saida_serializa_codigo_uuid_e_instante():
    assert set(PreferenciaSaida.model_fields) == {
        "id_do_usuario",
        "estilo_de_viagem",
        "tipo_de_acomodacao",
        "interesses",
        "destinos_que_quer_evitar",
        "data_atualizacao",
    }

    saida = PreferenciaSaida(
        id_do_usuario=_ID,
        estilo_de_viagem="economico",
        tipo_de_acomodacao="hotel",
        interesses="museus",
        destinos_que_quer_evitar=None,
        data_atualizacao=_INSTANTE,
    )

    assert saida.para_json() == {
        "id_do_usuario": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "estilo_de_viagem": "economico",
        "tipo_de_acomodacao": "hotel",
        "interesses": "museus",
        "destinos_que_quer_evitar": None,
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }

    with pytest.raises(ValidationError) as extra:
        PreferenciaSaida.model_validate({**saida.para_json(), "usuario": "conta"})
    assert _tipo(extra.value) == "extra_forbidden"
