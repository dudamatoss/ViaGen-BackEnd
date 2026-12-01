import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.mensagem import AtualizacaoDeMensagem, CadastroDeMensagem, MensagemSaida
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.persistencia import registrar_modelos
from app.servicos.mensagem import MensagemServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeMensagem:
    dados = {"quem_escreveu": "usuario", "texto_da_mensagem": "Olá"}
    dados.update(alteracoes)
    return CadastroDeMensagem(**dados)


def _conversa() -> Conversa:
    return Conversa(
        id=uuid.uuid4(),
        id_da_viagem=uuid.uuid4(),
        data_criacao=_agora(),
        data_atualizacao=_agora(),
    )


def _mensagem(**alteracoes) -> Mensagem:
    dados = {
        "id": uuid.uuid4(),
        "id_da_conversa": uuid.uuid4(),
        "ordem_da_mensagem": 1,
        "quem_escreveu": "usuario",
        "texto_da_mensagem": "Olá",
        "data_envio": _agora(),
    }
    dados.update(alteracoes)
    return Mensagem(**dados)


def _servico() -> tuple[MensagemServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = MensagemServico(sessao)
    viagens = AsyncMock()
    conversas = AsyncMock()
    mensagens = AsyncMock()
    geracoes = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    conversas.buscar_por_viagem.return_value = _conversa()
    mensagens.listar.return_value = []
    servico._viagens = viagens
    servico._conversas = conversas
    servico._mensagens = mensagens
    servico._geracoes = geracoes
    return servico, sessao, viagens, conversas, mensagens, geracoes


def test_contrato_aceita_os_dois_remetentes_e_rejeita_o_resto():
    assert _cadastro().quem_escreveu == "usuario"
    assert _cadastro(quem_escreveu="assistente").quem_escreveu == "assistente"
    assert set(MensagemSaida.model_fields) == {
        "id",
        "id_da_conversa",
        "ordem_da_mensagem",
        "quem_escreveu",
        "texto_da_mensagem",
        "data_envio",
        "fontes",  # Tarefa 17
        "fontes_consultadas_em",
    }
    with pytest.raises(ValidationError):
        _cadastro(quem_escreveu="Usuário")
    with pytest.raises(ValidationError):
        _cadastro(texto_da_mensagem="  ")
    with pytest.raises(ValidationError):
        CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="Olá", ordem_da_mensagem=1)


