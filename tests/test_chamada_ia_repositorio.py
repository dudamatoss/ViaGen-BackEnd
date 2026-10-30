import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.chamada_ia import ChamadaIA
from app.persistencia import registrar_modelos
from app.repositorios.chamada_ia import ChamadaIARepository

registrar_modelos()


def _chamada(**alteracoes) -> ChamadaIA:
    dados = {
        "id": uuid.uuid4(),
        "id_geracao": uuid.uuid4(),
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "modelo-de-teste",
        "esforco": None,
        "modo_de_raciocinio": None,
        "motivo": "gerar_roteiro",
        "resultado": "concluida",
        "texto_enviado_para_ia": None,
        "texto_reusado": None,
        "texto_resposta": None,
        "custo_dolar": None,
        "codigo_erro": None,
        "data_inicio": datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
        "data_fim": None,
    }
    dados.update(alteracoes)
    return ChamadaIA(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(chamadas):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = chamadas
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("chamadas_ia", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("chamadas_ia", {}, Exception(origem))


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


def test_chamada_nao_guarda_aviso_nem_texto_integral():
    colunas = set(ChamadaIA.__table__.c.keys())

    assert "id_chamada" not in colunas
    assert "id_aviso" not in colunas
    assert "prompt" not in colunas
    assert "resposta" not in colunas
    assert ChamadaIA.avisos.property.passive_deletes is True
    assert isinstance(ChamadaIA.__table__.c.custo_dolar.type.precision, int)
    assert ChamadaIA.__table__.c.custo_dolar.type.scale == 6


def test_buscar_por_id_devolve_a_chamada_ou_none():
    async def executar() -> None:
        chamada = _chamada()
        sessao = _sessao()
        sessao.get.return_value = chamada
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.buscar_por_id(chamada.id) is chamada
        sessao.get.assert_awaited_with(ChamadaIA, chamada.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(chamada.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_geracao_filtra_pela_geracao():
    async def executar() -> None:
        geracao = uuid.uuid4()
        outra = uuid.uuid4()
        chamada = _chamada(id_geracao=geracao)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.buscar_da_geracao(chamada.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_geracao" in sql
        assert "join" not in sql
        assert "avisos_roteiro" not in sql
        assert chamada.id in _valores(consulta)
        assert outra in _valores(consulta)
        assert geracao not in _valores(consulta)
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(chamada)
        assert await repositorio.buscar_da_geracao(chamada.id, geracao) is chamada

    asyncio.run(executar())


def test_listar_ordena_por_data_inicio_e_isola_a_geracao():
    async def executar() -> None:
        geracao = uuid.uuid4()
        outra = uuid.uuid4()
        chamadas = [
            _chamada(
                id_geracao=geracao,
                ordem_da_chamada=1,
                data_inicio=datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
            ),
            _chamada(
                id_geracao=geracao,
                ordem_da_chamada=2,
                data_inicio=datetime(2026, 10, 21, 12, 1, tzinfo=timezone.utc),
                motivo="corrigir_roteiro",
            ),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(chamadas)
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.listar(geracao, limite=2, deslocamento=20) == chamadas
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        assert "id_geracao" in sql
        assert ordem.index("data_inicio") < ordem.index("ordem_da_chamada")
        assert "desc" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "avisos_roteiro" not in sql
        assert geracao in _valores(consulta)
        assert 2 in _valores(consulta)
        assert 20 in _valores(consulta)
        assert outra not in _valores(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_geracao_sem_chamadas_devolve_lista_vazia():
    async def executar() -> None:
        geracao = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.listar(geracao, limite=10, deslocamento=0) == []
        assert geracao in _valores(sessao.execute.await_args.args[0])
        assert "id_geracao" in _sql(sessao.execute.await_args.args[0])
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_geracoes_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        geracao = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.listar(geracao, limite=10, deslocamento=0) == []
        assert geracao in _valores(sessao.execute.await_args.args[0])
        assert outra not in _valores(sessao.execute.await_args.args[0])

        assert await repositorio.listar(outra, limite=10, deslocamento=0) == []
        assert outra in _valores(sessao.execute.await_args.args[0])
        assert geracao not in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        geracao = uuid.uuid4()
        sessao = _sessao()
        repositorio = ChamadaIARepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (ChamadaIARepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(geracao, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(geracao, limite=ChamadaIARepository.LIMITE_MAXIMO, deslocamento=0)
        assert ChamadaIARepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        geracao = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_geracao" not in _sql(consulta)

        assert await repositorio.pertence_a_geracao(identificador, geracao) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_geracao" in _sql(consulta)
        assert geracao in _valores(consulta)
        assert outra not in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_geracao(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_preserva_numeros_e_metadados():
    async def executar() -> None:
        custo = Decimal("0.012345")
        chamada = _chamada(
            motivo="extrair_dados",
            resultado="falhou",
            texto_enviado_para_ia=1200,
            texto_reusado=300,
            texto_resposta=80,
            custo_dolar=custo,
            esforco="baixo",
            modo_de_raciocinio="nenhum",
            codigo_erro="limite",
        )
        sessao = _sessao()
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.adicionar(chamada) is chamada
        sessao.add.assert_called_once_with(chamada)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert chamada.custo_dolar == custo
        assert chamada.texto_enviado_para_ia == 1200
        assert chamada.texto_reusado == 300
        assert chamada.texto_resposta == 80
        assert chamada.motivo == "extrair_dados"
        assert chamada.resultado == "falhou"
        assert chamada.esforco == "baixo"
        assert chamada.codigo_erro == "limite"

    asyncio.run(executar())


def test_atualizar_nao_recalcula_custo_nem_contagens():
    async def executar() -> None:
        inicio = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
        chamada = _chamada(
            data_inicio=inicio,
            custo_dolar=Decimal("1.000000"),
            texto_enviado_para_ia=10,
            texto_resposta=20,
        )
        sessao = _sessao()
        repositorio = ChamadaIARepository(sessao)
        chamada.resultado = "recusada"

        assert await repositorio.atualizar(chamada) is chamada
        assert chamada.resultado == "recusada"
        assert chamada.custo_dolar == Decimal("1.000000")
        assert chamada.texto_enviado_para_ia == 10
        assert chamada.texto_resposta == 20
        assert chamada.data_inicio == inicio
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_chamada():
    async def executar() -> None:
        chamada = _chamada()
        sessao = _sessao()
        sessao.get.return_value = chamada
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.excluir(chamada.id) is chamada
        sessao.delete.assert_awaited_once_with(chamada)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(chamada.id) is None

    asyncio.run(executar())


def test_ordem_repetida_e_geracao_inexistente_sobem_no_flush():
    async def executar() -> None:
        geracao = uuid.uuid4()
        sessao = _sessao()
        repositorio = ChamadaIARepository(sessao)

        assert await repositorio.adicionar(_chamada(id_geracao=geracao, ordem_da_chamada=1))
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_ordem_da_chamada")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_chamada(id_geracao=geracao, ordem_da_chamada=1))

        sessao.flush.side_effect = _restricao("chamadas_ia_id_geracao_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_chamada())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_custo_negativo_nao_e_reescrito():
    async def executar() -> None:
        chamada = _chamada(custo_dolar=Decimal("-0.010000"))
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("chamadas_custo")
        repositorio = ChamadaIARepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(chamada)
        assert chamada.custo_dolar == Decimal("-0.010000")
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = ChamadaIARepository(sessao)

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
        uma = _chamada()
        outra = _chamada()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = ChamadaIARepository(sessao_a)
        repositorio_b = ChamadaIARepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
