"""HTTP do login, com o serviço substituído. Não abre o banco."""

import logging
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_CREDENCIAIS_INVALIDAS,
    MENSAGEM_DADOS_INVALIDOS,
    MENSAGEM_DEPENDENCIA,
    MENSAGEM_ERRO_INTERNO,
    CredenciaisInvalidas,
)
from app.esquemas.usuario import AcessoSaida, CredenciaisDeAcesso, UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.conta import obter_servico_de_usuario
from app.servicos.usuario import UsuarioServico
from app.tokens import criar_token_de_acesso, ler_id_do_usuario

_IDENTIFICADOR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_SEGREDO = "d" * 32
_SENHA = "uma-frase-de-exemplo"


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo=_SEGREDO,
        viagen_jwt_minutos=30,
    )


def _pedido(**alteracoes: object) -> dict[str, object]:
    corpo: dict[str, object] = {
        "email": "pessoa@exemplo.com",
        "senha": _SENHA,
    }
    corpo.update(alteracoes)
    return corpo


def _usuario() -> UsuarioSaida:
    return UsuarioSaida(
        id=_IDENTIFICADOR,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone="11900000000",
        pais_onde_mora="Brasil",
        caminho_da_foto="fotos/perfil",
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _acesso(configuracao: Configuracao) -> AcessoSaida:
    return AcessoSaida(
        token_de_acesso=criar_token_de_acesso(_IDENTIFICADOR, configuracao),
        expira_em=configuracao.viagen_jwt_minutos * 60,
        usuario=_usuario(),
    )


def _cliente(
    servico: AsyncMock,
    monkeypatch,
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: servico
    return TestClient(aplicacao, raise_server_exceptions=raise_server_exceptions)


def _servico(resultado: AcessoSaida | None = None) -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)
    servico.autenticar.return_value = resultado
    return servico


def test_login_valido_devolve_o_token_e_a_conta_sem_senha(monkeypatch):
    configuracao = _configuracao()
    acesso = _acesso(configuracao)
    servico = _servico(acesso)

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/auth/login", json=_pedido())

    corpo = resposta.json()
    assert resposta.status_code == 200
    assert corpo == acesso.para_json()
    assert corpo["tipo_do_token"] == "Bearer"
    assert corpo["expira_em"] == 1800
    assert corpo["usuario"]["id"] == str(_IDENTIFICADOR)
    assert ler_id_do_usuario(corpo["token_de_acesso"], configuracao) == _IDENTIFICADOR
    assert "senha" not in corpo
    assert "senha_protegida" not in corpo
    assert "senha" not in corpo["usuario"]
    assert "senha_protegida" not in corpo["usuario"]
    assert _SENHA not in resposta.text
    assert _SEGREDO not in resposta.text
    argumento, recebida = servico.autenticar.await_args.args
    assert isinstance(argumento, CredenciaisDeAcesso)
    assert argumento.email == "pessoa@exemplo.com"
    assert argumento.senha == _SENHA
    assert isinstance(recebida, Configuracao)
    assert recebida.viagen_jwt_algoritmo == "HS256"
    assert recebida.viagen_jwt_minutos == 30
    servico.autenticar.assert_awaited_once()


def test_login_recusa_credenciais_com_a_mesma_mensagem_generica(monkeypatch, caplog):
    servico = _servico()
    servico.autenticar.side_effect = CredenciaisInvalidas("pessoa@exemplo.com")

    with _cliente(servico, monkeypatch) as cliente:
        with caplog.at_level(logging.DEBUG):
            senha = cliente.post("/auth/login", json=_pedido(senha="outra-frase-de-teste"))
            ausente = cliente.post(
                "/auth/login",
                json=_pedido(email="ausente@exemplo.com", senha="outra-frase-de-teste"),
            )

    esperado = {"codigo": "credenciais_invalidas", "mensagem": MENSAGEM_CREDENCIAIS_INVALIDAS}
    assert senha.status_code == 401
    assert ausente.status_code == 401
    assert senha.json() == ausente.json() == esperado
    assert "pessoa@exemplo.com" not in senha.text
    assert "ausente@exemplo.com" not in ausente.text
    assert "outra-frase-de-teste" not in senha.text
    assert "outra-frase-de-teste" not in ausente.text
    assert "campos" not in senha.json()
    assert "pessoa@exemplo.com" not in caplog.text
    assert "outra-frase-de-teste" not in caplog.text


def test_login_recusa_corpo_invalido_sem_chamar_o_servico(monkeypatch, caplog):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        with caplog.at_level(logging.DEBUG):
            sem_email = cliente.post("/auth/login", json={"senha": _SENHA})
            email = cliente.post("/auth/login", json=_pedido(email="sem-arroba"))
            senha = cliente.post("/auth/login", json=_pedido(senha="1234567"))
            extra = cliente.post(
                "/auth/login",
                json=_pedido(senha_protegida="scrypt$sal$derivado"),
            )

    assert sem_email.status_code == 422
    assert sem_email.json()["codigo"] == "dados_invalidos"
    assert sem_email.json()["mensagem"] == MENSAGEM_DADOS_INVALIDOS
    assert sem_email.json()["campos"] == [{"campo": "email", "mensagem": "campo obrigatório"}]
    assert email.status_code == 422
    assert email.json()["campos"] == [{"campo": "email", "mensagem": "valor inválido"}]
    assert "sem-arroba" not in email.text
    assert senha.status_code == 422
    assert senha.json()["campos"] == [{"campo": "senha", "mensagem": "tamanho inválido"}]
    assert "1234567" not in senha.text
    assert extra.status_code == 422
    assert extra.json()["campos"] == [{"campo": "senha_protegida", "mensagem": "campo não reconhecido"}]
    assert "scrypt" not in extra.text
    assert _SENHA not in caplog.text
    servico.autenticar.assert_not_called()


def test_falha_de_persistencia_no_login_nao_revela_sql_nem_senha(monkeypatch):
    servico = _servico()
    servico.autenticar.side_effect = OperationalError(
        "SELECT email, senha_protegida FROM usuarios",
        {"email": "pessoa@exemplo.com"},
        Exception("password=segredo-de-teste"),
    )

    with _cliente(servico, monkeypatch) as cliente:
        indisponivel = cliente.post("/auth/login", json=_pedido())

    servico.autenticar.side_effect = IntegrityError(
        "SELECT email FROM usuarios",
        {"email": "pessoa@exemplo.com"},
        Exception("duplicate key"),
    )
    with _cliente(servico, monkeypatch) as cliente:
        integridade = cliente.post("/auth/login", json=_pedido())

    assert indisponivel.status_code == 503
    assert indisponivel.json() == {
        "codigo": "dependencia_indisponivel",
        "mensagem": MENSAGEM_DEPENDENCIA,
    }
    assert integridade.status_code == 409
    assert integridade.json()["codigo"] == "conflito"
    assert "SELECT" not in indisponivel.text
    assert "SELECT" not in integridade.text
    assert "senha_protegida" not in indisponivel.text
    assert "password" not in indisponivel.text
    assert _SENHA not in indisponivel.text
    assert "pessoa@exemplo.com" not in indisponivel.text
    assert "duplicate key" not in integridade.text


def test_falha_inesperada_no_login_nao_revela_o_detalhe(monkeypatch):
    servico = _servico()
    servico.autenticar.side_effect = RuntimeError("senha_protegida=scrypt$sal")

    with _cliente(servico, monkeypatch, raise_server_exceptions=False) as cliente:
        resposta = cliente.post("/auth/login", json=_pedido())

    assert resposta.status_code == 500
    assert resposta.json() == {"codigo": "erro_interno", "mensagem": MENSAGEM_ERRO_INTERNO}
    assert "scrypt" not in resposta.text
    assert "senha_protegida" not in resposta.text
    assert _SENHA not in resposta.text


def test_openapi_do_login_publica_o_token_e_omite_a_senha(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    operacao = documento["paths"]["/auth/login"]["post"]
    assert set(documento["paths"]["/auth/login"]) == {"post"}
    assert operacao["tags"] == ["Conta"]
    assert operacao["summary"] == "Entrar na conta"
    assert "200" in operacao["responses"]
    assert "401" in operacao["responses"]
    assert "422" in operacao["responses"]
    esquemas = documento["components"]["schemas"]
    pedido = esquemas["CredenciaisDeAcesso"]["properties"]
    assert set(pedido) == {"email", "senha"}
    assert pedido["senha"]["minLength"] == 8
    assert "senha_protegida" not in pedido
    resposta = esquemas["AcessoSaida"]["properties"]
    assert set(resposta) == {"token_de_acesso", "tipo_do_token", "expira_em", "usuario"}
    assert "senha" not in resposta
    assert "senha_protegida" not in resposta
    tipo = resposta["tipo_do_token"]
    assert tipo.get("const", tipo.get("default")) == "Bearer" or tipo.get("enum") == ["Bearer"]
    assert "senha" not in esquemas["UsuarioSaida"]["properties"]
    assert "senha_protegida" not in esquemas["UsuarioSaida"]["properties"]
