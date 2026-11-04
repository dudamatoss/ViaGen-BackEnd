"""Token de acesso, sem banco."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.autenticacao import obter_id_do_solicitante
from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.main import criar_aplicacao
from app.tokens import TokenInvalido, criar_token_de_acesso, ler_id_do_usuario

_SEGREDO = "a" * 32
_OUTRO = "b" * 32


def _configuracao(segredo: str = _SEGREDO, **alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "",
        "viagen_jwt_segredo": segredo,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def test_token_valido_devolve_o_id_assinado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(identificador, configuracao)

    assert ler_id_do_usuario(token, configuracao) == identificador
    assert _SEGREDO not in token


def test_token_adulterado_ou_com_outro_segredo_e_recusado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(identificador, configuracao)
    adulterado = token[:-1] + ("a" if token[-1] != "a" else "b")

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(adulterado, configuracao)
    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, _configuracao(_OUTRO))
    with pytest.raises(TokenInvalido):
        ler_id_do_usuario("", configuracao)


def test_token_expirado_e_recusado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(
        identificador,
        configuracao,
        agora=datetime.now(timezone.utc) - timedelta(minutes=31),
    )

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, configuracao)


def test_identificador_que_nao_e_uuid_e_recusado():
    configuracao = _configuracao()
    agora = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": "conta", "iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, configuracao)


def test_segredo_ausente_nao_assina():
    with pytest.raises(TokenInvalido):
        criar_token_de_acesso(uuid.uuid4(), _configuracao(""))


def test_dependencia_entrega_o_id_e_recusa_o_token_ruim():
    identificador = uuid.uuid4()
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/quem-pede-teste")
    def ver(id_do_solicitante: uuid.UUID = Depends(obter_id_do_solicitante)) -> dict[str, str]:
        return {"id": str(id_do_solicitante)}

    token = criar_token_de_acesso(identificador, aplicacao.state.configuracao)
    with TestClient(aplicacao) as cliente:
        ausente = cliente.get("/quem-pede-teste")
        invalido = cliente.get("/quem-pede-teste", headers={"Authorization": "Bearer token-ruim"})
        valido = cliente.get("/quem-pede-teste", headers={"Authorization": f"Bearer {token}"})

    assert ausente.status_code == 401
    assert ausente.json()["codigo"] == "nao_autenticado"
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert "token-ruim" not in invalido.text
    assert invalido.status_code == 401
    assert invalido.headers["www-authenticate"] == "Bearer"
    assert valido.status_code == 200
    assert valido.json() == {"id": str(identificador)}
