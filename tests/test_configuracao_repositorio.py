import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

from sqlalchemy.dialects import postgresql

from app.modelos.configuracao import Configuracao
from app.persistencia import registrar_modelos
from app.repositorios.configuracao import ConfiguracaoRepository

registrar_modelos()


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "idioma": "pt-BR",
        "aparencia_da_tela": "sistema",
        "data_atualizacao": datetime(2026, 10, 30, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Configuracao(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def test_buscar_por_usuario_devolve_a_linha_ou_none():
    async def executar() -> None:
        configuracao = _configuracao()
        sessao = _sessao()
        sessao.get.return_value = configuracao
        repositorio = ConfiguracaoRepository(sessao)

        encontrada = await repositorio.buscar_por_usuario(configuracao.id_do_usuario)
        assert encontrada is configuracao
        sessao.get.assert_awaited_with(Configuracao, configuracao.id_do_usuario)

        sessao.get.return_value = None
        assert await repositorio.buscar_por_usuario(configuracao.id_do_usuario) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_nao_carrega_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = ConfiguracaoRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id_do_usuario"]
        sql = str(consulta.compile(dialect=postgresql.dialect())).lower()
        assert "configuracoes" in sql
        assert "usuarios" not in sql
        assert "preferencias" not in sql

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_e_atualizar_enviam_o_pendente_sem_commit():
    async def executar() -> None:
        momento = datetime(2026, 10, 30, tzinfo=timezone.utc)
        configuracao = _configuracao(data_atualizacao=momento)
        sessao = _sessao()
        repositorio = ConfiguracaoRepository(sessao)

        assert await repositorio.adicionar(configuracao) is configuracao
        sessao.add.assert_called_once_with(configuracao)
        sessao.flush.assert_awaited_once()

        configuracao.aparencia_da_tela = "claro"
        assert await repositorio.atualizar(configuracao) is configuracao
        assert configuracao.aparencia_da_tela == "claro"
        assert configuracao.data_atualizacao == momento
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_a_linha_e_devolve_none_se_faltar():
    async def executar() -> None:
        configuracao = _configuracao()
        sessao = _sessao()
        sessao.get.return_value = configuracao
        repositorio = ConfiguracaoRepository(sessao)

        assert await repositorio.excluir(configuracao.id_do_usuario) is configuracao
        sessao.delete.assert_awaited_once_with(configuracao)
        sessao.flush.assert_awaited_once()

        sessao.get.return_value = None
        assert await repositorio.excluir(configuracao.id_do_usuario) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
