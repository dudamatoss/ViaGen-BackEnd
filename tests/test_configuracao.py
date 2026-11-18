import pytest
from pydantic import ValidationError

from app.configuracao import Configuracao, janela_de_geracao_em_curso, prazo_da_geracao


def _dados(**alteracoes):
    base = {
        "viagen_ambiente": "local",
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
    monkeypatch.setenv("VIAGEN_AMBIENTE", "local")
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
    monkeypatch.setenv("VIAGEN_AMBIENTE", "local")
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


def test_geracao_de_roteiro_nao_herda_o_prazo_curto_das_outras_chamadas():
    curto = Configuracao(_env_file=None, **_dados(openai_timeout=30))
    longo = Configuracao(_env_file=None, **_dados(openai_timeout=240))
    teto = Configuracao(_env_file=None, **_dados(openai_timeout=600))

    assert prazo_da_geracao(curto) == 180.0
    assert prazo_da_geracao(longo) == 240.0
    assert prazo_da_geracao(teto) == 600.0


def test_janela_de_geracao_em_curso_cobre_openai_mais_associacao_e_gravacao():
    curto = Configuracao(_env_file=None, **_dados(openai_timeout=30))
    teto = Configuracao(_env_file=None, **_dados(openai_timeout=600))

    assert janela_de_geracao_em_curso(curto) == 480.0
    assert janela_de_geracao_em_curso(teto) == 900.0
    assert janela_de_geracao_em_curso(curto) > prazo_da_geracao(curto) + 240.0


def test_mapas_ausentes_nao_impedem_a_subida(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_MAPS_TIMEOUT", raising=False)

    configuracao = Configuracao(_env_file=None, **_dados())

    assert configuracao.google_maps_api_key == ""
    assert configuracao.google_maps_timeout == 10.0


def test_variaveis_dos_mapas_preenchem_a_configuracao(monkeypatch):
    monkeypatch.setenv("VIAGEN_AMBIENTE", "local")
    monkeypatch.setenv("VIAGEN_BANCO_HOST", "localhost")
    monkeypatch.setenv("VIAGEN_BANCO_PORTA", "5432")
    monkeypatch.setenv("VIAGEN_BANCO_NOME", "viagen")
    monkeypatch.setenv("VIAGEN_BANCO_USUARIO", "usuario_de_teste")
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", " cole-aqui-a-chave-privada ")
    monkeypatch.setenv("GOOGLE_MAPS_TIMEOUT", "12")

    configuracao = Configuracao(_env_file=None)

    assert configuracao.google_maps_api_key == "cole-aqui-a-chave-privada"
    assert configuracao.google_maps_timeout == 12.0
    assert "cole-aqui-a-chave-privada" not in repr(configuracao)


@pytest.mark.parametrize("prazo", [0, 60.1])
def test_prazo_dos_mapas_fora_do_intervalo_e_recusado(prazo):
    with pytest.raises(ValidationError) as erro:
        Configuracao(
            _env_file=None,
            **_dados(google_maps_timeout=prazo, google_maps_api_key="cole-aqui-a-chave-privada"),
        )

    assert "cole-aqui-a-chave-privada" not in str(erro.value)


def test_origens_cors_separam_e_recusam_curinga():
    configuracao = Configuracao(
        _env_file=None,
        **_dados(viagen_cors_origens=" http://localhost:3000/, http://localhost:3000 "),
    )

    assert configuracao.viagen_cors_origens == ["http://localhost:3000"]
    assert Configuracao(_env_file=None, **_dados()).viagen_cors_origens == []
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_cors_origens="*"))
    with pytest.raises(ValidationError):
        Configuracao(_env_file=None, **_dados(viagen_cors_origens="http://localhost:3000/api"))


def test_repr_omite_o_segredo_jwt():
    configuracao = Configuracao(
        _env_file=None,
        **_dados(viagen_jwt_segredo="a" * 32),
    )

    assert "a" * 32 not in repr(configuracao)


def test_ambiente_sem_variavel_nao_e_local_e_exige_segredo(monkeypatch):
    monkeypatch.delenv("VIAGEN_AMBIENTE", raising=False)
    dados = _dados()
    del dados["viagen_ambiente"]

    with pytest.raises(ValidationError) as erro:
        Configuracao(_env_file=None, **dados)

    assert "segredo jwt ausente ou curto" in str(erro.value)
    segredo = "s" * 32
    assert Configuracao(_env_file=None, viagen_jwt_segredo=segredo, **dados).viagen_ambiente == "producao"
