import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from app.modelos.mensagem import Mensagem
from app.persistencia import registrar_modelos
from app.repositorios.mensagem import MensagemRepository

registrar_modelos()


def _mensagem(**alteracoes) -> Mensagem:
    dados = {
        "id": uuid.uuid4(),
        "id_da_conversa": uuid.uuid4(),
        "ordem_da_mensagem": 1,
        "quem_escreveu": "usuario",
        "texto_da_mensagem": "Mensagem de teste",
        "data_envio": datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return Mensagem(**dados)


def _sessao() -> AsyncMock:
    sessao = AsyncMock()
    sessao.add = Mock()
    return sessao


def _resultado(valor):
    resultado = Mock()
    resultado.scalar_one_or_none.return_value = valor
    return resultado


def _lista(mensagens):
    resultado = Mock()
    resultado.scalars.return_value.all.return_value = mensagens
    return resultado


def _restricao(origem: str) -> IntegrityError:
    return IntegrityError("mensagens", {}, Exception(origem))


def _infraestrutura(origem: str) -> OperationalError:
    return OperationalError("mensagens", {}, Exception(origem))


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


def test_mensagem_nao_guarda_chave_de_geracao():
    colunas = set(Mensagem.__table__.c.keys())

    assert "id_geracao" not in colunas
    assert "id_mensagem" not in colunas
    assert Mensagem.geracoes.property.passive_deletes is True


def test_buscar_por_id_devolve_a_mensagem_ou_none():
    async def executar() -> None:
        mensagem = _mensagem()
        sessao = _sessao()
        sessao.get.return_value = mensagem
        repositorio = MensagemRepository(sessao)

        assert await repositorio.buscar_por_id(mensagem.id) is mensagem
        sessao.get.assert_awaited_with(Mensagem, mensagem.id)
        sessao.execute.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.buscar_por_id(mensagem.id) is None
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_da_conversa_filtra_pela_conversa():
    async def executar() -> None:
        conversa = uuid.uuid4()
        outra = uuid.uuid4()
        mensagem = _mensagem(id_da_conversa=conversa)
        sessao = _sessao()
        sessao.execute.return_value = _resultado(None)
        repositorio = MensagemRepository(sessao)

        assert await repositorio.buscar_da_conversa(mensagem.id, outra) is None
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        assert "id_da_conversa" in sql
        assert "join" not in sql
        assert "geracoes" not in sql
        assert mensagem.id in _valores(consulta)
        assert outra in _valores(consulta)
        assert conversa not in _valores(consulta)
        sessao.commit.assert_not_called()

        sessao.execute.return_value = _resultado(mensagem)
        assert await repositorio.buscar_da_conversa(mensagem.id, conversa) is mensagem

    asyncio.run(executar())


def test_listar_ordena_por_data_envio_e_isola_a_conversa():
    async def executar() -> None:
        conversa = uuid.uuid4()
        outra = uuid.uuid4()
        mensagens = [
            _mensagem(
                id_da_conversa=conversa,
                ordem_da_mensagem=1,
                data_envio=datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc),
                quem_escreveu="usuario",
            ),
            _mensagem(
                id_da_conversa=conversa,
                ordem_da_mensagem=2,
                data_envio=datetime(2026, 10, 21, 12, 1, tzinfo=timezone.utc),
                quem_escreveu="assistente",
            ),
        ]
        sessao = _sessao()
        sessao.execute.return_value = _lista(mensagens)
        repositorio = MensagemRepository(sessao)

        assert await repositorio.listar(conversa, limite=2, deslocamento=20) == mensagens
        consulta = sessao.execute.await_args.args[0]
        sql = _sql(consulta)
        ordem = sql.split("order by", 1)[1].split("limit", 1)[0]
        assert "id_da_conversa" in sql
        assert ordem.index("data_envio") < ordem.index("ordem_da_mensagem")
        assert "desc" not in ordem
        assert "limit" in sql
        assert "offset" in sql
        assert "join" not in sql
        assert "geracoes" not in sql
        assert conversa in _valores(consulta)
        assert 2 in _valores(consulta)
        assert 20 in _valores(consulta)
        assert outra not in _valores(consulta)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conversa_sem_mensagens_devolve_lista_vazia():
    async def executar() -> None:
        conversa = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = MensagemRepository(sessao)

        assert await repositorio.listar(conversa, limite=10, deslocamento=0) == []
        assert conversa in _valores(sessao.execute.await_args.args[0])
        assert "id_da_conversa" in _sql(sessao.execute.await_args.args[0])
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listagem_de_conversas_diferentes_nao_compartilha_filtro():
    async def executar() -> None:
        conversa = uuid.uuid4()
        outra = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _lista([])
        repositorio = MensagemRepository(sessao)

        assert await repositorio.listar(conversa, limite=10, deslocamento=0) == []
        assert conversa in _valores(sessao.execute.await_args.args[0])
        assert outra not in _valores(sessao.execute.await_args.args[0])

        assert await repositorio.listar(outra, limite=10, deslocamento=0) == []
        assert outra in _valores(sessao.execute.await_args.args[0])
        assert conversa not in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_listar_recusa_pagina_fora_do_limite():
    async def executar() -> None:
        conversa = uuid.uuid4()
        sessao = _sessao()
        repositorio = MensagemRepository(sessao)

        for limite, deslocamento in (
            (0, 0),
            (MensagemRepository.LIMITE_MAXIMO + 1, 0),
            (10, -1),
        ):
            with pytest.raises(ValueError):
                await repositorio.listar(conversa, limite=limite, deslocamento=deslocamento)
        sessao.execute.assert_not_called()

        sessao.execute.return_value = _lista([])
        await repositorio.listar(conversa, limite=MensagemRepository.LIMITE_MAXIMO, deslocamento=0)
        assert MensagemRepository.LIMITE_MAXIMO in _valores(sessao.execute.await_args.args[0])

    asyncio.run(executar())


