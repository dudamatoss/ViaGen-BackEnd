from typing import Literal

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import Field, ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from app.banco import ConexaoIndisponivel
from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.main import criar_aplicacao
from app.validacao import ModeloApi


class Amostra(ModeloApi):
    nome: str = Field(min_length=1, max_length=10)
    quantidade: int = Field(ge=1, le=5)
    situacao: Literal["ativa", "pausada"]


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
    )


def _cliente_com_amostra() -> TestClient:
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.post("/amostra-de-teste")
    async def amostra(dados: Amostra) -> dict[str, str]:
        return {"nome": dados.nome}

    return TestClient(aplicacao)


def test_modelo_rejeita_campo_desconhecido_e_texto_vazio():
    with pytest.raises(ValidationError):
        Amostra(nome="ok", quantidade=1, situacao="ativa", outro="x")
    with pytest.raises(ValidationError):
        Amostra(nome="   ", quantidade=1, situacao="ativa")


def test_modelo_aceita_texto_aparado_e_valor_permitido():
    amostra = Amostra(nome="  dia  ", quantidade=5, situacao="pausada")

    assert amostra.nome == "dia"


def test_requisicao_invalida_informa_o_campo_sem_repetir_o_valor():
    with _cliente_com_amostra() as cliente:
        resposta = cliente.post(
            "/amostra-de-teste",
            json={
                "nome": "segredo12",
                "quantidade": 0,
                "situacao": "ativa",
            },
        )

    corpo = resposta.json()
    assert resposta.status_code == 422
    assert corpo["codigo"] == "dados_invalidos"
    assert corpo["campos"] == [{"campo": "quantidade", "mensagem": "valor fora do limite"}]
    assert "segredo12" not in resposta.text
    assert "input" not in resposta.text


def test_campo_obrigatorio_e_valor_fora_da_lista():
    with _cliente_com_amostra() as cliente:
        sem_nome = cliente.post("/amostra-de-teste", json={"quantidade": 1, "situacao": "ativa"})
        situacao = cliente.post(
            "/amostra-de-teste",
            json={"nome": "ok", "quantidade": 1, "situacao": "outro"},
        )

    assert sem_nome.status_code == 422
    assert sem_nome.json()["campos"][0] == {"campo": "nome", "mensagem": "campo obrigatório"}
    assert situacao.status_code == 422
    assert situacao.json()["campos"][0]["mensagem"] == "valor não permitido"


def test_tipo_incompativel_nao_vira_erro_interno():
    with _cliente_com_amostra() as cliente:
        resposta = cliente.post(
            "/amostra-de-teste",
            json={"nome": "ok", "quantidade": "muitos", "situacao": "ativa"},
        )

    assert resposta.status_code == 422
    assert resposta.json()["codigo"] == "dados_invalidos"
    assert resposta.json()["campos"][0]["mensagem"] == "tipo inválido"


def test_rota_inexistente_responde_nao_encontrado():
    aplicacao = criar_aplicacao(_configuracao())

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/rota-que-nao-existe")

    assert resposta.status_code == 404
    assert resposta.json() == {
        "codigo": "nao_encontrado",
        "mensagem": "Recurso não encontrado.",
    }


def test_recurso_nao_encontrado_usa_o_codigo_padrao():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/ausente-de-teste")
    async def ausente() -> None:
        raise RecursoNaoEncontrado()

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.get("/ausente-de-teste")

    assert resposta.status_code == 404
    assert resposta.json()["codigo"] == "nao_encontrado"


def test_http_exception_preserva_a_mensagem_segura():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/recusa-de-teste")
    async def recusa() -> None:
        raise HTTPException(status_code=400, detail="Pedido incompleto.")

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.get("/recusa-de-teste")

    assert resposta.status_code == 400
    assert resposta.json() == {
        "codigo": "requisicao_recusada",
        "mensagem": "Pedido incompleto.",
    }


def test_integridade_nao_devolve_o_valor_duplicado():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.post("/conflito-de-teste")
    async def conflito() -> None:
        raise psycopg.errors.UniqueViolation("Key (email)=(segredo-de-teste) already exists.")

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.post("/conflito-de-teste")

    assert resposta.status_code == 409
    assert resposta.json()["codigo"] == "conflito"
    assert "segredo-de-teste" not in resposta.text


def test_integridade_do_orm_nao_devolve_o_sql():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.post("/conflito-do-orm")
    async def conflito() -> None:
        raise IntegrityError(
            "INSERT INTO usuarios (email) VALUES (%(email)s)",
            {"email": "segredo-de-teste"},
            Exception("duplicado"),
        )

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.post("/conflito-do-orm")

    assert resposta.status_code == 409
    assert resposta.json() == {
        "codigo": "conflito",
        "mensagem": "Os dados conflitam com uma regra já gravada.",
    }
    assert "segredo-de-teste" not in resposta.text
    assert "INSERT" not in resposta.text


def test_falha_operacional_do_orm_nao_devolve_a_senha():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/operacao-do-orm")
    async def operacao() -> None:
        raise OperationalError("SELECT 1", {}, Exception("password=segredo-de-teste"))

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.get("/operacao-do-orm")

    assert resposta.status_code == 503
    assert resposta.json()["codigo"] == "dependencia_indisponivel"
    assert "segredo-de-teste" not in resposta.text


def test_conflito_de_regra_nao_repete_o_email():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.post("/conflito-de-regra")
    async def conflito() -> None:
        raise Conflito()

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.post("/conflito-de-regra")

    assert resposta.status_code == 409
    assert resposta.json() == {
        "codigo": "conflito",
        "mensagem": "Os dados conflitam com uma regra já gravada.",
    }


def test_banco_indisponivel_nao_devolve_usuario_nem_senha():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/banco-de-teste")
    async def banco() -> None:
        raise ConexaoIndisponivel("viagen")

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.get("/banco-de-teste")

    assert resposta.status_code == 503
    assert resposta.json()["codigo"] == "dependencia_indisponivel"
    assert "usuario_de_teste" not in resposta.text
    assert "segredo-de-teste" not in resposta.text
