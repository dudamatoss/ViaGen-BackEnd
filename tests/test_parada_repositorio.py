import asyncio
import uuid
from datetime import time
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.parada import Parada
from app.persistencia import registrar_modelos
from app.repositorios.parada import ParadaRepository

registrar_modelos()


def _parada(**alteracoes) -> Parada:
    dados = {
        "id": uuid.uuid4(),
        "id_do_dia": uuid.uuid4(),
        "ordem_no_dia": 1,
        "id_lugar": None,
        "nome_da_parada": "Marco Zero",
        "cidade": "Recife",
        "pais": "Brasil",
        "hora_de_inicio": None,
        "hora_de_fim": None,
        "horario_visita": "ainda_nao_verificado",
        "comentario": None,
    }
    dados.update(alteracoes)
    return Parada(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(paradas):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = paradas
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("paradas", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("paradas", {}, Exception(origem))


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


def test_buscar_por_id_devolve_a_parada_ou_none():
    async def executar() -> None:
        parada = _parada()
        sessao = _sessao()
        sessao.get.return_value = parada
        repositorio = ParadaRepository(sessao)

        assert await repositorio.buscar_por_id(parada.id) is parada
        sessao.get.assert_awaited_with(Parada, parada.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(parada.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_do_dia_filtra_pelo_dia():
    async def executar() -> None:
        dia = uuid.uuid4()
        outro = uuid.uuid4()
        parada = _parada(id_do_dia=dia)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = ParadaRepository(sessao)

        assert await repositorio.buscar_do_dia(parada.id, outro) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = _valores(consulta)
        assert "id_do_dia" in sql
        assert "join" not in sql
        assert "lugares" not in sql
        assert parada.id in valores
        assert outro in valores
        assert dia not in valores
        assert str(parada.id) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(parada)
        assert await repositorio.buscar_do_dia(parada.id, dia) is parada

    asyncio.run(executar())


def test_listar_devolve_as_paradas_do_dia_na_ordem():
    async def executar() -> None:
        dia = uuid.uuid4()
        outro = uuid.uuid4()
        paradas = [
            _parada(id_do_dia=dia, ordem_no_dia=1, nome_da_parada="Marco Zero"),
            _parada(id_do_dia=dia, ordem_no_dia=2, nome_da_parada="Paço do Frevo"),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(paradas)
        repositorio = ParadaRepository(sessao)

        assert await repositorio.listar(dia, limite=2, deslocamento=20) == paradas
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        valores = _valores(consulta)
        assert "id_do_dia" in sql
        assert "ordem_no_dia" in ordem
        assert "paradas.id" in ordem
        assert "desc" not in ordem
        assert "hora_de_inicio" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "lugares" not in sql
        assert dia in valores
        assert 2 in valores
        assert 20 in valores
        assert outro not in valores
        assert str(dia) not in sql
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_dia_sem_paradas_devolve_lista_vazia():
    async def executar() -> None:
        dia = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = ParadaRepository(sessao)

        assert await repositorio.listar(dia, limite=10, deslocamento=0) == []
        consulta = sessao.execute.await_args.args[0]
        assert dia in _valores(consulta)
        assert "id_do_dia" in _sql(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_dias_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        dia = uuid.uuid4()
        outro = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = ParadaRepository(sessao)

        assert await repositorio.listar(dia, limite=10, deslocamento=0) == []
        assert dia in _valores(sessao.execute.await_args.args[0])
        assert outro not in _valores(sessao.execute.await_args.args[0])

        assert await repositorio.listar(outro, limite=10, deslocamento=0) == []
        assert outro in _valores(sessao.execute.await_args.args[0])
        assert dia not in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        dia = uuid.uuid4()
        sessao = _sessao()
        repositorio = ParadaRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (ParadaRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(dia, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(dia, limite=ParadaRepository.LIMITE_MAXIMO, deslocamento=0)
        assert ParadaRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        dia = uuid.uuid4()
        outro = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = ParadaRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_do_dia" not in _sql(consulta)

        assert await repositorio.pertence_ao_dia(identificador, dia) is True
        consulta = sessao.execute.await_args.args[0]
        valores = _valores(consulta)
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_do_dia" in _sql(consulta)
        assert identificador in valores
        assert dia in valores
        assert outro not in valores

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_ao_dia(identificador, outro) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_preserva_parada_com_e_sem_lugar():
    async def executar() -> None:
        lugar = uuid.uuid4()
        sem_lugar = _parada(id_lugar=None, horario_visita="ainda_nao_verificado")
        com_lugar = _parada(
            id_lugar=lugar,
            ordem_no_dia=2,
            nome_da_parada="Instituto Ricardo Brennand",
            horario_visita="dentro_do_horario",
            hora_de_inicio=time(10, 0),
            hora_de_fim=time(9, 0),
        )
        sessao = _sessao()
        repositorio = ParadaRepository(sessao)

        assert await repositorio.adicionar(sem_lugar) is sem_lugar
        assert await repositorio.adicionar(com_lugar) is com_lugar
        assert [chamada.args[0] for chamada in sessao.add.call_args_list] == [
            sem_lugar,
            com_lugar,
        ]
        assert sem_lugar.id_lugar is None
        assert com_lugar.id_lugar == lugar
        assert com_lugar.horario_visita == "dentro_do_horario"
        assert com_lugar.hora_de_inicio == time(10, 0)
        assert com_lugar.hora_de_fim == time(9, 0)
        sessao.execute.assert_not_called()
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        lugar = uuid.uuid4()
        parada = _parada(id_lugar=lugar, nome_da_parada="Marco Zero")
        sessao = _sessao()
        repositorio = ParadaRepository(sessao)
        parada.nome_da_parada = "Paço do Frevo"
        parada.comentario = "Entrada pela lateral"
        parada.horario_visita = "fora_do_horario"

        assert await repositorio.atualizar(parada) is parada
        assert parada.nome_da_parada == "Paço do Frevo"
        assert parada.comentario == "Entrada pela lateral"
        assert parada.horario_visita == "fora_do_horario"
        assert parada.id_lugar == lugar
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.delete.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_parada():
    async def executar() -> None:
        lugar = uuid.uuid4()
        parada = _parada(id_lugar=lugar)
        sessao = _sessao()
        sessao.get.return_value = parada
        repositorio = ParadaRepository(sessao)

        assert await repositorio.excluir(parada.id) is parada
        sessao.delete.assert_awaited_once_with(parada)
        assert parada.id_lugar == lugar
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(parada.id) is None

    asyncio.run(executar())


def test_parada_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        dia = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = ParadaRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_do_dia(identificador, dia) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_ao_dia(identificador, dia) is False
        assert await repositorio.excluir(identificador) is None
        sessao.delete.assert_not_called()
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_ordem_repetida_e_chaves_estrangeiras_sobem_no_flush():
    async def executar() -> None:
        dia = uuid.uuid4()
        sessao = _sessao()
        repositorio = ParadaRepository(sessao)

        assert await repositorio.adicionar(_parada(id_do_dia=dia, ordem_no_dia=1)) is not None
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_ordem_no_dia")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_parada(id_do_dia=dia, ordem_no_dia=1))

        sessao.flush.side_effect = _restricao("paradas_id_do_dia_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_parada())

        sessao.flush.side_effect = _restricao("paradas_id_lugar_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_parada(id_lugar=uuid.uuid4()))
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = ParadaRepository(sessao)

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
        uma = _parada()
        outra = _parada()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = ParadaRepository(sessao_a)
        repositorio_b = ParadaRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.get.assert_awaited_once_with(Parada, uma.id)
        sessao_b.get.assert_awaited_once_with(Parada, outra.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
