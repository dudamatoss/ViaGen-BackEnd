import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.notificacao import (
    AtualizacaoDeNotificacao,
    CadastroDeNotificacao,
    NotificacaoSaida,
)

_USUARIO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_papeis_e_campos():
    assert issubclass(CadastroDeNotificacao, EsquemaCadastro)
    assert issubclass(AtualizacaoDeNotificacao, EsquemaAtualizacao)
    assert issubclass(NotificacaoSaida, EsquemaSaida)
    assert set(CadastroDeNotificacao.model_fields) == {
        "avisa_roteiro",
        "avisa_viagem",
        "avisa_novidades",
    }
    assert "id_do_usuario" not in CadastroDeNotificacao.model_fields
    assert "id_do_usuario" not in AtualizacaoDeNotificacao.model_fields
    assert set(NotificacaoSaida.model_fields) == {
        "id_do_usuario",
        "avisa_roteiro",
        "avisa_viagem",
        "avisa_novidades",
        "data_atualizacao",
    }


def test_cadastro_usa_o_padrao_da_coluna():
    padrao = CadastroDeNotificacao()
    assert padrao.avisa_roteiro is True
    assert padrao.avisa_viagem is True
    assert padrao.avisa_novidades is False
    assert "avisa_novidades" not in padrao.model_fields_set

    pedido = CadastroDeNotificacao(avisa_roteiro=False, avisa_novidades=True)
    assert pedido.avisa_roteiro is False
    assert pedido.avisa_viagem is True
    assert pedido.avisa_novidades is True


def test_rejeita_tipo_coagido_e_campo_inventado():
    with pytest.raises(ValidationError) as texto:
        CadastroDeNotificacao.model_validate({"avisa_roteiro": "true"})
    assert _tipo(texto.value) == "bool_type"

    with pytest.raises(ValidationError) as numero:
        CadastroDeNotificacao.model_validate({"avisa_viagem": 1})
    assert _tipo(numero.value) == "bool_type"

    with pytest.raises(ValidationError) as nulo:
        CadastroDeNotificacao.model_validate({"avisa_novidades": None})
    assert _tipo(nulo.value) == "bool_type"

    with pytest.raises(ValidationError) as conta:
        CadastroDeNotificacao.model_validate(
            {
                "id_do_usuario": str(_USUARIO),
                "lida": True,
                "tipo": "push",
                "prioridade": "alta",
                "titulo": "Roteiro pronto",
            }
        )
    assert _tipo(conta.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_recusa_a_conta():
    vazio = AtualizacaoDeNotificacao()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("avisa_roteiro") is False
    assert vazio.avisa_novidades is None

    parcial = AtualizacaoDeNotificacao(avisa_roteiro=True, avisa_viagem=False)
    assert parcial.campos_informados() == {"avisa_roteiro": True, "avisa_viagem": False}
    assert parcial.foi_informado("avisa_novidades") is False

    with pytest.raises(ValidationError) as nulo:
        AtualizacaoDeNotificacao.model_validate({"avisa_roteiro": None})
    assert _tipo(nulo.value) == "bool_type"

    with pytest.raises(ValidationError) as texto:
        AtualizacaoDeNotificacao.model_validate({"avisa_novidades": "false"})
    assert _tipo(texto.value) == "bool_type"

    with pytest.raises(ValidationError) as conta:
        AtualizacaoDeNotificacao.model_validate(
            {
                "avisa_viagem": False,
                "id_do_usuario": str(_USUARIO),
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert _tipo(conta.value) == "extra_forbidden"


def test_saida_serializa_a_conta_e_os_interruptores():
    saida = NotificacaoSaida(
        id_do_usuario=_USUARIO,
        avisa_roteiro=True,
        avisa_viagem=False,
        avisa_novidades=False,
        data_atualizacao=_INSTANTE,
    )
    assert saida.para_json() == {
        "id_do_usuario": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "avisa_roteiro": True,
        "avisa_viagem": False,
        "avisa_novidades": False,
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }

    with pytest.raises(ValidationError) as ingenuo:
        NotificacaoSaida(
            id_do_usuario=_USUARIO,
            avisa_roteiro=True,
            avisa_viagem=True,
            avisa_novidades=False,
            data_atualizacao=datetime(2026, 11, 3, 19, 0),
        )
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as numero:
        NotificacaoSaida(
            id_do_usuario=_USUARIO,
            avisa_roteiro=1,
            avisa_viagem=False,
            avisa_novidades=False,
            data_atualizacao=_INSTANTE,
        )
    assert _tipo(numero.value) == "bool_type"

    with pytest.raises(ValidationError) as aninhada:
        NotificacaoSaida.model_validate({**saida.para_json(), "usuario": {}})
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco():
    texto = Path("app/esquemas/notificacao.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
