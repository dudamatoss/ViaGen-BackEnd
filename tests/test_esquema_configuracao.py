import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.configuracao import (
    AtualizacaoDeConfiguracao,
    CadastroDeConfiguracao,
    ConfiguracaoSaida,
)

_USUARIO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_papeis_e_campos():
    assert issubclass(CadastroDeConfiguracao, EsquemaCadastro)
    assert issubclass(AtualizacaoDeConfiguracao, EsquemaAtualizacao)
    assert issubclass(ConfiguracaoSaida, EsquemaSaida)
    assert set(CadastroDeConfiguracao.model_fields) == {"idioma", "aparencia_da_tela", "tamanho_da_fonte"}
    assert "id_do_usuario" not in CadastroDeConfiguracao.model_fields
    assert "id_do_usuario" not in AtualizacaoDeConfiguracao.model_fields
    assert set(ConfiguracaoSaida.model_fields) == {
        "id_do_usuario",
        "idioma",
        "aparencia_da_tela",
        "data_atualizacao",
        "tamanho_da_fonte",
    }


def test_cadastro_usa_o_padrao_e_grava_o_codigo():
    padrao = CadastroDeConfiguracao()
    assert padrao.idioma == "pt-BR"
    assert padrao.aparencia_da_tela == "sistema"
    assert "idioma" not in padrao.model_fields_set

    pedido = CadastroDeConfiguracao.model_validate(
        {"idioma": "  pt-BR  ", "aparencia_da_tela": "  Claro  "}
    )
    assert pedido.idioma == "pt-BR"
    assert pedido.aparencia_da_tela == "claro"

    assert CadastroDeConfiguracao(aparencia_da_tela="Escuro").aparencia_da_tela == "escuro"
    assert CadastroDeConfiguracao(aparencia_da_tela="Sistema").aparencia_da_tela == "sistema"
    assert CadastroDeConfiguracao(aparencia_da_tela="escuro").aparencia_da_tela == "escuro"


def test_rejeita_idioma_aparencia_e_a_conta_no_cadastro():
    with pytest.raises(ValidationError) as idioma:
        CadastroDeConfiguracao(idioma="en")
    assert _tipo(idioma.value) == "literal_error"

    with pytest.raises(ValidationError) as minusculo:
        CadastroDeConfiguracao(idioma="pt-br")
    assert _tipo(minusculo.value) == "literal_error"

    with pytest.raises(ValidationError) as aparencia:
        CadastroDeConfiguracao(aparencia_da_tela="CLARO")
    assert _tipo(aparencia.value) == "literal_error"

    with pytest.raises(ValidationError) as nulo:
        CadastroDeConfiguracao.model_validate({"idioma": None})
    assert _tipo(nulo.value) == "literal_error"

    with pytest.raises(ValidationError) as conta:
        CadastroDeConfiguracao.model_validate(
            {
                "id_do_usuario": str(_USUARIO),
                "data_atualizacao": "2026-11-03T19:00:00Z",
                "tema": "claro",
            }
        )
    assert _tipo(conta.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_grava_o_codigo():
    vazio = AtualizacaoDeConfiguracao()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("idioma") is False
    assert vazio.aparencia_da_tela is None

    so_aparencia = AtualizacaoDeConfiguracao.model_validate({"aparencia_da_tela": " Escuro "})
    assert so_aparencia.campos_informados() == {"aparencia_da_tela": "escuro"}
    assert so_aparencia.foi_informado("idioma") is False

    with pytest.raises(ValidationError) as nulo:
        AtualizacaoDeConfiguracao.model_validate({"idioma": None})
    assert _tipo(nulo.value) == "literal_error"

    with pytest.raises(ValidationError) as aparencia:
        AtualizacaoDeConfiguracao(aparencia_da_tela="automatico")
    assert _tipo(aparencia.value) == "literal_error"

    with pytest.raises(ValidationError) as conta:
        AtualizacaoDeConfiguracao.model_validate(
            {"idioma": "pt-BR", "id_do_usuario": str(_USUARIO)}
        )
    assert _tipo(conta.value) == "extra_forbidden"


def test_saida_serializa_o_codigo_e_a_conta():
    saida = ConfiguracaoSaida(
        id_do_usuario=_USUARIO,
        idioma="pt-BR",
        aparencia_da_tela="claro",
        tamanho_da_fonte="grande",
        data_atualizacao=_INSTANTE,
    )
    assert saida.para_json() == {
        "id_do_usuario": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "idioma": "pt-BR",
        "aparencia_da_tela": "claro",
        "tamanho_da_fonte": "grande",
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }
    assert saida.aparencia_da_tela == "claro"

    with pytest.raises(ValidationError) as ingenuo:
        ConfiguracaoSaida(
            id_do_usuario=_USUARIO,
            idioma="pt-BR",
            aparencia_da_tela="sistema",
            tamanho_da_fonte="padrao",
            data_atualizacao=datetime(2026, 11, 3, 19, 0),
        )
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as aninhada:
        ConfiguracaoSaida.model_validate({**saida.para_json(), "usuario": {}})
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco_nem_o_ambiente():
    texto = Path("app/esquemas/configuracao.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
    assert "from app.configuracao" not in texto
    assert "import app.configuracao" not in texto


def test_tamanho_da_fonte_padrao_codigos_e_recusas():
    assert CadastroDeConfiguracao().tamanho_da_fonte == "padrao"
    for codigo in ("pequeno", "padrao", "grande", "muito_grande"):
        assert CadastroDeConfiguracao(tamanho_da_fonte=codigo).tamanho_da_fonte == codigo
    assert CadastroDeConfiguracao(tamanho_da_fonte="  grande ").tamanho_da_fonte == "grande"
    for invalido in ("enorme", "Grande", "", None, 3):
        with pytest.raises(ValidationError):
            CadastroDeConfiguracao(tamanho_da_fonte=invalido)
        with pytest.raises(ValidationError):
            AtualizacaoDeConfiguracao(tamanho_da_fonte=invalido)


def test_atualizacao_sem_tamanho_da_fonte_o_deixa_ausente():
    vazio = AtualizacaoDeConfiguracao.model_validate({"idioma": "pt-BR", "aparencia_da_tela": "claro"})
    assert vazio.tamanho_da_fonte is None
    assert not vazio.foi_informado("tamanho_da_fonte")
    com = AtualizacaoDeConfiguracao.model_validate({"tamanho_da_fonte": "muito_grande"})
    assert com.foi_informado("tamanho_da_fonte")
    assert com.campos_informados() == {"tamanho_da_fonte": "muito_grande"}
