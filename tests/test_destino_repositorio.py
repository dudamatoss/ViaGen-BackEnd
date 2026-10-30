import asyncio
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.destino import Destino
from app.persistencia import registrar_modelos
from app.repositorios.destino import DestinoRepository

registrar_modelos()


def _destino(**alteracoes) -> Destino:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "ordem_do_destino": 1,
        "nome_destino": "Recife",
        "id_lugar": None,
    }
    dados.update(alteracoes)
    return Destino(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(destinos):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = destinos
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("destinos", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("destinos", {}, Exception(origem))


def _compilado(consulta):
    return consulta.compile(dialect=postgresql.dialect())


def _sql(consulta) -> str:
    return str(_compilado(consulta)).lower()


def test_buscar_por_id_devolve_o_destino_ou_none():
    async def executar() -> None:
        destino = _destino()
        sessao = _sessao()
        sessao.get.return_value = destino
        repositorio = DestinoRepository(sessao)

        assert await repositorio.buscar_por_id(destino.id) is destino
        sessao.get.assert_awaited_with(Destino, destino.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(destino.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_viagem_filtra_pela_viagem():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        destino = _destino(id_da_viagem=viagem)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = DestinoRepository(sessao)

        assert await repositorio.buscar_da_viagem(destino.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert "id_da_viagem" in sql
        assert "join" not in sql
        assert "lugares" not in sql
        assert destino.id in valores
        assert outra in valores
        assert viagem not in valores
        assert str(destino.id) not in sql
        assert str(outra) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(destino)
        assert await repositorio.buscar_da_viagem(destino.id, viagem) is destino

    asyncio.run(executar())


def test_listar_so_devolve_destinos_da_viagem_com_pagina_e_ordem():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        destinos = [
            _destino(id_da_viagem=viagem, ordem_do_destino=1),
            _destino(id_da_viagem=viagem, ordem_do_destino=2),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(destinos)
        repositorio = DestinoRepository(sessao)

        assert await repositorio.listar(viagem, limite=2, deslocamento=20) == destinos
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert "id_da_viagem" in sql
        assert "order by" in sql
        assert "ordem_do_destino" in sql
        assert "desc" not in sql
        assert "destinos.id" in sql
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "lugares" not in sql
        assert viagem in valores
        assert 2 in valores
        assert 20 in valores
        assert outra not in valores
        assert str(viagem) not in sql
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_viagens_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = DestinoRepository(sessao)

        assert await repositorio.listar(viagem, limite=10, deslocamento=0) == []
        primeira = sessao.execute.await_args.args[0]
        valores = set(_compilado(primeira).params.values())
        assert viagem in valores
        assert outra not in valores

        assert await repositorio.listar(outra, limite=10, deslocamento=0) == []
        segunda = sessao.execute.await_args.args[0]
        valores = set(_compilado(segunda).params.values())
        assert outra in valores
        assert viagem not in valores

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = DestinoRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (DestinoRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(viagem, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(viagem, limite=DestinoRepository.LIMITE_MAXIMO, deslocamento=0)
        consulta = sessao.execute.await_args.args[0]
        valores = set(_compilado(consulta).params.values())
        assert DestinoRepository.LIMITE_MAXIMO in valores

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = DestinoRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" not in _sql(consulta)

        assert await repositorio.pertence_a_viagem(identificador, viagem) is True
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" in sql
        assert identificador in valores
        assert viagem in valores
        assert outra not in valores
        assert str(viagem) not in sql

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_viagem(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_grava_o_destino_e_preserva_o_lugar_opcional():
    async def executar() -> None:
        lugar = uuid.uuid4()
        sem_lugar = _destino(id_lugar=None)
        com_lugar = _destino(id_lugar=lugar, ordem_do_destino=2, nome_destino="Olinda")
        sessao = _sessao()
        repositorio = DestinoRepository(sessao)

        assert await repositorio.adicionar(sem_lugar) is sem_lugar
        assert await repositorio.adicionar(com_lugar) is com_lugar
        assert [chamada.args[0] for chamada in sessao.add.call_args_list] == [
            sem_lugar,
            com_lugar,
        ]
        assert sem_lugar.id_lugar is None
        assert com_lugar.id_lugar == lugar
        assert com_lugar.nome_destino == "Olinda"
        sessao.execute.assert_not_called()
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        lugar = uuid.uuid4()
        destino = _destino(id_lugar=lugar, nome_destino="Recife", ordem_do_destino=1)
        sessao = _sessao()
        repositorio = DestinoRepository(sessao)
        destino.nome_destino = "Olinda"
        destino.ordem_do_destino = 2

        assert await repositorio.atualizar(destino) is destino
        assert destino.nome_destino == "Olinda"
        assert destino.ordem_do_destino == 2
        assert destino.id_lugar == lugar
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.delete.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_o_destino():
    async def executar() -> None:
        lugar = uuid.uuid4()
        destino = _destino(id_lugar=lugar)
        sessao = _sessao()
        sessao.get.return_value = destino
        repositorio = DestinoRepository(sessao)

        assert await repositorio.excluir(destino.id) is destino
        sessao.delete.assert_awaited_once_with(destino)
        assert destino.id_lugar == lugar
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(destino.id) is None

    asyncio.run(executar())


def test_destino_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        viagem = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = DestinoRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_da_viagem(identificador, viagem) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_viagem(identificador, viagem) is False
        assert await repositorio.excluir(identificador) is None
        sessao.delete.assert_not_called()
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = DestinoRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.existe(identificador)
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_restricao_de_viagem_ou_lugar_no_flush_nao_e_ocultada():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = DestinoRepository(sessao)
        sessao.flush.side_effect = _restricao("destinos_id_da_viagem_fkey")

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_destino())

        sessao.flush.side_effect = _restricao("destinos_id_lugar_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_destino(id_lugar=uuid.uuid4()))
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_ordem_repetida_na_viagem_deixa_a_restricao_subir():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = DestinoRepository(sessao)

        primeira = _destino(id_da_viagem=viagem, ordem_do_destino=1)
        assert await repositorio.adicionar(primeira) is primeira
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_destino_na_viagem")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_destino(id_da_viagem=viagem, ordem_do_destino=1))
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        um = _destino()
        outro = _destino()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = um
        sessao_b.get.return_value = outro

        repositorio_a = DestinoRepository(sessao_a)
        repositorio_b = DestinoRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(um.id) is um
        assert await repositorio_b.buscar_por_id(outro.id) is outro
        sessao_a.get.assert_awaited_once_with(Destino, um.id)
        sessao_b.get.assert_awaited_once_with(Destino, outro.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
