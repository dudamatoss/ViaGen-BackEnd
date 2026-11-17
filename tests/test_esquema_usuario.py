import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.esquemas.usuario import (
    AcessoSaida,
    AtualizacaoDeUsuario,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioSaida,
)

_ID = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _cadastro(**alteracoes: object) -> dict[str, object]:
    dados: dict[str, object] = {
        "nome_completo": "Pessoa de exemplo",
        "email": "pessoa@exemplo.com",
        "senha": "uma-frase-de-exemplo",
        "data_aceite_termos": "2026-11-03T19:00:00Z",
    }
    dados.update(alteracoes)
    return dados


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_dados_validos_e_opcionais():
    pedido = CadastroDeUsuario.model_validate(
        {
            **_cadastro(),
            "nome_completo": "  Pessoa de exemplo  ",
            "email": "  Pessoa@Exemplo.com  ",
            "telefone": " 11900000000 ",
            "pais_onde_mora": "",
            "caminho_da_foto": "   ",
        }
    )

    assert pedido.nome_completo == "Pessoa de exemplo"
    assert pedido.email == "Pessoa@Exemplo.com"
    assert pedido.senha == "uma-frase-de-exemplo"
    assert pedido.telefone == "11900000000"
    assert pedido.pais_onde_mora is None
    assert pedido.caminho_da_foto is None
    assert pedido.data_aceite_termos == _INSTANTE

    minimo = CadastroDeUsuario.model_validate(_cadastro())
    assert minimo.telefone is None
    assert minimo.pais_onde_mora is None
    assert minimo.caminho_da_foto is None


def test_cadastro_exige_os_campos_obrigatorios():
    for campo in ("nome_completo", "email", "senha"):
        dados = _cadastro()
        dados.pop(campo)
        with pytest.raises(ValidationError) as erro:
            CadastroDeUsuario.model_validate(dados)
        assert _tipo(erro.value) == "missing"
        assert erro.value.errors()[0]["loc"] == (campo,)

    # B1: o aceite vem de `aceitou_termos` ou de `data_aceite_termos` (campo antigo); sem os dois, recusa
    dados = _cadastro()
    dados.pop("data_aceite_termos")
    with pytest.raises(ValidationError):
        CadastroDeUsuario.model_validate(dados)


def test_rejeita_email_em_formato_invalido_sem_repetir_o_valor():
    endereco = "pessoa-sem-arroba"
    with pytest.raises(ValidationError) as erro:
        CadastroDeUsuario.model_validate(_cadastro(email=endereco))

    assert _tipo(erro.value) == "value_error"
    assert endereco not in erro.value.errors()[0]["msg"]

    with pytest.raises(ValidationError):
        AtualizacaoDeUsuario.model_validate({"email": "pessoa@exemplo"})


def test_nome_vazio_fica_abaixo_do_minimo_e_tem_teto_de_120():
    with pytest.raises(ValidationError) as erro:
        CadastroDeUsuario.model_validate(_cadastro(nome_completo="   "))
    assert _tipo(erro.value) == "string_too_short"

    with pytest.raises(ValidationError) as senha:
        CadastroDeUsuario.model_validate(_cadastro(senha="  "))
    assert _tipo(senha.value) == "string_too_short"
    with pytest.raises(ValidationError) as curta:
        CadastroDeUsuario.model_validate(_cadastro(senha="1234567"))
    assert _tipo(curta.value) == "string_too_short"

    nome_longo = "a" * 120
    pedido = CadastroDeUsuario.model_validate(_cadastro(nome_completo=nome_longo))
    assert pedido.nome_completo == nome_longo


def test_atualizacao_separa_omitido_de_nulo_e_recusa_nulo_em_coluna_obrigatoria():
    vazio = AtualizacaoDeUsuario()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("nome_completo") is False
    assert vazio.foi_informado("telefone") is False

    apaga_telefone = AtualizacaoDeUsuario.model_validate(
        {"telefone": None, "pais_onde_mora": "", "caminho_da_foto": "  "}
    )
    assert apaga_telefone.campos_informados() == {
        "telefone": None,
        "pais_onde_mora": None,
        "caminho_da_foto": None,
    }
    assert apaga_telefone.foi_informado("nome_completo") is False
    assert apaga_telefone.foi_informado("email") is False

    troca_nome = AtualizacaoDeUsuario.model_validate(
        {"nome_completo": "  Pessoa atualizada  ", "email": "outra@exemplo.com"}
    )
    assert troca_nome.campos_informados() == {
        "nome_completo": "Pessoa atualizada",
        "email": "outra@exemplo.com",
    }

    with pytest.raises(ValidationError) as nome_nulo:
        AtualizacaoDeUsuario.model_validate({"nome_completo": None})
    assert _tipo(nome_nulo.value) == "string_type"

    with pytest.raises(ValidationError) as email_nulo:
        AtualizacaoDeUsuario.model_validate({"email": None})
    assert _tipo(email_nulo.value) == "string_type"


