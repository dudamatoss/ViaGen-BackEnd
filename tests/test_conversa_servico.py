import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.conversa import ConversaSaida
from app.modelos.conversa import Conversa
from app.persistencia import registrar_modelos
from app.servicos.conversa import ConversaServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _conversa(**alteracoes) -> Conversa:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "data_criacao": _agora(),
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Conversa(**dados)


def _completar(conversa: Conversa) -> Conversa:
    conversa.id = conversa.id or uuid.uuid4()
    conversa.data_criacao = conversa.data_criacao or _agora()
    conversa.data_atualizacao = conversa.data_atualizacao or _agora()
    return conversa


def _servico() -> tuple[ConversaServico, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = ConversaServico(sessao)
    viagens = AsyncMock()
    conversas = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    conversas.existe_da_viagem.return_value = False
    servico._viagens = viagens
    servico._conversas = conversas
    return servico, sessao, viagens, conversas


def test_saida_nao_traz_mensagem():
    assert set(ConversaSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "data_criacao",
        "data_atualizacao",
    }


def test_cadastrar_abre_a_conversa_da_propria_viagem():
    async def executar() -> None:
        servico, sessao, _viagens, conversas = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        conversas.adicionar.side_effect = _completar

        saida = await servico.cadastrar(pessoa, viagem)
        gravada = conversas.adicionar.await_args.args[0]

        assert gravada.id_da_viagem == viagem
        assert saida.id_da_viagem == viagem
        assert not hasattr(servico, "_mensagens")
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_segunda_conversa_ou_viagem_ausente_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, conversas = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        conversas.existe_da_viagem.return_value = True

        with pytest.raises(Conflito):
            await servico.cadastrar(pessoa, viagem)

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), viagem)

        assert conversas.existe_da_viagem.await_count == 1
        conversas.adicionar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, conversas = _servico()
        conversas.adicionar.side_effect = IntegrityError("conversas", {}, Exception("unica"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_id_e_por_viagem():
    async def executar() -> None:
        servico, sessao, viagens, conversas = _servico()
        pessoa = uuid.uuid4()
        atual = _conversa()
        conversas.buscar_por_viagem.return_value = atual

        assert (await servico.buscar(pessoa, atual.id_da_viagem, atual.id)).id == atual.id
        encontrada = await servico.buscar_da_viagem(pessoa, atual.id_da_viagem)
        assert encontrada is not None
        assert encontrada.id_da_viagem == atual.id_da_viagem
        conversas.buscar_por_id.assert_not_called()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(pessoa, atual.id_da_viagem, uuid.uuid4())

        conversas.buscar_por_viagem.return_value = None
        assert await servico.buscar_da_viagem(pessoa, atual.id_da_viagem) is None

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), atual.id_da_viagem, atual.id)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_existe_so_confirma_a_viagem_da_conta():
    async def executar() -> None:
        servico, _sessao, viagens, conversas = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        conversas.existe_da_viagem.return_value = True

        assert await servico.existe(pessoa, viagem) is True
        viagens.pertence_ao_usuario.return_value = False
        assert await servico.existe(uuid.uuid4(), viagem) is False
        conversas.existe_da_viagem.assert_awaited_once_with(viagem)

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_alheia():
    async def executar() -> None:
        servico, sessao, viagens, conversas = _servico()
        atual = _conversa()
        conversas.buscar_por_viagem.return_value = atual
        conversas.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), atual.id_da_viagem, atual.id)
        conversas.excluir.assert_awaited_once_with(atual.id)
        sessao.commit.assert_awaited_once()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), atual.id_da_viagem, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), atual.id_da_viagem, atual.id)

        assert conversas.excluir.await_count == 1
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
