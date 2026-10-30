import asyncio
import uuid
from datetime import date
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.dia_roteiro import DiaRoteiro
from app.persistencia import registrar_modelos
from app.repositorios.dia_roteiro import DiaRoteiroRepository

registrar_modelos()


def _dia(**alteracoes) -> DiaRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": uuid.uuid4(),
        "numero_do_dia": 1,
        "data_dia": date(2026, 11, 2),
        "titulo_do_dia": None,
    }
    dados.update(alteracoes)
    return DiaRoteiro(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(dias):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = dias
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("dias_roteiro", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("dias_roteiro", {}, Exception(origem))


def _compilado(consulta):
    return consulta.compile(dialect=postgresql.dialect())


def _sql(consulta) -> str:
    return str(_compilado(consulta)).lower()


def _valores(consulta):
    saida = []
    for valor in _compilado(consulta).params.values():
        if isinstance(valor, list):
            saida.extend(valor)
        else:
            saida.append(valor)
    return set(saida)


def test_buscar_por_id_devolve_o_dia_ou_none():
    async def executar() -> None:
        dia = _dia()
        sessao = _sessao()
        sessao.get.return_value = dia
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.buscar_por_id(dia.id) is dia
        sessao.get.assert_awaited_with(DiaRoteiro, dia.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(dia.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_proposta_filtra_pela_proposta():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        dia = _dia(id_proposta=proposta)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.buscar_da_proposta(dia.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = _valores(consulta)
        assert "id_proposta" in sql
        assert "join" not in sql
        assert "paradas" not in sql
        assert dia.id in valores
        assert outra in valores
        assert proposta not in valores
        assert str(dia.id) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(dia)
        assert await repositorio.buscar_da_proposta(dia.id, proposta) is dia

    asyncio.run(executar())


def test_listar_devolve_os_dias_da_proposta_na_ordem_do_roteiro():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        dias = [
            _dia(id_proposta=proposta, numero_do_dia=1, data_dia=date(2026, 11, 2)),
            _dia(
                id_proposta=proposta,
                numero_do_dia=2,
                data_dia=date(2026, 11, 3),
                titulo_do_dia="Olinda",
            ),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(dias)
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.listar(proposta, limite=2, deslocamento=20) == dias
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        valores = _valores(consulta)
        assert "id_proposta" in sql
        assert "numero_do_dia" in ordem
        assert "dias_roteiro.id" in ordem
        assert "desc" not in ordem
        assert "data_dia" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "paradas" not in sql
        assert proposta in valores
        assert 2 in valores
        assert 20 in valores
        assert outra not in valores
        assert str(proposta) not in sql
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_proposta_sem_dias_devolve_lista_vazia():
    async def executar() -> None:
        proposta = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.listar(proposta, limite=10, deslocamento=0) == []
        consulta = sessao.execute.await_args.args[0]
        assert proposta in _valores(consulta)
        assert "id_proposta" in _sql(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_propostas_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.listar(proposta, limite=10, deslocamento=0) == []
        assert proposta in _valores(sessao.execute.await_args.args[0])
        assert outra not in _valores(sessao.execute.await_args.args[0])

        assert await repositorio.listar(outra, limite=10, deslocamento=0) == []
        assert outra in _valores(sessao.execute.await_args.args[0])
        assert proposta not in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        proposta = uuid.uuid4()
        sessao = _sessao()
        repositorio = DiaRoteiroRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (DiaRoteiroRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(proposta, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(
            proposta,
            limite=DiaRoteiroRepository.LIMITE_MAXIMO,
            deslocamento=0,
        )
        assert DiaRoteiroRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_proposta" not in _sql(consulta)

        assert await repositorio.pertence_a_proposta(identificador, proposta) is True
        consulta = sessao.execute.await_args.args[0]
        valores = _valores(consulta)
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_proposta" in _sql(consulta)
        assert identificador in valores
        assert proposta in valores
        assert outra not in valores

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_proposta(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_envia_o_pendente_sem_commit():
    async def executar() -> None:
        dia = _dia(titulo_do_dia="Recife antigo")
        sessao = _sessao()
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.adicionar(dia) is dia
        sessao.add.assert_called_once_with(dia)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert dia.titulo_do_dia == "Recife antigo"
        assert dia.numero_do_dia == 1

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        dia = _dia(titulo_do_dia=None, numero_do_dia=1)
        sessao = _sessao()
        repositorio = DiaRoteiroRepository(sessao)
        dia.titulo_do_dia = "Praia"
        dia.data_dia = date(2026, 11, 4)

        assert await repositorio.atualizar(dia) is dia
        assert dia.titulo_do_dia == "Praia"
        assert dia.data_dia == date(2026, 11, 4)
        assert dia.numero_do_dia == 1
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_o_dia():
    async def executar() -> None:
        dia = _dia()
        sessao = _sessao()
        sessao.get.return_value = dia
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.excluir(dia.id) is dia
        sessao.delete.assert_awaited_once_with(dia)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(dia.id) is None

    asyncio.run(executar())


def test_dia_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        proposta = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = DiaRoteiroRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_da_proposta(identificador, proposta) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_proposta(identificador, proposta) is False
        assert await repositorio.excluir(identificador) is None
        sessao.delete.assert_not_called()
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_numero_ou_data_repetidos_e_proposta_inexistente_sobem_no_flush():
    async def executar() -> None:
        proposta = uuid.uuid4()
        sessao = _sessao()
        repositorio = DiaRoteiroRepository(sessao)
        primeiro = _dia(id_proposta=proposta, numero_do_dia=1, data_dia=date(2026, 11, 2))

        assert await repositorio.adicionar(primeiro) is primeiro
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_numero_do_dia")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(
                _dia(id_proposta=proposta, numero_do_dia=1, data_dia=date(2026, 11, 3))
            )

        sessao.flush.side_effect = _restricao("indice_unico_data_do_dia")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(
                _dia(id_proposta=proposta, numero_do_dia=2, data_dia=date(2026, 11, 2))
            )

        sessao.flush.side_effect = _restricao("dias_roteiro_id_proposta_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_dia())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = DiaRoteiroRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.existe(identificador)
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        um = _dia()
        outro = _dia()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = um
        sessao_b.get.return_value = outro

        repositorio_a = DiaRoteiroRepository(sessao_a)
        repositorio_b = DiaRoteiroRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(um.id) is um
        assert await repositorio_b.buscar_por_id(outro.id) is outro
        sessao_a.get.assert_awaited_once_with(DiaRoteiro, um.id)
        sessao_b.get.assert_awaited_once_with(DiaRoteiro, outro.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
