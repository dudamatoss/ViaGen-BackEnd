import asyncio
import uuid
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos
from app.repositorios.viagem import ViagemRepository

registrar_modelos()


def _viagem(**alteracoes) -> Viagem:
    dados = {
        "id": uuid.uuid4(),
        "id_do_usuario": uuid.uuid4(),
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 5,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": date(2026, 11, 2),
        "faixa_de_orcamento": "nao_definido",
        "moeda": "BRL",
        "data_criacao": datetime(2026, 10, 21, tzinfo=timezone.utc),
        "data_atualizacao": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Viagem(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(viagens):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = viagens
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("viagens", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("viagens", {}, Exception(origem))


def _compilado(consulta):
    return consulta.compile(dialect=postgresql.dialect())


def _sql(consulta) -> str:
    return str(_compilado(consulta)).lower()


def test_buscar_por_id_devolve_a_viagem_ou_none():
    async def executar() -> None:
        viagem = _viagem()
        sessao = _sessao()
        sessao.get.return_value = viagem
        repositorio = ViagemRepository(sessao)

        assert await repositorio.buscar_por_id(viagem.id) is viagem
        sessao.get.assert_awaited_with(Viagem, viagem.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(viagem.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_do_usuario_filtra_pelo_proprietario():
    async def executar() -> None:
        dono = uuid.uuid4()
        outro = uuid.uuid4()
        viagem = _viagem(id_do_usuario=dono)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = ViagemRepository(sessao)

        assert await repositorio.buscar_do_usuario(viagem.id, outro) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert "id_do_usuario" in sql
        assert "join" not in sql
        assert viagem.id in valores
        assert outro in valores
        assert dono not in valores
        assert str(viagem.id) not in sql
        assert str(outro) not in sql
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(viagem)
        assert await repositorio.buscar_do_usuario(viagem.id, dono) is viagem

    asyncio.run(executar())


def test_listar_so_devolve_viagens_do_usuario_com_pagina_e_ordem():
    async def executar() -> None:
        dono = uuid.uuid4()
        outro = uuid.uuid4()
        viagens = [_viagem(id_do_usuario=dono), _viagem(id_do_usuario=dono)]
        sessao = _sessao()
        sessao.execute.return_value = _lista(viagens)
        repositorio = ViagemRepository(sessao)

        assert await repositorio.listar(dono, limite=2, deslocamento=20) == viagens
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert "id_do_usuario" in sql
        assert "order by" in sql
        assert "data_criacao desc" in sql
        assert "viagens.id" in sql
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert dono in valores
        assert 2 in valores
        assert 20 in valores
        assert outro not in valores
        assert str(dono) not in sql
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_usuarios_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        dono = uuid.uuid4()
        outro = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = ViagemRepository(sessao)

        assert await repositorio.listar(dono, limite=10, deslocamento=0) == []
        primeira = sessao.execute.await_args.args[0]
        valores = set(_compilado(primeira).params.values())
        assert dono in valores
        assert outro not in valores

        assert await repositorio.listar(outro, limite=10, deslocamento=0) == []
        segunda = sessao.execute.await_args.args[0]
        valores = set(_compilado(segunda).params.values())
        assert outro in valores
        assert dono not in valores

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        dono = uuid.uuid4()
        sessao = _sessao()
        repositorio = ViagemRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (ViagemRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(dono, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(dono, limite=ViagemRepository.LIMITE_MAXIMO, deslocamento=0)
        consulta = sessao.execute.await_args.args[0]
        valores = set(_compilado(consulta).params.values())
        assert ViagemRepository.LIMITE_MAXIMO in valores

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        dono = uuid.uuid4()
        outro = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = ViagemRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_do_usuario" not in _sql(consulta)

        assert await repositorio.pertence_ao_usuario(identificador, dono) is True
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        valores = set(_compilado(consulta).params.values())
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_do_usuario" in sql
        assert identificador in valores
        assert dono in valores
        assert outro not in valores
        assert str(dono) not in sql

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_ao_usuario(identificador, outro) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_envia_o_pendente_sem_commit():
    async def executar() -> None:
        viagem = _viagem(faixa_de_orcamento="ate_3000", moeda="BRL")
        sessao = _sessao()
        repositorio = ViagemRepository(sessao)

        assert await repositorio.adicionar(viagem) is viagem
        sessao.add.assert_called_once_with(viagem)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert viagem.faixa_de_orcamento == "ate_3000"
        assert viagem.moeda == "BRL"

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, tzinfo=timezone.utc)
        viagem = _viagem(data_atualizacao=momento)
        sessao = _sessao()
        repositorio = ViagemRepository(sessao)
        viagem.local_de_partida = "Recife"
        viagem.quantidade_de_dias = 7

        assert await repositorio.atualizar(viagem) is viagem
        assert viagem.local_de_partida == "Recife"
        assert viagem.quantidade_de_dias == 7
        assert viagem.data_atualizacao == momento
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_quem_existe_e_devolve_none_se_faltar():
    async def executar() -> None:
        viagem = _viagem()
        sessao = _sessao()
        sessao.get.return_value = viagem
        repositorio = ViagemRepository(sessao)

        assert await repositorio.excluir(viagem.id) is viagem
        sessao.delete.assert_awaited_once_with(viagem)
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(viagem.id) is None

    asyncio.run(executar())


def test_viagem_inexistente_e_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        dono = uuid.uuid4()
        sessao = _sessao()
        sessao.get.return_value = None
        sessao.execute.return_value = _resultado(None)
        repositorio = ViagemRepository(sessao)

        assert await repositorio.buscar_por_id(identificador) is None
        assert await repositorio.buscar_do_usuario(identificador, dono) is None
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_ao_usuario(identificador, dono) is False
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
        repositorio = ViagemRepository(sessao)

        with pytest.raises(OperationalError):
            await repositorio.buscar_por_id(identificador)

        sessao.get.side_effect = None
        sessao.execute.side_effect = _infraestrutura("conexao")
        with pytest.raises(OperationalError):
            await repositorio.existe(identificador)
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_restricao_no_flush_nao_e_ocultada():
    async def executar() -> None:
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("viagens_id_do_usuario_fkey")
        repositorio = ViagemRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_viagem())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cada_repositorio_usa_somente_a_sessao_recebida():
    async def executar() -> None:
        uma = _viagem()
        outra = _viagem()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = ViagemRepository(sessao_a)
        repositorio_b = ViagemRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.get.assert_awaited_once_with(Viagem, uma.id)
        sessao_b.get.assert_awaited_once_with(Viagem, outra.id)
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
