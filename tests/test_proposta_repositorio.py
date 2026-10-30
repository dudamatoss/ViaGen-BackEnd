import asyncio
import uuid
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.proposta import Proposta
from app.persistencia import registrar_modelos
from app.repositorios.proposta import PropostaRepository

registrar_modelos()


def _proposta(**alteracoes) -> Proposta:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "numero_da_proposta": 1,
        "status_exibicao": "rascunho",
        "atual": False,
        "data_inicio": date(2026, 11, 2),
        "quantidade_de_dias": 5,
        "data_criacao": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Proposta(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(propostas):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = propostas
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("propostas", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("propostas", {}, Exception(origem))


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


def test_buscar_por_id_devolve_a_proposta_ou_none():
    async def executar() -> None:
        proposta = _proposta()
        sessao = _sessao()
        sessao.get.return_value = proposta
        repositorio = PropostaRepository(sessao)

        assert await repositorio.buscar_por_id(proposta.id) is proposta
        sessao.get.assert_awaited_with(Proposta, proposta.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(proposta.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_viagem_filtra_pela_viagem():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        proposta = _proposta(id_da_viagem=viagem)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = PropostaRepository(sessao)

        assert await repositorio.buscar_da_viagem(proposta.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = _valores(consulta)
        assert "id_da_viagem" in sql
        assert "join" not in sql
        assert proposta.id in valores
        assert outra in valores
        assert viagem not in valores
        assert str(proposta.id) not in sql
        assert str(outra) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(proposta)
        assert await repositorio.buscar_da_viagem(proposta.id, viagem) is proposta

    asyncio.run(executar())


def test_listar_devolve_as_versoes_da_viagem_com_pagina_e_ordem():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        propostas = [
            _proposta(id_da_viagem=viagem, numero_da_proposta=1),
            _proposta(id_da_viagem=viagem, numero_da_proposta=2, status_exibicao="bloqueado"),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(propostas)
        repositorio = PropostaRepository(sessao)

        assert await repositorio.listar(viagem, limite=2, deslocamento=20) == propostas
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        valores = _valores(consulta)
        assert "id_da_viagem" in sql
        assert "numero_da_proposta" in ordem
        assert "propostas.id" in ordem
        assert "desc" not in ordem
        assert "data_criacao" not in ordem
        assert "atual" not in sql.split("where", 1)[1].split("order by", 1)[0]
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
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
        repositorio = PropostaRepository(sessao)

        assert await repositorio.listar(viagem, limite=10, deslocamento=0) == []
        assert viagem in _valores(sessao.execute.await_args.args[0])
        assert outra not in _valores(sessao.execute.await_args.args[0])

        assert await repositorio.listar(outra, limite=10, deslocamento=0) == []
        assert outra in _valores(sessao.execute.await_args.args[0])
        assert viagem not in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = PropostaRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (PropostaRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(viagem, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(viagem, limite=PropostaRepository.LIMITE_MAXIMO, deslocamento=0)
        assert PropostaRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_buscar_atual_exige_viagem_atual_e_status_visivel():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        proposta = _proposta(
            id_da_viagem=viagem,
            status_exibicao="aprovado",
            atual=True,
        )
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = PropostaRepository(sessao)

        assert await repositorio.buscar_atual(outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = _valores(consulta)
        assert "id_da_viagem" in sql
        assert "atual is true" in sql
        assert "status_exibicao" in sql
        assert "aprovado" in valores
        assert "aprovado_com_ressalvas" in valores
        assert "rascunho" not in valores
        assert "bloqueado" not in valores
        assert outra in valores
        assert viagem not in valores
        assert "join" not in sql
        assert str(outra) not in sql

        sessao.execute.return_value = _resultado(proposta)
        assert await repositorio.buscar_atual(viagem) is proposta
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_pertence_nao_carrega_a_linha_inteira():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = PropostaRepository(sessao)

        assert await repositorio.pertence_a_viagem(identificador, viagem) is True
        consulta = sessao.execute.await_args.args[0]
        valores = _valores(consulta)
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" in _sql(consulta)
        assert identificador in valores
        assert viagem in valores
        assert outra not in valores

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.pertence_a_viagem(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_preserva_status_e_nao_grava_a_transacao():
    async def executar() -> None:
        proposta = _proposta(status_exibicao="aprovado_com_ressalvas", atual=True)
        sessao = _sessao()
        repositorio = PropostaRepository(sessao)

        assert await repositorio.adicionar(proposta) is proposta
        sessao.add.assert_called_once_with(proposta)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert proposta.status_exibicao == "aprovado_com_ressalvas"
        assert proposta.atual is True

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        proposta = _proposta(status_exibicao="rascunho", atual=False, numero_da_proposta=1)
        sessao = _sessao()
        repositorio = PropostaRepository(sessao)
        proposta.quantidade_de_dias = 8
        proposta.status_exibicao = "bloqueado"

        assert await repositorio.atualizar(proposta) is proposta
        assert proposta.quantidade_de_dias == 8
        assert proposta.status_exibicao == "bloqueado"
        assert proposta.atual is False
        sessao.add.assert_not_called()
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_proposta():
    async def executar() -> None:
        proposta = _proposta()
        sessao = _sessao()
        sessao.get.return_value = proposta
        repositorio = PropostaRepository(sessao)

        assert await repositorio.excluir(proposta.id) is proposta
        sessao.delete.assert_awaited_once_with(proposta)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(proposta.id) is None

    asyncio.run(executar())


def test_proposta_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        viagem = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = PropostaRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_da_viagem(identificador, viagem) is None
        assert await repositorio.buscar_atual(viagem) is None
        assert await repositorio.pertence_a_viagem(identificador, viagem) is False
        assert await repositorio.excluir(identificador) is None
        sessao.delete.assert_not_called()
        sessao.add.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_segunda_proposta_atual_deixa_o_indice_subir():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = PropostaRepository(sessao)
        primeira = _proposta(
            id_da_viagem=viagem,
            numero_da_proposta=1,
            status_exibicao="aprovado",
            atual=True,
        )

        assert await repositorio.adicionar(primeira) is primeira
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_uma_proposta_atual_por_viagem")
        segunda = _proposta(
            id_da_viagem=viagem,
            numero_da_proposta=2,
            status_exibicao="aprovado_com_ressalvas",
            atual=True,
        )
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(segunda)
        assert primeira.atual is True
        assert segunda.atual is True
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atual_sem_status_visivel_nao_e_reescrito_nem_ocultado():
    async def executar() -> None:
        proposta = _proposta(status_exibicao="rascunho", atual=True)
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("propostas_atual_so_se_aprovada")
        repositorio = PropostaRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(proposta)
        assert proposta.status_exibicao == "rascunho"
        assert proposta.atual is True
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_numero_repetido_e_viagem_inexistente_sobem_no_flush():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        repositorio = PropostaRepository(sessao)

        assert await repositorio.adicionar(_proposta(id_da_viagem=viagem)) is not None
        sessao.flush.side_effect = _restricao("indice_unico_numero_da_proposta")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_proposta(id_da_viagem=viagem, numero_da_proposta=1))

        sessao.flush.side_effect = _restricao("propostas_id_da_viagem_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_proposta())
        sessao.execute.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = PropostaRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.buscar_atual(uuid.uuid4())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        uma = _proposta()
        outra = _proposta()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = PropostaRepository(sessao_a)
        repositorio_b = PropostaRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.get.assert_awaited_once_with(Proposta, uma.id)
        sessao_b.get.assert_awaited_once_with(Proposta, outra.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