def test_rejeita_campos_protegidos_e_extras():
    with pytest.raises(ValidationError) as cadastro:
        CadastroDeUsuario.model_validate(
            {
                **_cadastro(),
                "id": str(_ID),
                "senha_protegida": "scrypt$sal$derivado",
                "data_criacao": "2026-11-03T19:00:00Z",
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert {erro["type"] for erro in cadastro.value.errors()} == {"extra_forbidden"}
    assert {erro["loc"] for erro in cadastro.value.errors()} == {
        ("id",),
        ("senha_protegida",),
        ("data_criacao",),
        ("data_atualizacao",),
    }

    with pytest.raises(ValidationError) as atualizacao:
        AtualizacaoDeUsuario.model_validate(
            {
                "nome_completo": "Pessoa de exemplo",
                "id": str(_ID),
                "senha": "outra-frase",
                "senha_protegida": "scrypt$sal$derivado",
                "data_aceite_termos": "2026-11-03T19:00:00Z",
                "data_criacao": "2026-11-03T19:00:00Z",
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert {erro["type"] for erro in atualizacao.value.errors()} == {"extra_forbidden"}


def test_saida_serializa_os_instantes_e_omite_senha_e_hash():
    assert "senha" not in UsuarioSaida.model_fields
    assert "senha_protegida" not in UsuarioSaida.model_fields

    saida = UsuarioSaida(
        id=_ID,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone=None,
        pais_onde_mora="Brasil",
        caminho_da_foto=None,
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )
    corpo = saida.para_json()

    assert corpo == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "nome_completo": "Pessoa de exemplo",
        "email": "pessoa@exemplo.com",
        "telefone": None,
        "pais_onde_mora": "Brasil",
        "caminho_da_foto": None,
        "data_aceite_termos": "2026-11-03T19:00:00Z",
        "versao_dos_termos": "legado",
        "data_criacao": "2026-11-03T19:00:00Z",
        "data_atualizacao": "2026-11-03T19:00:00Z",
    }
    assert "senha" not in corpo
    assert "versao_do_token" not in corpo  # interno
    assert "senha_protegida" not in corpo
    assert "uma-frase-de-exemplo" not in str(corpo)
    assert "scrypt" not in str(corpo)

    with pytest.raises(ValidationError) as extra:
        UsuarioSaida.model_validate({**corpo, "senha": "uma-frase-de-exemplo"})
    assert _tipo(extra.value) == "extra_forbidden"


def test_credenciais_aceitam_email_e_senha_e_recusam_o_resto():
    pedido = CredenciaisDeAcesso.model_validate(
        {
            "email": "  Pessoa@Exemplo.com  ",
            "senha": "  uma-frase-de-exemplo  ",
        }
    )

    assert pedido.email == "Pessoa@Exemplo.com"
    assert pedido.senha == "uma-frase-de-exemplo"

    with pytest.raises(ValidationError) as curta:
        CredenciaisDeAcesso.model_validate(
            {"email": "pessoa@exemplo.com", "senha": "1234567"}
        )
    assert _tipo(curta.value) == "string_too_short"
    assert "1234567" not in curta.value.errors()[0]["msg"]

    endereco = "pessoa-sem-arroba"
    with pytest.raises(ValidationError) as email:
        CredenciaisDeAcesso.model_validate(
            {"email": endereco, "senha": "uma-frase-de-exemplo"}
        )
    assert _tipo(email.value) == "value_error"
    assert endereco not in email.value.errors()[0]["msg"]

    with pytest.raises(ValidationError) as extra:
        CredenciaisDeAcesso.model_validate(
            {
                "email": "pessoa@exemplo.com",
                "senha": "uma-frase-de-exemplo",
                "senha_protegida": "scrypt$sal$derivado",
            }
        )
    assert _tipo(extra.value) == "extra_forbidden"


def test_acesso_devolve_o_token_e_omite_senha_e_hash():
    assert "senha" not in AcessoSaida.model_fields
    assert "senha_protegida" not in AcessoSaida.model_fields

    usuario = UsuarioSaida(
        id=_ID,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone=None,
        pais_onde_mora="Brasil",
        caminho_da_foto=None,
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )
    acesso = AcessoSaida(
        token_de_acesso="token-de-teste",
        expira_em=1800,
        usuario=usuario,
    )
    corpo = acesso.para_json()

    assert acesso.tipo_do_token == "Bearer"
    assert corpo["token_de_acesso"] == "token-de-teste"
    assert corpo["tipo_do_token"] == "Bearer"
    assert corpo["expira_em"] == 1800
    assert corpo["usuario"]["id"] == "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"
    assert "senha" not in corpo
    assert "senha_protegida" not in corpo
    assert "senha" not in corpo["usuario"]
    assert "senha_protegida" not in corpo["usuario"]

    with pytest.raises(ValidationError) as extra:
        AcessoSaida.model_validate({**corpo, "senha": "uma-frase-de-exemplo"})
    assert _tipo(extra.value) == "extra_forbidden"

    with pytest.raises(ValidationError) as prazo:
        AcessoSaida.model_validate({**corpo, "expira_em": 0})
    assert _tipo(prazo.value) == "greater_than"


def test_instante_sem_fuso_e_rejeitado():
    with pytest.raises(ValidationError) as erro:
        CadastroDeUsuario.model_validate(
            _cadastro(data_aceite_termos="2026-11-03T19:00:00")
        )
    assert _tipo(erro.value) == "timezone_aware"
