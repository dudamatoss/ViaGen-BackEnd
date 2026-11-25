import asyncio
import uuid
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.proposta import (
    AtualizacaoDeProposta,
    CadastroDeProposta,
    PropostaDetalhe,
    PropostaSaida,
)
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.proposta import Proposta
from app.persistencia import registrar_modelos
from app.repositorios.proposta import PropostaRepository
from app.servicos.proposta import PropostaServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeProposta:
    dados = {
        "data_inicio": date(2026, 12, 1),
        "quantidade_de_dias": 4,
    }
    dados.update(alteracoes)
    return CadastroDeProposta(**dados)


def _atualizar(**alteracoes) -> AtualizacaoDeProposta:
    dados = {
        "data_inicio": date(2026, 12, 1),
        "quantidade_de_dias": 4,
        "status_exibicao": "aprovado",
    }
    dados.update(alteracoes)
    return AtualizacaoDeProposta(**dados)


def _proposta(**alteracoes) -> Proposta:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "numero_da_proposta": 1,
        "status_exibicao": "rascunho",
        "atual": False,
        "data_inicio": date(2026, 12, 1),
        "quantidade_de_dias": 4,
        "data_criacao": _agora(),
    }
    dados.update(alteracoes)
    return Proposta(**dados)


def _completar(proposta: Proposta) -> Proposta:
    proposta.id = proposta.id or uuid.uuid4()
    proposta.data_criacao = proposta.data_criacao or _agora()
    return proposta


