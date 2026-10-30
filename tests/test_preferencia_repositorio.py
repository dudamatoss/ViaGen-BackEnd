import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.preferencia import Preferencia
from app.persistencia import registrar_modelos
from app.repositorios.preferencia import PreferenciaRepository

registrar_modelos()


def _preferencia(**alteracoes) -> Preferencia:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "estilo_de_viagem": "equilibrado",
        "tipo_de_acomodacao": "hotel",
        "interesses": "museus",
        "destinos_que_quer_evitar": None,
        "data_atualizacao": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Preferencia(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("preferencias", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("preferencias", {}, Exception(origem))


def _sql(consulta) -> str:
    return str(consulta.compile(dialect=postgresql.dialect())).lower()


def test_buscar_por_usuario_devolve_a_preferencia_ou_none():
    async def executar() -> None:
        preferencia = _preferencia()
        sessao = _sessao()
        sessao.get.return_value = preferencia
        repositorio = PreferenciaRepository(sessao)

        encontrada = await repositorio.buscar_por_usuario(preferencia.id_do_usuario)
        assert encontrada is preferencia
        sessao.get.assert_awaited_with(Preferencia, preferencia.id_do_usuario)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_usuario(preferencia.id_do_usuario) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_usuario_sem_preferencia_devolve_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.buscar_por_usuario(identificador) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.excluir(identificador) is None
        sessao.delete.assert_not_called()
        sessao.flush.assert_not_called()
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_existe_nao_carrega_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id_do_usuario"]
        sql = _sql(consulta)
        assert "preferencias" in sql
        assert "usuarios" not in sql
        assert identificador in consulta.compile(dialect=postgresql.dialect()).params.values()

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_envia_o_pendente_sem_commit():
    async def executar() -> None:
        preferencia = _preferencia(
            estilo_de_viagem=None,
            tipo_de_acomodacao=None,
            interesses=None,
            destinos_que_quer_evitar=None,
        )
        sessao = _sessao()
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.adicionar(preferencia) is preferencia
        sessao.add.assert_called_once_with(preferencia)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert preferencia.estilo_de_viagem is None
        assert preferencia.tipo_de_acomodacao is None

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, tzinfo=timezone.utc)
        preferencia = _preferencia(data_atualizacao=momento)
        sessao = _sessao()
        repositorio = PreferenciaRepository(sessao)
        preferencia.estilo_de_viagem = "cultural"
        preferencia.tipo_de_acomodacao = "pousada"

        assert await repositorio.atualizar(preferencia) is preferencia
        assert preferencia.estilo_de_viagem == "cultural"
        assert preferencia.tipo_de_acomodacao == "pousada"
        assert preferencia.data_atualizacao == momento
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_o_registro_e_devolve_none_se_faltar():
    async def executar() -> None:
        preferencia = _preferencia()
        sessao = _sessao()
        sessao.get.return_value = preferencia
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.excluir(preferencia.id_do_usuario) is preferencia
        sessao.delete.assert_awaited_once_with(preferencia)
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(preferencia.id_do_usuario) is None

    asyncio.run(executar())


def test_usuario_inexistente_falha_so_ao_gravar():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.buscar_por_usuario(identificador) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.excluir(identificador) is None

        sessao.flush.side_effect = _restricao("preferencias_id_do_usuario_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_preferencia(id_do_usuario=identificador))
        sessao.rollback.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_segunda_preferencia_deixa_a_restricao_subir():
    async def executar() -> None:
        identificador = uuid.uuid4()
        assert [coluna.name for coluna in Preferencia.__table__.primary_key.columns] == [
            "id_do_usuario"
        ]
        sessao = _sessao()
        repositorio = PreferenciaRepository(sessao)

        primeira = _preferencia(id_do_usuario=identificador)
        assert await repositorio.adicionar(primeira) is primeira
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("preferencias_pkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_preferencia(id_do_usuario=identificador))
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_codigo_fora_do_check_nao_e_traduzido_nem_ocultado():
    async def executar() -> None:
        preferencia = _preferencia(
            estilo_de_viagem="Econômico",
            tipo_de_acomodacao="resort",
        )
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("preferencias_estilo")
        repositorio = PreferenciaRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(preferencia)

        assert preferencia.estilo_de_viagem == "Econômico"
        assert preferencia.tipo_de_acomodacao == "resort"
        sessao.add.assert_called_once_with(preferencia)
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_codigos_aceitos_permanecem_como_vieram():
    async def executar() -> None:
        preferencia = _preferencia(
            estilo_de_viagem="economico",
            tipo_de_acomodacao="apartamento",
            interesses="praia, museu",
            destinos_que_quer_evitar="centro",
        )
        sessao = _sessao()
        repositorio = PreferenciaRepository(sessao)

        assert await repositorio.adicionar(preferencia) is preferencia
        assert preferencia.estilo_de_viagem == "economico"
        assert preferencia.tipo_de_acomodacao == "apartamento"
        assert preferencia.interesses == "praia, museu"
        assert preferencia.destinos_que_quer_evitar == "centro"

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = PreferenciaRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_usuario(identificador)

        sessao.get.side_effect = None
        sessao.get.return_value = _preferencia(id_do_usuario=identificador)
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.existe(identificador)

        sessao.flush.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.atualizar(_preferencia(id_do_usuario=identificador))
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        uma = _preferencia()
        outra = _preferencia()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = PreferenciaRepository(sessao_a)
        repositorio_b = PreferenciaRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_usuario(uma.id_do_usuario) is uma
        assert await repositorio_b.buscar_por_usuario(outra.id_do_usuario) is outra
        sessao_a.get.assert_awaited_once_with(Preferencia, uma.id_do_usuario)
        sessao_b.get.assert_awaited_once_with(Preferencia, outra.id_do_usuario)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
