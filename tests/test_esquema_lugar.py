import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.esquemas.lugar import AtualizacaoDeLugar, CadastroDeLugar, LugarSaida

_LUGAR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def _base(**alteracoes: object) -> dict[str, object]:
    dados: dict[str, object] = {
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "tipo_busca": "busca_de_texto_no_google",
    }
    dados.update(alteracoes)
    return dados


def test_cadastro_aceita_lugar_sem_coordenada_e_com_o_par():
    sem_ponto = CadastroDeLugar.model_validate(
        _base(cidade="  Paris  ", pais="   ", sigla_do_pais="  FR  ")
    )
    assert sem_ponto.id_google == "google-paris"
    assert sem_ponto.cidade == "Paris"
    assert sem_ponto.pais is None
    assert sem_ponto.sigla_do_pais == "FR"
    assert sem_ponto.latitude is None
    assert sem_ponto.longitude is None
    assert sem_ponto.tipo_busca == "busca_de_texto_no_google"

    com_ponto = CadastroDeLugar.model_validate(
        _base(
            latitude="48.856613",
            longitude="-2.352222",
            tipo_busca="  geocodificacao  ",
            endereco_completo="",
        )
    )
    assert com_ponto.latitude == Decimal("48.856613")
    assert com_ponto.longitude == Decimal("-2.352222")
    assert com_ponto.tipo_busca == "geocodificacao"
    assert com_ponto.endereco_completo is None
    assert CadastroDeLugar(**_base(latitude=Decimal("-90"), longitude=Decimal("180")))

    texto = "a" * 10000
    assert CadastroDeLugar(**_base(nome_do_lugar=texto)).nome_do_lugar == texto
    repetido = CadastroDeLugar(**_base())
    assert repetido.id_google == sem_ponto.id_google


def test_rejeita_tipo_coordenada_e_sigla_invalidos():
    with pytest.raises(ValidationError) as codigo:
        CadastroDeLugar(**_base(id_google="   "))
    assert _tipo(codigo.value) == "string_too_short"

    with pytest.raises(ValidationError) as tipo:
        CadastroDeLugar(**_base(tipo_busca="mapa"))
    assert _tipo(tipo.value) == "literal_error"

    with pytest.raises(ValidationError) as incompleta:
        CadastroDeLugar(**_base(latitude=Decimal("48.8")))
    assert _tipo(incompleta.value) == "value_error"

    with pytest.raises(ValidationError) as latitude:
        CadastroDeLugar(**_base(latitude=Decimal("91"), longitude=Decimal("0")))
    assert _tipo(latitude.value) == "less_than_equal"

    with pytest.raises(ValidationError) as longitude:
        CadastroDeLugar(**_base(latitude=Decimal("0"), longitude=Decimal("-181")))
    assert _tipo(longitude.value) == "greater_than_equal"

    with pytest.raises(ValidationError) as escala:
        CadastroDeLugar(**_base(latitude="48.8566131", longitude="2.352222"))
    assert _tipo(escala.value) == "decimal_max_places"

    with pytest.raises(ValidationError) as flutuante:
        CadastroDeLugar(**_base(latitude=48.8, longitude=2.3))
    assert _tipo(flutuante.value) == "decimal_type"

    with pytest.raises(ValidationError) as sigla:
        CadastroDeLugar(**_base(sigla_do_pais="FRA"))
    assert _tipo(sigla.value) == "string_too_long"

    with pytest.raises(ValidationError) as faltou:
        CadastroDeLugar.model_validate({"id_google": "google-paris"})
    assert {item["loc"] for item in faltou.value.errors()} == {
        ("nome_do_lugar",),
        ("tipo_busca",),
    }

    with pytest.raises(ValidationError) as protegido:
        CadastroDeLugar.model_validate(
            _base(id=str(_LUGAR), data_consulta="2026-11-03T19:00:00Z")
        )
    assert {item["loc"] for item in protegido.value.errors()} == {
        ("id",),
        ("data_consulta",),
    }


def test_atualizacao_separa_omitido_de_nulo_e_exige_o_par():
    vazio = AtualizacaoDeLugar()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("latitude") is False
    assert vazio.foi_informado("longitude") is False
    assert vazio.id_google is None
    assert vazio.tipo_busca is None

    apaga = AtualizacaoDeLugar.model_validate(
        {"cidade": "  ", "sigla_do_pais": None, "latitude": None, "longitude": None}
    )
    assert apaga.campos_informados() == {
        "cidade": None,
        "sigla_do_pais": None,
        "latitude": None,
        "longitude": None,
    }
    assert apaga.foi_informado("id_google") is False

    with pytest.raises(ValidationError) as uma:
        AtualizacaoDeLugar.model_validate({"latitude": "48.856613"})
    assert _tipo(uma.value) == "value_error"

    with pytest.raises(ValidationError) as tipo:
        AtualizacaoDeLugar.model_validate({"tipo_busca": None})
    assert _tipo(tipo.value) == "literal_error"

    with pytest.raises(ValidationError) as nome:
        AtualizacaoDeLugar.model_validate({"nome_do_lugar": None})
    assert _tipo(nome.value) == "string_type"

    with pytest.raises(ValidationError) as extra:
        AtualizacaoDeLugar.model_validate({"data_consulta": "2026-11-03T19:00:00Z"})
    assert _tipo(extra.value) == "extra_forbidden"


def test_saida_serializa_codigo_externo_e_coordenadas():
    assert set(LugarSaida.model_fields) == {
        "id",
        "id_google",
        "nome_do_lugar",
        "endereco_completo",
        "cidade",
        "pais",
        "sigla_do_pais",
        "latitude",
        "longitude",
        "tipo_busca",
        "data_consulta",
    }

    saida = LugarSaida(
        id=_LUGAR,
        id_google="google-paris",
        nome_do_lugar="Paris",
        endereco_completo=None,
        cidade="Paris",
        pais="França",
        sigla_do_pais="FR",
        latitude=Decimal("48.856613"),
        longitude=Decimal("2.352222"),
        tipo_busca="busca_de_texto_no_google",
        data_consulta=_INSTANTE,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "endereco_completo": None,
        "cidade": "Paris",
        "pais": "França",
        "sigla_do_pais": "FR",
        "latitude": "48.856613",
        "longitude": "2.352222",
        "tipo_busca": "busca_de_texto_no_google",
        "data_consulta": "2026-11-03T19:00:00Z",
    }

    with pytest.raises(ValidationError) as aninhado:
        LugarSaida.model_validate({**saida.para_json(), "destinos": [], "paradas": []})
    assert _tipo(aninhado.value) == "extra_forbidden"
