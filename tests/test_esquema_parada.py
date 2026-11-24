import uuid
from datetime import time, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida

_PARADA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_DIA = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_LUGAR = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def _base(**alteracoes: object) -> dict[str, object]:
    dados: dict[str, object] = {
        "ordem_no_dia": 1,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
    }
    dados.update(alteracoes)
    return dados


def test_cadastro_aceita_parada_com_lugar_e_sem_lugar():
    sem_lugar = CadastroDeParada(**_base(comentario="  fila curta  "))
    assert sem_lugar.ordem_no_dia == 1
    assert sem_lugar.horario_visita == "ainda_nao_verificado"
    assert sem_lugar.id_lugar is None
    assert sem_lugar.hora_de_inicio is None
    assert sem_lugar.hora_de_fim is None
    assert sem_lugar.comentario == "fila curta"
    assert "id_do_dia" not in CadastroDeParada.model_fields

    com_lugar = CadastroDeParada.model_validate(
        _base(
            id_lugar=str(_LUGAR),
            hora_de_inicio="18:00:00",
            hora_de_fim="09:00:00",
            horario_visita="  fora_do_horario  ",
            comentario="   ",
        )
    )
    assert com_lugar.id_lugar == _LUGAR
    assert com_lugar.hora_de_inicio == time(18, 0)
    assert com_lugar.hora_de_fim == time(9, 0)
    assert com_lugar.horario_visita == "fora_do_horario"
    assert com_lugar.comentario is None

    texto = "a" * 200
    assert CadastroDeParada(**_base(nome_da_parada=texto)).nome_da_parada == texto
    for codigo in ("horario_desconhecido", "dentro_do_horario"):
        assert CadastroDeParada(**_base(horario_visita=codigo)).horario_visita == codigo


def test_rejeita_codigo_limites_e_identificadores_protegidos():
    with pytest.raises(ValidationError) as ordem:
        CadastroDeParada(**_base(ordem_no_dia=0))
    assert _tipo(ordem.value) == "greater_than"

    with pytest.raises(ValidationError) as nome:
        CadastroDeParada(**_base(nome_da_parada="   "))
    assert _tipo(nome.value) == "string_too_short"

    with pytest.raises(ValidationError) as visita:
        CadastroDeParada(**_base(horario_visita="aberto"))
    assert _tipo(visita.value) == "literal_error"

    with pytest.raises(ValidationError) as lugar:
        CadastroDeParada.model_validate(_base(id_lugar="nao-e-uuid"))
    assert _tipo(lugar.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as fuso:
        CadastroDeParada(**_base(hora_de_inicio=time(9, 30, tzinfo=timezone.utc)))
    assert _tipo(fuso.value) == "timezone_naive"

    with pytest.raises(ValidationError) as faltou:
        CadastroDeParada.model_validate({"ordem_no_dia": 1, "nome_da_parada": "Museu"})
    assert {item["loc"] for item in faltou.value.errors()} == {("cidade",), ("pais",)}

    with pytest.raises(ValidationError) as protegido:
        CadastroDeParada.model_validate(
            _base(id=str(_PARADA), id_do_dia=str(_DIA))
        )
    assert {item["type"] for item in protegido.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in protegido.value.errors()} == {("id",), ("id_do_dia",)}


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeParada()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("horario_visita") is False
    assert vazio.foi_informado("id_lugar") is False
    assert vazio.horario_visita is None
    assert vazio.id_lugar is None

    apaga = AtualizacaoDeParada.model_validate(
        {"id_lugar": None, "hora_de_inicio": None, "comentario": "  "}
    )
    assert apaga.campos_informados() == {
        "id_lugar": None,
        "hora_de_inicio": None,
        "comentario": None,
    }
    assert apaga.foi_informado("nome_da_parada") is False

    with pytest.raises(ValidationError) as visita:
        AtualizacaoDeParada.model_validate({"horario_visita": None})
    assert _tipo(visita.value) == "literal_error"

    with pytest.raises(ValidationError) as ordem:
        AtualizacaoDeParada.model_validate({"ordem_no_dia": None})
    assert _tipo(ordem.value) == "int_type"

    with pytest.raises(ValidationError) as cidade:
        AtualizacaoDeParada.model_validate({"cidade": None})
    assert _tipo(cidade.value) == "string_type"

    with pytest.raises(ValidationError) as dia:
        AtualizacaoDeParada.model_validate({"id_do_dia": str(_DIA)})
    assert _tipo(dia.value) == "extra_forbidden"


def test_saida_serializa_dia_lugar_e_horarios():
    assert set(ParadaSaida.model_fields) == {
        "id",
        "id_do_dia",
        "ordem_no_dia",
        "id_lugar",
        "nome_da_parada",
        "cidade",
        "pais",
        "hora_de_inicio",
        "hora_de_fim",
        "horario_visita",
        "comentario",
        "tipo_da_parada",
        "atividade_principal",
        "descricao",
        "destaques",
        "dicas",
        "origem_da_hospedagem",
    }

    saida = ParadaSaida(
        id=_PARADA,
        id_do_dia=_DIA,
        ordem_no_dia=1,
        id_lugar=_LUGAR,
        nome_da_parada="Museu",
        cidade="Paris",
        pais="França",
        hora_de_inicio=time(9, 30),
        hora_de_fim=None,
        horario_visita="dentro_do_horario",
        comentario=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_do_dia": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "ordem_no_dia": 1,
        "id_lugar": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
        "hora_de_inicio": "09:30:00",
        "hora_de_fim": None,
        "horario_visita": "dentro_do_horario",
        "comentario": None,
        # Tarefa 9: campos novos, nulos na parada anterior à migration.
        "tipo_da_parada": None,
        "atividade_principal": None,
        "descricao": None,
        "destaques": None,
        "dicas": None,
        "origem_da_hospedagem": None,
    }

    with pytest.raises(ValidationError) as aninhado:
        ParadaSaida.model_validate({**saida.para_json(), "lugar": {}, "dia": {}})
    assert _tipo(aninhado.value) == "extra_forbidden"
