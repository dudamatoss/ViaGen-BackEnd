import pytest
from pydantic import ValidationError

from app.configuracao import Configuracao


def _dados(**alteracoes):
    base = {
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "",
    }
    base.update(alteracoes)
    return base


def test_configuracao_valida_nao_mostra_a_senha():
    configuracao = Configuracao(_env_file=None, **_dados(viagen_banco_senha="segredo-de-teste"))

    assert configuracao.viagen_banco_nome == "viagen"
    assert configuracao.viagen_banco_senha == "segredo-de-teste"
    assert "segredo-de-teste" not in repr(configuracao)


def test_textos_em_branco_sao_recusados():
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_banco_host="  "))


@pytest.mark.parametrize("porta", [0, 65536])
def test_porta_fora_do_intervalo_e_recusada(porta):
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_banco_porta=porta))


def test_variavel_de_ambiente_preenche_a_configuracao(monkeypatch):
    monkeypatch.setenv("VIAGEN_BANCO_HOST", "banco.exemplo")
    monkeypatch.setenv("VIAGEN_BANCO_PORTA", "5433")
    monkeypatch.setenv("VIAGEN_BANCO_NOME", "viagen")
    monkeypatch.setenv("VIAGEN_BANCO_USUARIO", "usuario_de_teste")
    monkeypatch.delenv("VIAGEN_BANCO_SENHA", raising=False)

    configuracao = Configuracao(_env_file=None)

    assert configuracao.viagen_banco_host == "banco.exemplo"
    assert configuracao.viagen_banco_porta == 5433
    assert configuracao.viagen_banco_senha == ""


def test_segredo_jwt_ausente_so_passa_no_local():
    local = Configuracao(_env_file=None, **_dados())

    assert local.viagen_jwt_segredo == ""
    assert local.viagen_jwt_algoritmo == "HS256"
    assert local.viagen_jwt_minutos == 30
    with pytest.raises(ValidationError) as producao:
        Configuracao(_env_file=None, **_dados(viagen_ambiente="producao"))

    assert "segredo jwt ausente ou curto" in str(producao.value)


def test_segredo_jwt_curto_ou_algoritmo_estranho_sao_recusados():
    with pytest.raises(ValidationError) as curto:
        Configuracao(_env_file=None, **_dados(viagen_jwt_segredo="segredo-curto"))
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_jwt_algoritmo="none"))
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_jwt_minutos=0))

    assert "segredo-curto" not in str(curto.value)


def test_openai_ausente_nao_impede_a_subida_nem_fora_do_local():
    producao = Configuracao(
        _env_file=None,
        **_dados(viagen_ambiente="producao", viagen_jwt_segredo="b" * 32),
    )

    assert producao.openai_api_key == ""
    assert producao.openai_model == ""
    assert producao.openai_timeout == 30.0
    assert "b" * 32 not in repr(producao)


def test_variaveis_da_openai_preenchem_a_configuracao(monkeypatch):
    monkeypatch.setenv("VIAGEN_BANCO_HOST", "localhost")
    monkeypatch.setenv("VIAGEN_BANCO_PORTA", "5432")
    monkeypatch.setenv("VIAGEN_BANCO_NOME", "viagen")
    monkeypatch.setenv("VIAGEN_BANCO_USUARIO", "usuario_de_teste")
    monkeypatch.setenv("OPENAI_API_KEY", " chave-de-teste ")
    monkeypatch.setenv("OPENAI_MODEL", " modelo-de-teste ")
    monkeypatch.setenv("OPENAI_TIMEOUT", "12.5")

    configuracao = Configuracao(_env_file=None)

    assert configuracao.openai_api_key == "chave-de-teste"
    assert configuracao.openai_model == "modelo-de-teste"
    assert configuracao.openai_timeout == 12.5
    assert "chave-de-teste" not in repr(configuracao)


@pytest.mark.parametrize("prazo", [0, 600.1])
def test_prazo_da_openai_fora_do_intervalo_e_recusado(prazo):
    with pytest.raises(ValidationError) as erro:
        Configuracao(_env_file=None, **_dados(openai_timeout=prazo, openai_api_key="chave-de-teste"))

    assert "chave-de-teste" not in str(erro.value)


def test_repr_omite_o_segredo_jwt():
    configuracao = Configuracao(
        _env_file=None,
        **_dados(viagen_jwt_segredo="a" * 32),
    )

    assert "a" * 32 not in repr(configuracao)
