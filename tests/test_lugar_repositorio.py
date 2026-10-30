import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.lugar import Lugar
from app.persistencia import registrar_modelos
from app.repositorios.lugar import LugarRepository

registrar_modelos()


def _lugar(**alteracoes) -> Lugar:
    dados = {
        "id": uuid.uuid4(),
        "id_google": "ChIJ-teste",
        "nome_do_lugar": "Marco Zero",
        "endereco_completo": None,
        "cidade": "Recife",
        "pais": "Brasil",
        "sigla_do_pais": "BR",
        "latitude": None,
        "longitude": None,
        "tipo_busca": "busca_de_texto_no_google",
        "data_consulta": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Lugar(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(lugares):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = lugares
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("lugares", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("lugares", {}, Exception(origem))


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


def test_buscar_por_id_devolve_o_lugar_ou_none():
    async def executar() -> None:
        lugar = _lugar()
        sessao = _sessao()
        sessao.get.return_value = lugar
        repositorio = LugarRepository(sessao)

        assert await repositorio.buscar_por_id(lugar.id) is lugar
        sessao.get.assert_awaited_with(Lugar, lugar.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(lugar.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_id_google_usa_o_valor_exato():
    async def executar() -> None:
        lugar = _lugar(id_google="ChIJ-AbC")
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = LugarRepository(sessao)

        assert await repositorio.buscar_por_id_google("ChIJ-AbC") is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_google" in sql
        assert "lower" not in sql
        assert "join" not in sql
        assert "destinos" not in sql
        assert "paradas" not in sql
        assert "ChIJ-AbC" in _valores(consulta)
        assert "chij-abc" not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(lugar)
        assert await repositorio.buscar_por_id_google("ChIJ-AbC") is lugar

    asyncio.run(executar())


def test_listar_aplica_limite_deslocamento_e_ordem_estavel():
    async def executar() -> None:
        lugares = [_lugar(), _lugar(id_google="ChIJ-outro")]
        sessao = _sessao()
        sessao.execute.return_value = _lista(lugares)
        repositorio = LugarRepository(sessao)

        assert await repositorio.listar(limite=2, deslocamento=20) == lugares
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        valores = _valores(consulta)
        assert "data_consulta" in ordem
        assert "lugares.id" in ordem
        assert "desc" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "destinos" not in sql
        assert "paradas" not in sql
        assert 2 in valores
        assert 20 in valores
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_catalogo_vazio_devolve_lista_vazia():
    async def executar() -> None:
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = LugarRepository(sessao)

        assert await repositorio.listar(limite=10, deslocamento=0) == []
        assert "lugares" in _sql(sessao.execute.await_args.args[0])
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = LugarRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (LugarRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(limite=LugarRepository.LIMITE_MAXIMO, deslocamento=0)
        assert LugarRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_existe_e_existe_id_google_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = LugarRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_google" not in _sql(consulta)

        assert await repositorio.existe_id_google("ChIJ-AbC") is True
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_google" in sql
        assert "lower" not in sql
        assert "ChIJ-AbC" in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.existe_id_google("ChIJ-ausente") is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_grava_o_lugar_sem_filhos():
    async def executar() -> None:
        lugar = _lugar(
            tipo_busca="geocodificacao",
            latitude=Decimal("-8.063169"),
            longitude=Decimal("-34.871139"),
            sigla_do_pais="BR",
        )
        sessao = _sessao()
        repositorio = LugarRepository(sessao)

        assert await repositorio.adicionar(lugar) is lugar
        sessao.add.assert_called_once_with(lugar)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert lugar.tipo_busca == "geocodificacao"
        assert lugar.latitude == Decimal("-8.063169")
        assert lugar.longitude == Decimal("-34.871139")
        assert lugar.sigla_do_pais == "BR"

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, tzinfo=timezone.utc)
        lugar = _lugar(data_consulta=momento, nome_do_lugar="Marco Zero")
        sessao = _sessao()
        repositorio = LugarRepository(sessao)
        lugar.nome_do_lugar = "Marco Zero do Recife"
        lugar.endereco_completo = "Praça Rio Branco"

        assert await repositorio.atualizar(lugar) is lugar
        assert lugar.nome_do_lugar == "Marco Zero do Recife"
        assert lugar.endereco_completo == "Praça Rio Branco"
        assert lugar.data_consulta == momento
        assert lugar.tipo_busca == "busca_de_texto_no_google"
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.delete.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_o_lugar():
    async def executar() -> None:
        lugar = _lugar()
        sessao = _sessao()
        sessao.get.return_value = lugar
        repositorio = LugarRepository(sessao)

        assert await repositorio.excluir(lugar.id) is lugar
        sessao.delete.assert_awaited_once_with(lugar)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(lugar.id) is None

    asyncio.run(executar())


def test_id_google_repetido_deixa_a_unicidade_subir():
    async def executar() -> None:
        sessao = _sessao()
        repositorio = LugarRepository(sessao)
        primeiro = _lugar(id_google="ChIJ-unico")

        assert await repositorio.adicionar(primeiro) is primeiro
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_id_google")
        repetido = _lugar(id_google="ChIJ-unico", nome_do_lugar="Outro nome")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(repetido)
        assert repetido.id_google == "ChIJ-unico"
        assert sessao.add.call_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_restricao_de_tipo_ou_de_referencia_nao_e_ocultada():
    async def executar() -> None:
        lugar = _lugar(tipo_busca="Busca de texto")
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("lugares_tipo_busca")
        repositorio = LugarRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(lugar)
        assert lugar.tipo_busca == "Busca de texto"

        sessao.flush.side_effect = None
        sessao.get.return_value = _lugar()
        sessao.flush.side_effect = _restricao("paradas_id_lugar_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.excluir(uuid.uuid4())
        sessao.delete.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_lugar_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = LugarRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_por_id_google("ChIJ-ausente") is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.existe_id_google("ChIJ-ausente") is False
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
        repositorio = LugarRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id_google("ChIJ-teste")
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        um = _lugar()
        outro = _lugar(id_google="ChIJ-outro")
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = um
        sessao_b.get.return_value = outro

        repositorio_a = LugarRepository(sessao_a)
        repositorio_b = LugarRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(um.id) is um
        assert await repositorio_b.buscar_por_id(outro.id) is outro
        sessao_a.get.assert_awaited_once_with(Lugar, um.id)
        sessao_b.get.assert_awaited_once_with(Lugar, outro.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
