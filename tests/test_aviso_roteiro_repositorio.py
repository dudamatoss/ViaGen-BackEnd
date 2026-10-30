import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.aviso_roteiro import AvisoRoteiro
from app.persistencia import registrar_modelos
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository

registrar_modelos()


def _aviso(**alteracoes) -> AvisoRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": uuid.uuid4(),
        "id_chamada": None,
        "id_parada": None,
        "conferencia": "formato",
        "decisao": "nao_mostrar",
        "problema": "forma",
        "mensagem": "o roteiro não passou na conferência",
        "data_criacao": datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return AvisoRoteiro(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(avisos):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = avisos
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("avisos_roteiro", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("avisos_roteiro", {}, Exception(origem))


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


def test_buscar_por_id_devolve_o_aviso_ou_none():
    async def executar() -> None:
        aviso = _aviso()
        sessao = _sessao()
        sessao.get.return_value = aviso
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.buscar_por_id(aviso.id) is aviso
        sessao.get.assert_awaited_with(AvisoRoteiro, aviso.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(aviso.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_proposta_filtra_pela_proposta():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        aviso = _aviso(id_proposta=proposta)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.buscar_da_proposta(aviso.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_proposta" in sql
        assert "join" not in sql
        assert "propostas" not in sql
        assert "chamadas_ia" not in sql
        assert aviso.id in _valores(consulta)
        assert outra in _valores(consulta)
        assert proposta not in _valores(consulta)
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(aviso)
        assert await repositorio.buscar_da_proposta(aviso.id, proposta) is aviso

    asyncio.run(executar())


def test_listar_ordena_por_data_criacao_e_isola_a_proposta():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        avisos = [
            _aviso(
                id_proposta=proposta,
                data_criacao=datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
            ),
            _aviso(
                id_proposta=proposta,
                conferencia="lugar",
                decisao="mostrar_com_aviso",
                data_criacao=datetime(2026, 10, 21, 12, 1, tzinfo=timezone.utc),
            ),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(avisos)
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.listar(proposta, limite=2, deslocamento=20) == avisos
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        assert "id_proposta" in sql
        assert "id_chamada" not in sql.split("order by", 1)[0].split("where", 1)[1]
        assert ordem.index("data_criacao") < ordem.index("avisos_roteiro.id")
        assert "desc" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "propostas" not in sql
        assert "chamadas_ia" not in sql
        assert "paradas" not in sql
        assert proposta in _valores(consulta)
        assert 2 in _valores(consulta)
        assert 20 in _valores(consulta)
        assert outra not in _valores(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_proposta_sem_avisos_devolve_lista_vazia():
    async def executar() -> None:
        proposta = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.listar(proposta, limite=10, deslocamento=0) == []
        assert proposta in _valores(sessao.execute.await_args.args[0])
        assert "id_proposta" in _sql(sessao.execute.await_args.args[0])
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_propostas_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = AvisoRoteiroRepository(sessao)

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
        repositorio = AvisoRoteiroRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (AvisoRoteiroRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(proposta, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(
            proposta,
            limite=AvisoRoteiroRepository.LIMITE_MAXIMO,
            deslocamento=0,
        )
        assert AvisoRoteiroRepository.LIMITE_MAXIMO in _valores(
            sessao.execute.await_args.args[0]
        )

    asyncio.run(executar())


def test_listar_da_chamada_filtra_proposta_e_chamada():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        chamada = uuid.uuid4()
        aviso = _aviso(id_proposta=proposta, id_chamada=chamada)
        sessao = _sessao()
        sessao.execute.return_value = _lista([aviso])
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.listar_da_chamada(
            proposta,
            chamada,
            limite=10,
            deslocamento=0,
        ) == [aviso]
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_proposta" in sql
        assert "id_chamada" in sql
        assert "join" not in sql
        assert "chamadas_ia" not in sql
        assert proposta in _valores(consulta)
        assert chamada in _valores(consulta)
        assert outra not in _valores(consulta)
        assert "data_criacao" in sql.split("order by", 1)[1]

        sessao.execute.return_value = _lista([])
        assert await repositorio.listar_da_chamada(
            outra,
            chamada,
            limite=10,
            deslocamento=0,
        ) == []
        consulta = sessao.execute.await_args.args[0]
        assert outra in _valores(consulta)
        assert proposta not in _valores(consulta)
        assert chamada in _valores(consulta)

        with pytest.raises(ValueError):
            await repositorio.listar_da_chamada(proposta, chamada, limite=0, deslocamento=0)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_proposta" not in _sql(consulta)

        assert await repositorio.pertence_a_proposta(identificador, proposta) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_proposta" in _sql(consulta)
        assert proposta in _valores(consulta)
        assert outra not in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_proposta(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_sem_chamada_preserva_codigos():
    async def executar() -> None:
        aviso = _aviso(
            id_chamada=None,
            id_parada=None,
            conferencia="coerencia_com_o_pedido",
            decisao="mostrar_com_aviso",
            problema="pedido",
            mensagem="o dia pede mais tempo",
        )
        sessao = _sessao()
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.adicionar(aviso) is aviso
        sessao.add.assert_called_once_with(aviso)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert aviso.id_chamada is None
        assert aviso.id_parada is None
        assert aviso.conferencia == "coerencia_com_o_pedido"
        assert aviso.decisao == "mostrar_com_aviso"
        assert aviso.problema == "pedido"
        assert aviso.mensagem == "o dia pede mais tempo"

    asyncio.run(executar())


def test_adicionar_com_chamada_nao_cria_outra_linha():
    async def executar() -> None:
        chamada = uuid.uuid4()
        parada = uuid.uuid4()
        aviso = _aviso(
            id_chamada=chamada,
            id_parada=parada,
            conferencia="trajeto",
            decisao="nao_mostrar",
        )
        sessao = _sessao()
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.adicionar(aviso) is aviso
        sessao.add.assert_called_once_with(aviso)
        sessao.execute.assert_not_called()
        assert aviso.id_chamada == chamada
        assert aviso.id_parada == parada
        assert aviso.conferencia == "trajeto"
        assert aviso.decisao == "nao_mostrar"
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_nao_mexe_na_data_nem_no_status_da_proposta():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
        aviso = _aviso(data_criacao=momento, decisao="nao_mostrar")
        sessao = _sessao()
        repositorio = AvisoRoteiroRepository(sessao)
        aviso.decisao = "mostrar_com_aviso"
        aviso.mensagem = "dá para mostrar com a ressalva"

        assert await repositorio.atualizar(aviso) is aviso
        assert aviso.decisao == "mostrar_com_aviso"
        assert aviso.mensagem == "dá para mostrar com a ressalva"
        assert aviso.data_criacao == momento
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_o_aviso():
    async def executar() -> None:
        aviso = _aviso(id_chamada=uuid.uuid4())
        sessao = _sessao()
        sessao.get.return_value = aviso
        repositorio = AvisoRoteiroRepository(sessao)

        assert await repositorio.excluir(aviso.id) is aviso
        sessao.delete.assert_awaited_once_with(aviso)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(aviso.id) is None

    asyncio.run(executar())


def test_codigos_e_chaves_invalidos_sobem_no_flush():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = AvisoRoteiroRepository(sessao)

        sessao.flush.side_effect = _restricao("avisos_conferencia")
        aviso = _aviso(conferencia="mapa")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(aviso)
        assert aviso.conferencia == "mapa"

        sessao.flush.side_effect = _restricao("avisos_decisao")
        aviso = _aviso(decisao="aprovado")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(aviso)
        assert aviso.decisao == "aprovado"

        sessao.flush.side_effect = _restricao("avisos_roteiro_id_proposta_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_aviso())

        sessao.flush.side_effect = _restricao("avisos_roteiro_id_chamada_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_aviso(id_chamada=uuid.uuid4()))
        sessao.execute.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = AvisoRoteiroRepository(sessao)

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
        um = _aviso()
        outro = _aviso()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = um
        sessao_b.get.return_value = outro

        repositorio_a = AvisoRoteiroRepository(sessao_a)
        repositorio_b = AvisoRoteiroRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(um.id) is um
        assert await repositorio_b.buscar_por_id(outro.id) is outro
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
