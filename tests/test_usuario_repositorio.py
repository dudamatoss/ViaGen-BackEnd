import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql

from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos
from app.repositorios.usuario import UsuarioRepository

registrar_modelos()


def _usuario(**alteracoes) -> Usuario:
    dados = {
        "id": uuid.uuid4(),
        "nome_completo": "Pessoa de teste",
        "email": "pessoa@exemplo.com",
        "senha_protegida": "hash-de-teste",
        "data_aceite_termos": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Usuario(**dados)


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


def test_buscar_por_id_devolve_o_usuario_ou_none():
    async def executar() -> None:
        pessoa = _usuario()
        sessao = _sessao()
        sessao.get.return_value = pessoa
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.buscar_por_id(pessoa.id) is pessoa
        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(pessoa.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_email_usa_lower_e_devolve_none_se_nao_achar():
    async def executar() -> None:
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.buscar_por_email("Pessoa@Exemplo.com") is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "lower" in sql
        assert "pessoa@exemplo.com" not in sql
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_email_devolve_o_registro_encontrado():
    async def executar() -> None:
        pessoa = _usuario(email="pessoa@exemplo.com")
        sessao = _sessao()
        sessao.execute.return_value = _resultado(pessoa)

        assert await UsuarioRepository(sessao).buscar_por_email("PESSOA@exemplo.com") is pessoa

    asyncio.run(executar())


def test_listar_aplica_limite_deslocamento_e_ordem_estavel():
    async def executar() -> None:
        pessoas = [_usuario(), _usuario()]
        sessao = _sessao()
        resultado = Mock()
        resultado.scalars.return_value.all.return_value = pessoas
        sessao.execute.return_value = resultado
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.listar(limite=2, deslocamento=20) == pessoas
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "order by" in sql
        assert "data_criacao" in sql
        assert "limit" in sql
        assert "offset" in sql
        valores = set(consulta.compile(dialect=postgresql.dialect()).params.values())
        assert 2 in valores
        assert 20 in valores
        sessao.commit.assert_not_called()

        sessao.execute.reset_mock()
        with pytest.raises(ValueError):
            await repositorio.listar(limite=0, deslocamento=0)
        with pytest.raises(ValueError):
            await repositorio.listar(limite=101, deslocamento=0)
        with pytest.raises(ValueError):
            await repositorio.listar(limite=1, deslocamento=-1)
        sessao.execute.assert_not_called()

    asyncio.run(executar())


def test_existe_e_existe_email_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe_email("Outra@Exemplo.com") is False
        consulta_email = sessao.execute.await_args.args[0]
        assert "lower" in _sql(consulta_email)
        assert [coluna.name for coluna in consulta_email.selected_columns] == ["id"]

        sessao.execute.return_value = _resultado(identificador)
        assert await repositorio.buscar_id_por_email("Outra@Exemplo.com") == identificador
        consulta_id = sessao.execute.await_args.args[0]
        sql_id = _sql(consulta_id)
        assert "lower" in sql_id
        assert "senha_protegida" not in sql_id
        assert [coluna.name for coluna in consulta_id.selected_columns] == ["id"]

    asyncio.run(executar())


def test_adicionar_envia_o_pendente_sem_commit():
    async def executar() -> None:
        pessoa = _usuario()
        sessao = _sessao()
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.adicionar(pessoa) is pessoa
        sessao.add.assert_called_once_with(pessoa)
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        pessoa = _usuario()
        sessao = _sessao()
        repositorio = UsuarioRepository(sessao)
        pessoa.nome_completo = "Nome alterado"

        assert await repositorio.atualizar(pessoa) is pessoa
        sessao.add.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_quem_existe_e_devolve_none_se_faltar():
    async def executar() -> None:
        pessoa = _usuario()
        sessao = _sessao()
        sessao.get.return_value = pessoa
        repositorio = UsuarioRepository(sessao)

        assert await repositorio.excluir(pessoa.id) is pessoa
        sessao.delete.assert_awaited_once_with(pessoa)
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(pessoa.id) is None

    asyncio.run(executar())