def test_existe_e_pertence_nao_carregam_a_linha_inteira():
    async def executar() -> None:
        conversa = uuid.uuid4()
        outra = uuid.uuid4()
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.execute.return_value = _resultado(identificador)
        repositorio = MensagemRepository(sessao)

        assert await repositorio.existe(identificador) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_conversa" not in _sql(consulta)

        assert await repositorio.pertence_a_conversa(identificador, conversa) is True
        consulta = sessao.execute.await_args.args[0]
        assert [coluna.name for coluna in consulta.selected_columns] == ["id"]
        assert "id_da_conversa" in _sql(consulta)
        assert conversa in _valores(consulta)
        assert outra not in _valores(consulta)

        sessao.execute.return_value = _resultado(None)
        assert await repositorio.existe(identificador) is False
        assert await repositorio.pertence_a_conversa(identificador, outra) is False
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_adicionar_grava_a_mensagem_sem_geracao():
    async def executar() -> None:
        mensagem = _mensagem(quem_escreveu="assistente", ordem_da_mensagem=2)
        sessao = _sessao()
        repositorio = MensagemRepository(sessao)

        assert await repositorio.adicionar(mensagem) is mensagem
        sessao.add.assert_called_once_with(mensagem)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()
        assert mensagem.quem_escreveu == "assistente"
        assert not hasattr(mensagem, "id_geracao")

    asyncio.run(executar())


def test_atualizar_so_envia_o_que_ja_esta_na_sessao():
    async def executar() -> None:
        momento = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)
        mensagem = _mensagem(data_envio=momento, texto_da_mensagem="Texto inicial")
        sessao = _sessao()
        repositorio = MensagemRepository(sessao)
        mensagem.texto_da_mensagem = "Texto alterado"

        assert await repositorio.atualizar(mensagem) is mensagem
        assert mensagem.texto_da_mensagem == "Texto alterado"
        assert mensagem.data_envio == momento
        assert mensagem.quem_escreveu == "usuario"
        sessao.add.assert_not_called()
        sessao.get.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_remove_so_a_mensagem():
    async def executar() -> None:
        mensagem = _mensagem()
        sessao = _sessao()
        sessao.get.return_value = mensagem
        repositorio = MensagemRepository(sessao)

        assert await repositorio.excluir(mensagem.id) is mensagem
        sessao.delete.assert_awaited_once_with(mensagem)
        sessao.execute.assert_not_called()
        sessao.flush.assert_awaited_once()
        sessao.commit.assert_not_called()

        sessao.get.return_value = None
        assert await repositorio.excluir(mensagem.id) is None

    asyncio.run(executar())


def test_ordem_repetida_e_conversa_inexistente_sobem_no_flush():
    async def executar() -> None:
        conversa = uuid.uuid4()
        sessao = _sessao()
        repositorio = MensagemRepository(sessao)

        assert await repositorio.adicionar(_mensagem(id_da_conversa=conversa, ordem_da_mensagem=1))
        sessao.execute.assert_not_called()

        sessao.flush.side_effect = _restricao("indice_unico_ordem_da_mensagem")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(
                _mensagem(id_da_conversa=conversa, ordem_da_mensagem=1)
            )

        sessao.flush.side_effect = _restricao("mensagens_id_da_conversa_fkey")
        with pytest.raises(IntegrityError):
            await repositorio.adicionar(_mensagem())
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_quem_escreveu_fora_do_check_nao_e_reescrito():
    async def executar() -> None:
        mensagem = _mensagem(quem_escreveu="sistema")
        sessao = _sessao()
        sessao.flush.side_effect = _restricao("mensagens_quem")
        repositorio = MensagemRepository(sessao)

        with pytest.raises(IntegrityError):
            await repositorio.adicionar(mensagem)
        assert mensagem.quem_escreveu == "sistema"
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_de_infraestrutura_nao_vira_ausencia():
    async def executar() -> None:
        identificador = uuid.uuid4()
        sessao = _sessao()
        sessao.get.side_effect = _infraestrutura("conexao")
        repositorio = MensagemRepository(sessao)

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
        uma = _mensagem()
        outra = _mensagem()
        sessao_a = _sessao()
        sessao_b = _sessao()
        sessao_a.get.return_value = uma
        sessao_b.get.return_value = outra

        repositorio_a = MensagemRepository(sessao_a)
        repositorio_b = MensagemRepository(sessao_b)
        assert repositorio_a._sessao is sessao_a
        assert repositorio_b._sessao is sessao_b

        assert await repositorio_a.buscar_por_id(uma.id) is uma
        assert await repositorio_b.buscar_por_id(outra.id) is outra
        sessao_a.commit.assert_not_called()
        sessao_b.commit.assert_not_called()
        sessao_a.close.assert_not_called()
        sessao_b.close.assert_not_called()

    asyncio.run(executar())
