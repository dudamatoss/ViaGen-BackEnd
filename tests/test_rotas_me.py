"""HTTP da conta autenticada. O serviço é substituído e o banco não abre."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import jwt
import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.autenticacao import get_usuario_atual, obter_usuario_atual
from app.configuracao import Configuracao
from app.erros import MENSAGEM_DEPENDENCIA, MENSAGEM_NAO_AUTENTICADO, NaoAutenticado
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.conta import obter_servico_de_usuario
from app.servicos.usuario import UsuarioServico
from app.tokens import criar_token_de_acesso

_IDENTIFICADOR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRO = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_SEGREDO = "d" * 32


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


def _cliente(servico: AsyncMock, monkeypatch) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: servico
    return TestClient(aplicacao)


def _servico(resultado: UsuarioSaida | None = None) -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)
    servico.buscar_autenticado.return_value = resultado or _usuario()
    return servico


def _token(configuracao: Configuracao, identificador: uuid.UUID = _IDENTIFICADOR) -> str:
    return criar_token_de_acesso(identificador, configuracao)


def _cabecalho(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _recusa() -> dict[str, str]:
    return {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}


def test_alias_aponta_para_a_mesma_dependencia():
    assert get_usuario_atual is obter_usuario_atual


def test_token_valido_devolve_a_conta_do_token_sem_senha(monkeypatch):
    configuracao = _configuracao()
    servico = _servico()
    saida = _usuario()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.get("/auth/me", headers=_cabecalho(_token(configuracao)))
        outro_id = cliente.get(
            f"/auth/me?identificador={_OUTRO}",
            headers={"Authorization": f"bearer {_token(configuracao)}"},
        )

    assert resposta.status_code == 200
    assert resposta.json() == saida.para_json()
    assert resposta.json()["id"] == str(_IDENTIFICADOR)
    assert outro_id.status_code == 200
    assert outro_id.json()["id"] == str(_IDENTIFICADOR)
    assert "senha" not in resposta.json()
    assert "senha_protegida" not in resposta.json()
    assert "segredo-de-teste" not in resposta.text
    assert _SEGREDO not in resposta.text
    assert servico.buscar_autenticado.await_count == 2
    assert servico.buscar_autenticado.await_args_list[0].args == (_IDENTIFICADOR,)
    assert servico.buscar_autenticado.await_args_list[1].args == (_IDENTIFICADOR,)


def test_token_ausente_ou_malformado_responde_401_sem_consultar(monkeypatch):
    servico = _servico()
    configuracao = _configuracao()
    agora = datetime.now(timezone.utc)
    sem_identificacao = jwt.encode(
        {"iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )
    identificacao_invalida = jwt.encode(
        {"sub": "conta", "iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )
    expirado = criar_token_de_acesso(
        _IDENTIFICADOR,
        configuracao,
        agora=agora - timedelta(minutes=31),
    )

    with _cliente(servico, monkeypatch) as cliente:
        pedidos = {
            "ausente": cliente.get("/auth/me"),
            "sem_token": cliente.get("/auth/me", headers={"Authorization": "Bearer"}),
            "outro_esquema": cliente.get("/auth/me", headers={"Authorization": "Basic abc"}),
            "sem_esquema": cliente.get("/auth/me", headers={"Authorization": "token-sem-esquema"}),
            "invalido": cliente.get("/auth/me", headers=_cabecalho("token-ruim")),
            "expirado": cliente.get("/auth/me", headers=_cabecalho(expirado)),
            "sem_sub": cliente.get("/auth/me", headers=_cabecalho(sem_identificacao)),
            "sub_invalido": cliente.get("/auth/me", headers=_cabecalho(identificacao_invalida)),
        }

    for nome, resposta in pedidos.items():
        assert resposta.status_code == 401, nome
        assert resposta.json() == _recusa(), nome
        assert resposta.headers["www-authenticate"] == "Bearer"
        assert "token-ruim" not in resposta.text
        assert "conta" not in resposta.text
        assert _SEGREDO not in resposta.text
    servico.buscar_autenticado.assert_not_called()


def test_conta_removida_responde_401_generico(monkeypatch):
    servico = _servico()
    servico.buscar_autenticado.side_effect = NaoAutenticado("pessoa@exemplo.com")
    configuracao = _configuracao()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.get("/auth/me", headers=_cabecalho(_token(configuracao)))

    assert resposta.status_code == 401
    assert resposta.json() == _recusa()
    assert resposta.headers["www-authenticate"] == "Bearer"
    assert "pessoa@exemplo.com" not in resposta.text
    servico.buscar_autenticado.assert_awaited_once_with(_IDENTIFICADOR)


def test_falha_de_persistencia_nao_revela_sql_nem_senha(monkeypatch):
    servico = _servico()
    servico.buscar_autenticado.side_effect = OperationalError(
        "SELECT senha_protegida FROM usuarios",
        {"email": "pessoa@exemplo.com"},
        Exception("password=segredo-de-teste"),
    )

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.get("/auth/me", headers=_cabecalho(_token(_configuracao())))

    assert resposta.status_code == 503
    assert resposta.json() == {
        "codigo": "dependencia_indisponivel",
        "mensagem": MENSAGEM_DEPENDENCIA,
    }
    assert "SELECT" not in resposta.text
    assert "senha_protegida" not in resposta.text
    assert "password" not in resposta.text
    assert "pessoa@exemplo.com" not in resposta.text


def test_openapi_da_conta_autenticada_exige_bearer_e_omite_senha(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    operacao = documento["paths"]["/auth/me"]["get"]
    assert set(documento["paths"]["/auth/me"]) == {"get"}
    assert operacao["tags"] == ["Conta"]
    assert operacao["summary"] == "Consultar a conta autenticada"
    assert "200" in operacao["responses"]
    assert "401" in operacao["responses"]
    assert operacao["responses"]["401"]["headers"]["WWW-Authenticate"]
    assert any("HTTPBearer" in esquema for esquema in operacao["security"])
    assert "HTTPBearer" in documento["components"]["securitySchemes"]
    assert "/auth/me/{identificador}" not in documento["paths"]
    propriedades = documento["components"]["schemas"]["UsuarioSaida"]["properties"]
    assert "senha" not in propriedades
    assert "senha_protegida" not in propriedades
    parametros = operacao.get("parameters", [])
    assert all(parametro["name"] != "identificador" for parametro in parametros)
