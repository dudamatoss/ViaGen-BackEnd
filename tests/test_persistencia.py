import asyncio

import psycopg
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.persistencia import (
    Base,
    criar_fabrica_de_sessoes,
    criar_motor,
    obter_sessao,
    registrar_modelos,
    url_do_banco,
)


def _configuracao(senha: str = "") -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha=senha,
    )


def test_base_e_declarativa_e_o_registro_declara_os_modelos_autorizados():
    registrar_modelos()

    assert issubclass(Base, DeclarativeBase)
    assert set(Base.metadata.tables) == {
        "usuarios",
        "preferencias",
        "notificacoes",
        "configuracoes",
        "viagens",
        "destinos",
        "pontos_destino",
        "propostas",
        "dias_roteiro",
        "paradas",
        "lugares",
        "trajetos",
        "conversas",
        "mensagens",
        "geracoes",
        "chamadas_ia",
        "avisos_roteiro",
        "confirmacoes",
        "trechos_da_hospedagem",
    }


def test_url_usa_o_driver_psycopg_e_omite_senha_vazia():
    url = url_do_banco(_configuracao())

    assert url.drivername == "postgresql+psycopg"
    assert url.username == "usuario_de_teste"
    assert url.host == "localhost"
    assert url.port == 5432
    assert url.database == "viagen"
    assert url.password is None


def test_url_esconde_a_senha_quando_ela_existe():
    url = url_do_banco(_configuracao("segredo-de-teste"))

    assert url.password == "segredo-de-teste"
    assert "segredo-de-teste" not in str(url)
    assert "segredo-de-teste" not in repr(url)


def test_criar_o_motor_nao_abre_conexao(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("criar o motor não deve conectar")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    motor = criar_motor(_configuracao("segredo-de-teste"))

    assert isinstance(motor, AsyncEngine)
    assert motor.dialect.driver == "psycopg"
    assert motor.dialect.is_async
    assert isinstance(motor.pool, NullPool)
    assert "segredo-de-teste" not in repr(motor)
    asyncio.run(motor.dispose())


def test_conexao_do_motor_repassa_o_psycopg_sem_pool(monkeypatch):
    capturado: dict[str, object] = {}

    async def conectar(**parametros):
        capturado.update(parametros)
        raise psycopg.OperationalError("sem banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conectar)
    motor = criar_motor(_configuracao())

    async def tentar() -> None:
        with pytest.raises(Exception):
            async with motor.connect():
                pass
        await motor.dispose()

    asyncio.run(tentar())

    assert capturado["host"] == "localhost"
    assert capturado["port"] == 5432
    assert capturado["dbname"] == "viagen"
    assert capturado["user"] == "usuario_de_teste"
    assert capturado["connect_timeout"] == 5
    assert "password" not in capturado


def test_sessao_abre_e_fecha_sem_conectar(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("abrir a sessão não deve conectar")

    fechamentos: list[AsyncSession] = []
    original = AsyncSession.close

    async def registrar_fechamento(self: AsyncSession) -> None:
        fechamentos.append(self)
        await original(self)

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    monkeypatch.setattr(AsyncSession, "close", registrar_fechamento)
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def usar() -> None:
        async with fabrica() as sessao:
            assert isinstance(sessao, AsyncSession)
        await motor.dispose()

    asyncio.run(usar())
    assert len(fechamentos) == 1


def test_ciclo_disponibiliza_a_sessao_e_descarta_o_motor(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("subir a aplicação não deve conectar")

    descartes: list[AsyncEngine] = []
    original = AsyncEngine.dispose

    async def registrar_descarte(self: AsyncEngine, close: bool = True) -> None:
        descartes.append(self)
        await original(self, close=close)

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    monkeypatch.setattr(AsyncEngine, "dispose", registrar_descarte)

    def proibir_criar_tabelas(*_argumentos, **_parametros):
        raise AssertionError("o ORM não deve criar tabelas")

    monkeypatch.setattr(Base.metadata, "create_all", proibir_criar_tabelas)
    monkeypatch.setattr(Base.metadata, "drop_all", proibir_criar_tabelas)

    aplicacao = criar_aplicacao(_configuracao("segredo-de-teste"))
    vistas: list[str] = []

    @aplicacao.get("/sessao-de-teste")
    async def ver_sessao(sessao: AsyncSession = Depends(obter_sessao)) -> dict[str, bool]:
        vistas.append(type(sessao).__name__)
        return {"ok": True}

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/sessao-de-teste")

    assert resposta.status_code == 200
    assert vistas == ["AsyncSession"]
    assert len(descartes) == 1
    assert "segredo-de-teste" not in resposta.text
