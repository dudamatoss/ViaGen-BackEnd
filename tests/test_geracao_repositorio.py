import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.geracao import Geracao
from app.persistencia import registrar_modelos
from app.repositorios.geracao import GeracaoRepository

registrar_modelos()


def _geracao(**alteracoes) -> Geracao:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "origem": "planejamento_inicial",
        "id_mensagem": None,
        "status_geracao": "pendente",
        "id_proposta_gerada": None,
        "codigo_erro": None,
        "data_pedido": datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
        "data_inicio": None,
        "data_fim": None,
    }
    dados.update(alteracoes)
    return Geracao(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(geracoes):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = geracoes
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("geracoes", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("geracoes", {}, Exception(origem))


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


def test_buscar_por_id_devolve_a_geracao_ou_none():
    async def executar() -> None:
        geracao = _geracao()
        sessao = _sessao()
        sessao.get.return_value = geracao
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.buscar_por_id(geracao.id) is geracao
        sessao.get.assert_awaited_with(Geracao, geracao.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(geracao.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_listar_isola_a_viagem_e_ordena_por_data_pedido():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        geracoes = [
            _geracao(
                id_da_viagem=viagem,
                data_pedido=datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
            ),
            _geracao(
                id_da_viagem=viagem,
                origem="ajuste_do_assistente",
                data_pedido=datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc),
            ),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(geracoes)
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.listar(viagem, limite=2, deslocamento=20) == geracoes
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        assert "id_da_viagem" in sql
        assert "data_pedido desc" in ordem
        assert "geracoes.id" in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "propostas" not in sql
        assert "mensagens" not in sql
        assert "chamadas_ia" not in sql
        assert viagem in _valores(consulta)
        assert 2 in _valores(consulta)
        assert 20 in _valores(consulta)
        assert outra not in _valores(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_viagem_sem_geracoes_devolve_lista_vazia():
    async def executar() -> None:
        viagem = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.listar(viagem, limite=10, deslocamento=0) == []
        assert viagem in _valores(sessao.execute.await_args.args[0])
        assert "id_da_viagem" in _sql(sessao.execute.await_args.args[0])
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_viagens_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = GeracaoRepository(sessao)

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
        repositorio = GeracaoRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (GeracaoRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(viagem, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(viagem, limite=GeracaoRepository.LIMITE_MAXIMO, deslocamento=0)
        assert GeracaoRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_buscar_por_proposta_filtra_a_proposta_gerada():
    async def executar() -> None:
        proposta = uuid.uuid4()
        outra = uuid.uuid4()
        geracao = _geracao(id_proposta_gerada=proposta, status_geracao="concluida")
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.buscar_por_proposta(outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_proposta_gerada" in sql
        assert "join" not in sql
        assert "propostas" not in sql
        assert outra in _valores(consulta)
        assert proposta not in _valores(consulta)
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(geracao)
        assert await repositorio.buscar_por_proposta(proposta) is geracao

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        viagem = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" not in _sql(consulta)

        assert await repositorio.pertence_a_viagem(identificador, viagem) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_viagem" in _sql(consulta)
        assert viagem in _valores(consulta)
        assert outra not in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_viagem(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_preserva_geracao_com_e_sem_proposta():
    async def executar() -> None:
        proposta = uuid.uuid4()
        mensagem = uuid.uuid4()
        sem_proposta = _geracao(id_proposta_gerada=None, id_mensagem=None)
        com_proposta = _geracao(
            origem="ajuste_do_assistente",
            status_geracao="concluida",
            id_proposta_gerada=proposta,
            id_mensagem=mensagem,
        )
        sessao = _sessao()
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.adicionar(sem_proposta) is sem_proposta
        assert await repositorio.adicionar(com_proposta) is com_proposta
        assert [chamada.args[0] for chamada in sessao.add.call_args_list] == [
            sem_proposta,
            com_proposta,
        ]
        assert sem_proposta.id_proposta_gerada is None
        assert sem_proposta.id_mensagem is None
        assert com_proposta.id_proposta_gerada == proposta
        assert com_proposta.id_mensagem == mensagem
        assert com_proposta.origem == "ajuste_do_assistente"
        assert com_proposta.status_geracao == "concluida"
        sessao.execute.assert_not_called()
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
        geracao = _geracao(data_pedido=momento, status_geracao="pendente")
        sessao = _sessao()
        repositorio = GeracaoRepository(sessao)
        geracao.status_geracao = "em_andamento"
        geracao.codigo_erro = None

        assert await repositorio.atualizar(geracao) is geracao
        assert geracao.status_geracao == "em_andamento"
        assert geracao.data_pedido == momento
        assert geracao.id_proposta_gerada is None
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_geracao():
    async def executar() -> None:
        geracao = _geracao(id_proposta_gerada=uuid.uuid4())
        sessao = _sessao()
        sessao.get.return_value = geracao
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.excluir(geracao.id) is geracao
        sessao.delete.assert_awaited_once_with(geracao)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(geracao.id) is None

    asyncio.run(executar())


def test_proposta_repetida_deixa_a_unicidade_subir():
    async def executar() -> None:
        proposta = uuid.uuid4()
        sessao = _sessao()
        repositorio = GeracaoRepository(sessao)
        primeira = _geracao(id_proposta_gerada=proposta, status_geracao="concluida")

        assert await repositorio.adicionar(primeira) is primeira
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unica_proposta_gerada")
        segunda = _geracao(id_proposta_gerada=proposta, status_geracao="concluida")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(segunda)
        assert segunda.id_proposta_gerada == proposta
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_duas_geracoes_sem_proposta_nao_disparam_consulta_previa():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = GeracaoRepository(sessao)

        assert await repositorio.adicionar(_geracao(id_proposta_gerada=None)) is not None
        assert await repositorio.adicionar(_geracao(id_proposta_gerada=None)) is not None
        sessao.execute.assert_not_called()
        assert sessao.flush.await_count == 2
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_chaves_estrangeiras_sobem_no_flush():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = GeracaoRepository(sessao)
        sessao.flush.side_effect = _restricao("geracoes_id_da_viagem_fkey")

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_geracao())

        sessao.flush.side_effect = _restricao("geracoes_id_proposta_gerada_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_geracao(id_proposta_gerada=uuid.uuid4()))

        sessao.flush.side_effect = _restricao("geracoes_id_mensagem_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_geracao(id_mensagem=uuid.uuid4()))
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = GeracaoRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.buscar_por_proposta(uuid.uuid4())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        uma = _geracao()
        outra = _geracao()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = GeracaoRepository(sessao_a)
        repositorio_b = GeracaoRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
