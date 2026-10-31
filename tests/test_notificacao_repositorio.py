import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql

from app.modelos.notificacao import Notificacao
from app.persistencia import registrar_modelos
from app.repositorios.notificacao import NotificacaoRepository

registrar_modelos()


def _notificacao(**alteracoes) -> Notificacao:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "avisa_roteiro": True,
        "avisa_viagem": True,
        "avisa_novidades": False,
        "data_atualizacao": datetime(2026, 10, 30, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Notificacao(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _sql(consulta) -> str:
    return str(consulta.compile(dialect=postgresql.dialect())).lower()


def test_buscar_por_usuario_devolve_a_linha_ou_none():
    async def executar() -> None:
        notificacao = _notificacao()
        sessao = _sessao()
        sessao.get.return_value = notificacao
        repositorio = NotificacaoRepository(sessao)

        encontrada = await repositorio.buscar_por_usuario(notificacao.id_do_usuario)
        assert encontrada is notificacao
        sessao.get.assert_awaited_with(Notificacao, notificacao.id_do_usuario)

        sessao.get.return_value = None
        assert await repositorio.buscar_por_usuario(notificacao.id_do_usuario) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_nao_carrega_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = NotificacaoRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id_do_usuario"]
        sql = _sql(consulta)
        assert "notificacoes" in sql
        assert "usuarios" not in sql

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_e_atualizar_enviam_o_pendente_sem_commit():
    async def executar() -> None:
        momento = datetime(2026, 10, 30, tzinfo=timezone.utc)
        notificacao = _notificacao(data_atualizacao=momento)
        sessao = _sessao()
        repositorio = NotificacaoRepository(sessao)

        assert await repositorio.adicionar(notificacao) is notificacao
        sessao.add.assert_called_once_with(notificacao)
        sessao.flush.assert_awaited_once()

        notificacao.avisa_novidades = True
        assert await repositorio.atualizar(notificacao) is notificacao
        assert notificacao.avisa_novidades is True
        assert notificacao.data_atualizacao == momento
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_a_linha_e_devolve_none_se_faltar():
    async def executar() -> None:
        notificacao = _notificacao()
        sessao = _sessao()
        sessao.get.return_value = notificacao
        repositorio = NotificacaoRepository(sessao)

        assert await repositorio.excluir(notificacao.id_do_usuario) is notificacao
        sessao.delete.assert_awaited_once_with(notificacao)
        sessao.flush.assert_awaited_once()

        sessao.get.return_value = None
        assert await repositorio.excluir(notificacao.id_do_usuario) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
