import asyncio
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos
from app.repositorios.trajeto import TrajetoRepository

registrar_modelos()


def _trajeto(**alteracoes) -> Trajeto:
    dados = {
        "id": uuid.uuid4(),
        "id_saida": uuid.uuid4(),
        "id_chegada": uuid.uuid4(),
        "transporte": None,
        "distancia_em_metros": None,
        "tempo_em_segundos": None,
        "servico": "rotas_do_google",
        "data_calculo": None,
    }
    dados.update(alteracoes)
    return Trajeto(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(trajetos):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = trajetos
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("trajetos", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("trajetos", {}, Exception(origem))


def _compilado(consulta):
    return consulta.compile(dialect=postgresql.dialect())


def _sql(consulta) -> str:
    return str(_compilado(consulta)).lower()


def _filtro(consulta) -> str:
    return _sql(consulta).split("where", 1)[1].split("order by", 1)[0]


def _valores_de(consulta, coluna: str) -> list:
    return [
        valor
        for nome, valor in _compilado(consulta).params.items()
        if coluna in nome
    ]


def test_buscar_por_id_devolve_o_trajeto_ou_none():
    async def executar() -> None:
        trajeto = _trajeto()
        sessao = _sessao()
        sessao.get.return_value = trajeto
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.buscar_por_id(trajeto.id) is trajeto
        sessao.get.assert_awaited_with(Trajeto, trajeto.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(trajeto.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_listar_por_saida_filtra_so_a_origem():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        trajeto = _trajeto(id_saida=saida, id_chegada=chegada)
        sessao = _sessao()
        sessao.execute.return_value = _lista([trajeto])
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.listar_por_saida(saida) == [trajeto]
        consulta = sessao.execute.await_args.args[0]
        filtro = _filtro(consulta)
        assert "id_saida" in filtro
        assert "id_chegada" not in filtro
        assert "join" not in _sql(consulta)
        assert "paradas" not in _sql(consulta)
        assert _valores_de(consulta, "id_saida") == [saida]
        assert _valores_de(consulta, "id_chegada") == []
        assert chegada not in _compilado(consulta).params.values()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listar_por_chegada_filtra_so_o_destino():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        trajeto = _trajeto(id_saida=saida, id_chegada=chegada)
        sessao = _sessao()
        sessao.execute.return_value = _lista([trajeto])
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.listar_por_chegada(chegada) == [trajeto]
        consulta = sessao.execute.await_args.args[0]
        filtro = _filtro(consulta)
        assert "id_chegada" in filtro
        assert "id_saida" not in filtro
        assert _valores_de(consulta, "id_chegada") == [chegada]
        assert _valores_de(consulta, "id_saida") == []
        assert saida not in _compilado(consulta).params.values()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_pelas_paradas_nao_troca_origem_e_chegada():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        trajeto = _trajeto(id_saida=saida, id_chegada=chegada)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.buscar_pelas_paradas(trajeto.id, chegada, saida) is None
        consulta = sessao.execute.await_args.args[0]
        assert _valores_de(consulta, "id_saida") == [chegada]
        assert _valores_de(consulta, "id_chegada") == [saida]
        assert trajeto.id in _compilado(consulta).params.values()

        sessao.execute.return_value = _resultado(trajeto)
        encontrado = await repositorio.buscar_pelas_paradas(trajeto.id, saida, chegada)
        assert encontrado is trajeto
        consulta = sessao.execute.await_args.args[0]
        assert _valores_de(consulta, "id_saida") == [saida]
        assert _valores_de(consulta, "id_chegada") == [chegada]
        assert "join" not in _sql(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_sem_trajetos_devolve_lista_vazia():
    async def executar() -> None:
        parada = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.listar_por_saida(parada) == []
        assert _valores_de(sessao.execute.await_args.args[0], "id_saida") == [parada]

        assert await repositorio.listar_por_chegada(parada) == []
        assert _valores_de(sessao.execute.await_args.args[0], "id_chegada") == [parada]
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_existe_nao_carrega_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        sql = _sql(consulta)
        assert "id_saida" not in sql
        assert "id_chegada" not in sql

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_grava_as_duas_pontas_sem_calcular():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        trajeto = _trajeto(
            id_saida=saida,
            id_chegada=chegada,
            transporte="a_pe",
            distancia_em_metros=850,
            tempo_em_segundos=600,
            servico="rotas_do_google",
        )
        sessao = _sessao()
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.adicionar(trajeto) is trajeto
        sessao.add.assert_called_once_with(trajeto)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert trajeto.id_saida == saida
        assert trajeto.id_chegada == chegada
        assert trajeto.distancia_em_metros == 850
        assert trajeto.tempo_em_segundos == 600
        assert trajeto.transporte == "a_pe"

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        trajeto = _trajeto(id_saida=saida, id_chegada=chegada, distancia_em_metros=None)
        sessao = _sessao()
        repositorio = TrajetoRepository(sessao)
        trajeto.distancia_em_metros = 1200
        trajeto.tempo_em_segundos = 900
        trajeto.transporte = "carro"

        assert await repositorio.atualizar(trajeto) is trajeto
        assert trajeto.id_saida == saida
        assert trajeto.id_chegada == chegada
        assert trajeto.distancia_em_metros == 1200
        assert trajeto.tempo_em_segundos == 900
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_o_trajeto():
    async def executar() -> None:
        trajeto = _trajeto()
        sessao = _sessao()
        sessao.get.return_value = trajeto
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.excluir(trajeto.id) is trajeto
        sessao.delete.assert_awaited_once_with(trajeto)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(trajeto.id) is None

    asyncio.run(executar())


def test_saida_ou_chegada_repetida_deixa_a_unicidade_subir():
    async def executar() -> None:
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        sessao = _sessao()
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.adicionar(_trajeto(id_saida=saida, id_chegada=chegada)) is not None
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_saida_do_trajeto")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_trajeto(id_saida=saida))

        sessao.flush.side_effect = _restricao("indice_unico_chegada_do_trajeto")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_trajeto(id_chegada=chegada))
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_origem_igual_a_chegada_nao_e_reescrita_nem_ocultada():
    async def executar() -> None:
        parada = uuid.uuid4()
        trajeto = _trajeto(id_saida=parada, id_chegada=parada)
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("trajetos_pontas_diferentes")
        repositorio = TrajetoRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(trajeto)
        assert trajeto.id_saida == parada
        assert trajeto.id_chegada == parada
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_trajeto_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        saida = uuid.uuid4()
        chegada = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = TrajetoRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_pelas_paradas(identificador, saida, chegada) is None
        assert await repositorio.existe(identificador) is False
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
        repositorio = TrajetoRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.listar_por_saida(uuid.uuid4())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        um = _trajeto()
        outro = _trajeto()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = um
        sessao_b.get.return_value = outro

        repositorio_a = TrajetoRepository(sessao_a)
        repositorio_b = TrajetoRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(um.id) is um
        assert await repositorio_b.buscar_por_id(outro.id) is outro
        sessao_a.get.assert_awaited_once_with(Trajeto, um.id)
        sessao_b.get.assert_awaited_once_with(Trajeto, outro.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