def _servico() -> tuple[PropostaServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = PropostaServico(sessao)
    viagens = AsyncMock()
    propostas = AsyncMock()
    dias = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    propostas.listar.return_value = []
    dias.listar.return_value = []
    servico._viagens = viagens
    servico._propostas = propostas
    servico._dias = dias
    servico._confirmacoes = AsyncMock()  # T14-86: a exclusão trava as confirmações da proposta antes dela
    return servico, sessao, viagens, propostas, dias


def test_status_aceita_o_codigo_e_rejeita_o_que_esta_fora_da_lista():
    assert _cadastro().status_exibicao == "rascunho"
    assert _cadastro(status_exibicao="aprovado_com_ressalvas").status_exibicao == (
        "aprovado_com_ressalvas"
    )
    assert "atual" not in CadastroDeProposta.model_fields
    assert set(PropostaSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "numero_da_proposta",
        "status_exibicao",
        "atual",
        "data_inicio",
        "quantidade_de_dias",
        "data_criacao",
    }
    with pytest.raises(ValidationError):
        _cadastro(status_exibicao="Aprovado")
    with pytest.raises(ValidationError):
        _cadastro(quantidade_de_dias=0)
    with pytest.raises(ValidationError):
        AtualizacaoDeProposta(
            data_inicio=date(2026, 12, 1),
            quantidade_de_dias=1,
            status_exibicao="Aprovado",
        )


def test_cadastrar_guarda_rascunho_sem_marcar_como_atual():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, dias = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        propostas.listar.return_value = [
            _proposta(id_da_viagem=viagem, numero_da_proposta=1),
        ]
        propostas.adicionar.side_effect = _completar

        saida = await servico.cadastrar(pessoa, viagem, _cadastro(status_exibicao="aprovado"))
        gravada = propostas.adicionar.await_args.args[0]

        assert gravada.numero_da_proposta == 2
        assert gravada.status_exibicao == "aprovado"
        assert gravada.atual is False
        assert saida.atual is False
        propostas.atualizar.assert_not_called()
        propostas.excluir.assert_not_called()
        dias.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_cadastrar_em_viagem_ausente_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _dias = _servico()
        viagens.pertence_ao_usuario.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())

        propostas.adicionar.assert_not_called()
        propostas.listar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, _dias = _servico()
        propostas.adicionar.side_effect = IntegrityError("propostas", {}, Exception("unico"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_listar_buscar_atual_e_isolar_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _dias = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        atual = _proposta(
            id_da_viagem=viagem,
            status_exibicao="aprovado",
            atual=True,
            numero_da_proposta=2,
        )
        propostas.listar.return_value = [atual]
        propostas.buscar_da_viagem.return_value = atual
        propostas.buscar_atual.return_value = atual

        assert (await servico.buscar(pessoa, viagem, atual.id)).id == atual.id
        assert [item.id for item in await servico.listar(pessoa, viagem, limite=10)] == [atual.id]
        assert (await servico.buscar_atual(pessoa, viagem)).id == atual.id
        propostas.buscar_por_id.assert_not_called()

        propostas.buscar_atual.return_value = None
        assert await servico.buscar_atual(pessoa, viagem) is None

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar_atual(uuid.uuid4(), viagem)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_detalhe_traz_os_dias_gravados():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, dias = _servico()
        proposta = _proposta()
        dia = DiaRoteiro(
            id=uuid.uuid4(),
            id_proposta=proposta.id,
            numero_do_dia=1,
            data_dia=date(2026, 12, 1),
            titulo_do_dia="Chegada",
        )
        propostas.buscar_da_viagem.return_value = proposta
        dias.listar.return_value = [dia]

        detalhe = await servico.detalhar(uuid.uuid4(), proposta.id_da_viagem, proposta.id)

        assert isinstance(detalhe, PropostaDetalhe)
        assert detalhe.dias[0].titulo_do_dia == "Chegada"
        assert detalhe.dias[0].numero_do_dia == 1
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_grava_o_status_enviado_e_recusa_esconder_a_atual():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, _dias = _servico()
        pessoa = uuid.uuid4()
        atual = _proposta(status_exibicao="aprovado", atual=True)
        propostas.buscar_da_viagem.return_value = atual

        with pytest.raises(Conflito):
            await servico.atualizar(
                pessoa,
                atual.id_da_viagem,
                atual.id,
                _atualizar(status_exibicao="rascunho"),
            )
        assert atual.status_exibicao == "aprovado"
        propostas.atualizar.assert_not_called()

        atual.atual = False
        saida = await servico.atualizar(
            pessoa,
            atual.id_da_viagem,
            atual.id,
            _atualizar(status_exibicao="bloqueado", quantidade_de_dias=3),
        )
        assert saida.status_exibicao == "bloqueado"
        assert atual.atual is False
        assert atual.numero_da_proposta == 1
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_proposta_de_outra_viagem_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _dias = _servico()
        proposta = _proposta()
        propostas.buscar_da_viagem.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                proposta.id_da_viagem,
                proposta.id,
                _atualizar(),
            )

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), proposta.id_da_viagem, proposta.id)

        propostas.atualizar.assert_not_called()
        propostas.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_de_outra_viagem():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _dias = _servico()
        proposta = _proposta()
        propostas.pertence_a_viagem.return_value = True
        propostas.excluir.return_value = proposta

        await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, proposta.id)
        propostas.excluir.assert_awaited_once_with(proposta.id)
        sessao.commit.assert_awaited_once()

        propostas.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, proposta.id)

        assert propostas.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_definir_atual_desmarca_a_anterior_antes_de_marcar_a_nova():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, _dias = _servico()
        viagem = uuid.uuid4()
        anterior = _proposta(
            id_da_viagem=viagem,
            numero_da_proposta=1,
            status_exibicao="aprovado",
            atual=True,
        )
        nova = _proposta(
            id_da_viagem=viagem,
            numero_da_proposta=2,
            status_exibicao="aprovado_com_ressalvas",
            atual=False,
        )
        propostas.buscar_da_viagem.return_value = nova
        propostas.buscar_atual.return_value = anterior
        ordem: list[tuple[uuid.UUID, bool]] = []

        async def gravar(proposta: Proposta) -> Proposta:
            ordem.append((proposta.id, proposta.atual))
            return proposta

        propostas.atualizar.side_effect = gravar
        saida = await servico.definir_atual(uuid.uuid4(), viagem, nova.id)

        assert ordem == [(anterior.id, False), (nova.id, True)]
        assert saida.atual is True
        assert anterior.atual is False
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_definir_atual_recusa_rascunho_e_falha_de_indice_sem_commit():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, _dias = _servico()
        viagem = uuid.uuid4()
        rascunho = _proposta(id_da_viagem=viagem, status_exibicao="rascunho", atual=False)
        propostas.buscar_da_viagem.return_value = rascunho

        with pytest.raises(Conflito):
            await servico.definir_atual(uuid.uuid4(), viagem, rascunho.id)
        assert rascunho.status_exibicao == "rascunho"
        assert rascunho.atual is False
        propostas.atualizar.assert_not_called()

        visivel = _proposta(
            id_da_viagem=viagem,
            status_exibicao="aprovado",
            atual=False,
        )
        propostas.buscar_da_viagem.return_value = visivel
        propostas.buscar_atual.return_value = None
        propostas.atualizar.side_effect = IntegrityError("propostas", {}, Exception("atual"))
        with pytest.raises(IntegrityError):
            await servico.definir_atual(uuid.uuid4(), viagem, visivel.id)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_definir_atual_ja_marcada_nao_grava_de_novo():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, _dias = _servico()
        atual = _proposta(status_exibicao="aprovado", atual=True)
        propostas.buscar_da_viagem.return_value = atual

        saida = await servico.definir_atual(uuid.uuid4(), atual.id_da_viagem, atual.id)

        assert saida.atual is True
        propostas.buscar_atual.assert_not_called()
        propostas.atualizar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_pertence_so_confirma_proposta_da_viagem_da_conta():
    async def executar() -> None:
        servico, _sessao, viagens, propostas, _dias = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        proposta = uuid.uuid4()
        propostas.pertence_a_viagem.return_value = True

        assert await servico.pertence(pessoa, viagem, proposta) is True
        viagens.pertence_ao_usuario.return_value = False
        assert await servico.pertence(uuid.uuid4(), viagem, proposta) is False
        propostas.pertence_a_viagem.assert_awaited_once_with(proposta, viagem)

    asyncio.run(executar())


def test_proximo_numero_atravessa_a_pagina_do_repositorio():
    async def executar() -> None:
        servico, _sessao, _viagens, propostas, _dias = _servico()
        viagem = uuid.uuid4()
        primeira = _proposta(id_da_viagem=viagem, numero_da_proposta=1)
        segunda = _proposta(id_da_viagem=viagem, numero_da_proposta=2)
        propostas.listar.side_effect = [[primeira], [segunda], []]
        propostas.adicionar.side_effect = _completar
        original = PropostaRepository.LIMITE_MAXIMO
        PropostaRepository.LIMITE_MAXIMO = 1
        try:
            saida = await servico.cadastrar(uuid.uuid4(), viagem, _cadastro())
            assert saida.numero_da_proposta == 3
        finally:
            PropostaRepository.LIMITE_MAXIMO = original

    asyncio.run(executar())
