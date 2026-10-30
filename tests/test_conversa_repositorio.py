import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.conversa import Conversa
from app.persistencia import registrar_modelos
from app.repositorios.conversa import ConversaRepository

registrar_modelos()


def _conversa(**alteracoes) -> Conversa:
    momento = datetime(2026, 10, 21, tzinfo=timezone.utc)
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "data_criacao": momento,
        "data_atualizacao": momento,
    }
    dados.update(alteracoes)
    return Conversa(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("conversas", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("conversas", {}, Exception(origem))


def _compilado(consulta):
    return consulta.compile(dialect=postgresql.dialect())


def _sql(consulta) -> str:
    return str(_compilado(consulta)).lower()


def _valores(consulta):
    return set(_compilado(consulta).params.values())


def test_buscar_por_id_devolve_a_conversa_ou_none():
    async def executar() -> None:
        conversa = _conversa()
        sessao = _sessao()
        sessao.get.return_value = conversa
        repositorio = ConversaRepository(sessao)

        assert await repositorio.buscar_por_id(conversa.id) is conversa
        sessao.get.assert_awaited_with(Conversa, conversa.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(conversa.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_viagem_filtra_so_a_viagem_informada():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        conversa = _conversa(id_da_viagem=viagem)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = ConversaRepository(sessao)

        assert await repositorio.buscar_por_viagem(outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_da_viagem" in sql
        assert "join" not in sql
        assert "mensagens" not in sql
        assert outra in _valores(consulta)
        assert viagem not in _valores(consulta)
        assert str(outra) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(conversa)
        assert await repositorio.buscar_por_viagem(viagem) is conversa

    asyncio.run(executar())


def test_viagem_sem_conversa_devolve_ausencia():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = ConversaRepository(sessao)

        assert await repositorio.buscar_por_viagem(viagem) is None
        assert await repositorio.existe_da_viagem(viagem) is False
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert viagem in _valores(consulta)
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_existe_e_existe_da_viagem_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = ConversaRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" not in _sql(consulta)

        assert await repositorio.existe_da_viagem(viagem) is True
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" in sql
        assert viagem in _valores(consulta)
        assert outra not in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.existe_da_viagem(outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_grava_a_conversa_sem_mensagens():
    async def executar() -> None:
        viagem = uuid.uuid4()
        conversa = _conversa(id_da_viagem=viagem)
        sessao = _sessao()
        repositorio = ConversaRepository(sessao)

        assert await repositorio.adicionar(conversa) is conversa
        sessao.add.assert_called_once_with(conversa)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert conversa.id_da_viagem == viagem

    asyncio.run(executar())


def test_atualizar_preserva_as_datas_que_ja_estao_no_objeto():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, tzinfo=timezone.utc)
        conversa = _conversa(data_criacao=momento, data_atualizacao=momento)
        sessao = _sessao()
        repositorio = ConversaRepository(sessao)

        assert await repositorio.atualizar(conversa) is conversa
        assert conversa.data_criacao == momento
        assert conversa.data_atualizacao == momento
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_conversa():
    async def executar() -> None:
        conversa = _conversa()
        sessao = _sessao()
        sessao.get.return_value = conversa
        repositorio = ConversaRepository(sessao)

        assert await repositorio.excluir(conversa.id) is conversa
        sessao.delete.assert_awaited_once_with(conversa)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(conversa.id) is None

    asyncio.run(executar())


def test_segunda_conversa_da_mesma_viagem_deixa_a_unicidade_subir():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = ConversaRepository(sessao)

        assert await repositorio.adicionar(_conversa(id_da_viagem=viagem)) is not None
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unica_conversa_da_viagem")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_conversa(id_da_viagem=viagem))
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_viagens_diferentes_guardam_conversas_distintas():
    async def executar() -> None:
        primeira_viagem = uuid.uuid4()
        segunda_viagem = uuid.uuid4()
        primeira = _conversa(id_da_viagem=primeira_viagem)
        segunda = _conversa(id_da_viagem=segunda_viagem)
        sessao = _sessao()
        repositorio = ConversaRepository(sessao)

        assert await repositorio.adicionar(primeira) is primeira
        assert await repositorio.adicionar(segunda) is segunda
        assert primeira.id_da_viagem == primeira_viagem
        assert segunda.id_da_viagem == segunda_viagem
        assert primeira.id_da_viagem != segunda.id_da_viagem
        sessao.execute.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_viagem_inexistente_sobe_no_flush():
    async def executar() -> None:
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("conversas_id_da_viagem_fkey")
        repositorio = ConversaRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_conversa())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = ConversaRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.buscar_por_viagem(uuid.uuid4())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        uma = _conversa()
        outra = _conversa()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = ConversaRepository(sessao_a)
        repositorio_b = ConversaRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.get.assert_awaited_once_with(Conversa, uma.id)
        sessao_b.get.assert_awaited_once_with(Conversa, outra.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
