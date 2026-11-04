import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.trajeto import AtualizacaoDeTrajeto, CadastroDeTrajeto, TrajetoSaida

_TRAJETO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_SAIDA = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_CHEGADA = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_pontas_diferentes_e_servico_padrao():
    padrao = CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_CHEGADA)
    assert padrao.servico == "rotas_do_google"
    assert padrao.transporte is None
    assert padrao.distancia_em_metros is None
    assert padrao.tempo_em_segundos is None
    assert padrao.data_calculo is None

    completo = CadastroDeTrajeto.model_validate(
        {
            "id_saida": str(_SAIDA),
            "id_chegada": str(_CHEGADA),
            "transporte": "  a pé  ",
            "distancia_em_metros": "400",
            "tempo_em_segundos": 0,
            "servico": "  rotas_do_google  ",
            "data_calculo": "2026-11-03T19:00:00Z",
        }
    )
    assert completo.id_saida == _SAIDA
    assert completo.id_chegada == _CHEGADA
    assert completo.id_saida != completo.id_chegada
    assert completo.transporte == "a pé"
    assert completo.distancia_em_metros == 400
    assert completo.tempo_em_segundos == 0
    assert completo.servico == "rotas_do_google"
    assert completo.data_calculo == _INSTANTE

    texto = "a" * 10000
    assert CadastroDeTrajeto(
        id_saida=_SAIDA,
        id_chegada=_CHEGADA,
        transporte=texto,
    ).transporte == texto


def test_rejeita_medidas_pontas_iguais_e_campos_protegidos():
    with pytest.raises(ValidationError) as distancia:
        CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_CHEGADA, distancia_em_metros=-1)
    assert _tipo(distancia.value) == "greater_than_equal"

    with pytest.raises(ValidationError) as tempo:
        CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_CHEGADA, tempo_em_segundos=True)
    assert _tipo(tempo.value) == "int_type"

    with pytest.raises(ValidationError) as fracao:
        CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_CHEGADA, distancia_em_metros=1.5)
    assert _tipo(fracao.value) == "int_type"

    with pytest.raises(ValidationError) as servico:
        CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_CHEGADA, servico="   ")
    assert _tipo(servico.value) == "string_too_short"

    with pytest.raises(ValidationError) as iguais:
        CadastroDeTrajeto(id_saida=_SAIDA, id_chegada=_SAIDA)
    assert _tipo(iguais.value) == "value_error"

    with pytest.raises(ValidationError) as ponta:
        CadastroDeTrajeto.model_validate(
            {"id_saida": "nao-e-uuid", "id_chegada": str(_CHEGADA)}
        )
    assert _tipo(ponta.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as faltou:
        CadastroDeTrajeto.model_validate({"id_saida": str(_SAIDA)})
    assert _tipo(faltou.value) == "missing"

    with pytest.raises(ValidationError) as ingênuo:
        CadastroDeTrajeto(
            id_saida=_SAIDA,
            id_chegada=_CHEGADA,
            data_calculo=datetime(2026, 11, 3, 19, 0),
        )
    assert _tipo(ingênuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as protegido:
        CadastroDeTrajeto.model_validate(
            {
                "id": str(_TRAJETO),
                "id_saida": str(_SAIDA),
                "id_chegada": str(_CHEGADA),
            }
        )
    assert _tipo(protegido.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_as_duas_pontas():
    vazio = AtualizacaoDeTrajeto()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("id_saida") is False
    assert vazio.foi_informado("id_chegada") is False
    assert vazio.id_saida is None
    assert vazio.id_chegada is None
    assert vazio.servico is None

    so_saida = AtualizacaoDeTrajeto(id_saida=_SAIDA)
    assert so_saida.campos_informados() == {"id_saida": _SAIDA}
    assert so_saida.foi_informado("id_chegada") is False

    apaga = AtualizacaoDeTrajeto.model_validate(
        {"transporte": "  ", "distancia_em_metros": None, "data_calculo": None}
    )
    assert apaga.campos_informados() == {
        "transporte": None,
        "distancia_em_metros": None,
        "data_calculo": None,
    }

    with pytest.raises(ValidationError) as iguais:
        AtualizacaoDeTrajeto(id_saida=_CHEGADA, id_chegada=_CHEGADA)
    assert _tipo(iguais.value) == "value_error"

    with pytest.raises(ValidationError) as ponta:
        AtualizacaoDeTrajeto.model_validate({"id_chegada": None})
    assert _tipo(ponta.value) == "uuid_type"

    with pytest.raises(ValidationError) as servico:
        AtualizacaoDeTrajeto.model_validate({"servico": None})
    assert _tipo(servico.value) == "string_type"


def test_saida_serializa_as_duas_pontas():
    assert set(TrajetoSaida.model_fields) == {
        "id",
        "id_saida",
        "id_chegada",
        "transporte",
        "distancia_em_metros",
        "tempo_em_segundos",
        "servico",
        "data_calculo",
    }

    saida = TrajetoSaida(
        id=_TRAJETO,
        id_saida=_SAIDA,
        id_chegada=_CHEGADA,
        transporte="a pé",
        distancia_em_metros=400,
        tempo_em_segundos=300,
        servico="rotas_do_google",
        data_calculo=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_saida": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "id_chegada": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
        "transporte": "a pé",
        "distancia_em_metros": 400,
        "tempo_em_segundos": 300,
        "servico": "rotas_do_google",
        "data_calculo": None,
    }

    with pytest.raises(ValidationError) as aninhado:
        TrajetoSaida.model_validate(
            {**saida.para_json(), "parada_saida": {}, "parada_chegada": {}}
        )
    assert _tipo(aninhado.value) == "extra_forbidden"