def test_cadastrar_numera_e_nao_liga_geracao_quando_ela_nao_vem():
    async def executar() -> None:
        servico, sessao, _viagens, conversas, mensagens, geracoes = _servico()
        conversa = _conversa()
        conversas.buscar_por_viagem.return_value = conversa
        mensagens.listar.return_value = [_mensagem(id_da_conversa=conversa.id, ordem_da_mensagem=1)]

        async def guardar(mensagem: Mensagem) -> Mensagem:
            mensagem.id = uuid.uuid4()
            mensagem.data_envio = _agora()
            return mensagem

        mensagens.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            conversa.id_da_viagem,
            conversa.id,
            _cadastro(quem_escreveu="assistente", texto_da_mensagem="Tudo bem?"),
        )
        gravada = mensagens.adicionar.await_args.args[0]

        assert gravada.ordem_da_mensagem == 2
        assert gravada.quem_escreveu == "assistente"
        assert saida.id_da_conversa == conversa.id
        assert conversa.data_atualizacao > _agora()
        geracoes.buscar_da_viagem.assert_not_called()
        geracoes.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_ligar_geracao_da_viagem_e_recusar_a_ausente():
    async def executar() -> None:
        servico, sessao, _viagens, conversas, mensagens, geracoes = _servico()
        conversa = _conversa()
        conversas.buscar_por_viagem.return_value = conversa
        geracao = Geracao(
            id=uuid.uuid4(),
            id_da_viagem=conversa.id_da_viagem,
            origem="ajuste_do_assistente",
        )
        geracoes.buscar_da_viagem.return_value = geracao

        async def guardar(mensagem: Mensagem) -> Mensagem:
            mensagem.id = uuid.uuid4()
            mensagem.data_envio = _agora()
            return mensagem

        mensagens.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            conversa.id_da_viagem,
            conversa.id,
            _cadastro(id_da_geracao=geracao.id),
        )
        assert geracao.id_mensagem == saida.id
        geracoes.atualizar.assert_awaited_once_with(geracao)
        sessao.commit.assert_awaited_once()

        with pytest.raises(Conflito):
            await servico.cadastrar(
                uuid.uuid4(),
                conversa.id_da_viagem,
                conversa.id,
                _cadastro(id_da_geracao=geracao.id),
            )
        assert mensagens.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

        geracoes.buscar_da_viagem.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                conversa.id_da_viagem,
                conversa.id,
                _cadastro(id_da_geracao=uuid.uuid4()),
            )
        assert mensagens.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_cadastrar_em_conversa_ausente_ou_viagem_alheia_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, conversas, mensagens, geracoes = _servico()
        conversas.buscar_por_viagem.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        assert conversas.buscar_por_viagem.await_count == 1
        mensagens.adicionar.assert_not_called()
        geracoes.buscar_da_viagem.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, conversas, mensagens, _geracoes = _servico()
        conversa = conversas.buscar_por_viagem.return_value
        mensagens.adicionar.side_effect = IntegrityError("mensagens", {}, Exception("unica"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(
                uuid.uuid4(),
                conversa.id_da_viagem,
                conversa.id,
                _cadastro(),
            )

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_conversa_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, conversas, mensagens, _geracoes = _servico()
        conversa = _conversa()
        atual = _mensagem(id_da_conversa=conversa.id)
        conversas.buscar_por_viagem.return_value = conversa
        mensagens.buscar_da_conversa.return_value = atual
        mensagens.listar.return_value = [atual]

        assert (
            await servico.buscar(uuid.uuid4(), conversa.id_da_viagem, conversa.id, atual.id)
        ).texto_da_mensagem == "Olá"
        pagina = await servico.listar(
            uuid.uuid4(),
            conversa.id_da_viagem,
            conversa.id,
            limite=10,
        )
        assert [item.id for item in pagina] == [atual.id]
        mensagens.buscar_por_id.assert_not_called()

        mensagens.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(uuid.uuid4(), conversa.id_da_viagem, conversa.id, limite=10)

        mensagens.buscar_da_conversa.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), conversa.id_da_viagem, conversa.id, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), conversa.id_da_viagem, conversa.id, limite=10)
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_troca_o_texto_e_preserva_ordem_e_envio():
    async def executar() -> None:
        servico, sessao, _viagens, conversas, mensagens, geracoes = _servico()
        conversa = _conversa()
        atual = _mensagem(id_da_conversa=conversa.id, ordem_da_mensagem=3)
        conversas.buscar_por_viagem.return_value = conversa
        mensagens.buscar_da_conversa.return_value = atual

        saida = await servico.atualizar(
            uuid.uuid4(),
            conversa.id_da_viagem,
            conversa.id,
            atual.id,
            AtualizacaoDeMensagem(quem_escreveu="assistente", texto_da_mensagem="Certo"),
        )

        assert atual.texto_da_mensagem == "Certo"
        assert atual.quem_escreveu == "assistente"
        assert atual.ordem_da_mensagem == 3
        assert atual.data_envio == _agora()
        assert saida.ordem_da_mensagem == 3
        geracoes.atualizar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, conversas, mensagens, geracoes = _servico()
        conversa = _conversa()
        atual = _mensagem(id_da_conversa=conversa.id)
        conversas.buscar_por_viagem.return_value = conversa
        mensagens.pertence_a_conversa.return_value = True
        mensagens.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), conversa.id_da_viagem, conversa.id, atual.id)
        mensagens.excluir.assert_awaited_once_with(atual.id)
        assert conversa.data_atualizacao > _agora()
        conversas.atualizar.assert_awaited_once_with(conversa)
        geracoes.atualizar.assert_not_called()
        sessao.commit.assert_awaited_once()

        mensagens.pertence_a_conversa.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), conversa.id_da_viagem, conversa.id, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), conversa.id_da_viagem, conversa.id, atual.id)

        assert mensagens.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())
