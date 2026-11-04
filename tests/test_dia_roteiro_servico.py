import asyncio
import uuid
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.dia_roteiro import (
    AtualizacaoDeDiaRoteiro,
    CadastroDeDiaRoteiro,
    DiaRoteiroSaida,
)
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.proposta import Proposta
from app.persistencia import registrar_modelos
from app.servicos.dia_roteiro import DiaRoteiroServico

registrar_modelos()


def _inicio() -> date:
    return date(2026, 12, 1)


def _cadastro(**alteracoes) -> CadastroDeDiaRoteiro:
    dados = {
        "numero_do_dia": 1,
        "data_dia": _inicio(),
        "titulo_do_dia": "Chegada",
    }
    dados.update(alteracoes)
    return CadastroDeDiaRoteiro(**dados)


def _proposta(**alteracoes) -> Proposta:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "numero_da_proposta": 1,
        "status_exibicao": "rascunho",
        "atual": False,
        "data_inicio": _inicio(),
        "quantidade_de_dias": 4,
    }
    dados.update(alteracoes)
    return Proposta(**dados)


def _dia(**alteracoes) -> DiaRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": uuid.uuid4(),
        "numero_do_dia": 1,
        "data_dia": _inicio(),
        "titulo_do_dia": "Chegada",
    }
    dados.update(alteracoes)
    return DiaRoteiro(**dados)


def _servico() -> tuple[DiaRoteiroServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = DiaRoteiroServico(sessao)
    viagens = AsyncMock()
    propostas = AsyncMock()
    dias = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    propostas.buscar_da_viagem.return_value = _proposta()
    servico._viagens = viagens
    servico._propostas = propostas
    servico._dias = dias
    return servico, sessao, viagens, propostas, dias


def test_contrato_rejeita_numero_invalido_e_titulo_vazio():
    assert _cadastro(titulo_do_dia="  ").titulo_do_dia is None
    assert set(DiaRoteiroSaida.model_fields) == {
        "id",
        "id_proposta",
        "numero_do_dia",
        "data_dia",
        "titulo_do_dia",
    }
    with pytest.raises(ValidationError):
        _cadastro(numero_do_dia=0)
    with pytest.raises(ValidationError):
        CadastroDeDiaRoteiro(numero_do_dia=1)


def test_cadastrar_grava_o_dia_quando_a_data_segue_a_proposta():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, dias = _servico()
        pessoa = uuid.uuid4()
        proposta = _proposta()
        propostas.buscar_da_viagem.return_value = proposta

        async def guardar(dia: DiaRoteiro) -> DiaRoteiro:
            dia.id = uuid.uuid4()
            return dia

        dias.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            pessoa,
            proposta.id_da_viagem,
            proposta.id,
            _cadastro(numero_do_dia=2, data_dia=_inicio() + timedelta(days=1)),
        )

        gravado = dias.adicionar.await_args.args[0]
        assert gravado.numero_do_dia == 2
        assert gravado.data_dia == date(2026, 12, 2)
        assert gravado.id_proposta == proposta.id
        assert saida.id_proposta == proposta.id
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_data_divergente_nao_e_corrigida_nem_gravada():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, dias = _servico()

        with pytest.raises(Conflito):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(numero_do_dia=1, data_dia=_inicio() + timedelta(days=1)),
            )

        dias.adicionar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_em_proposta_ausente_ou_viagem_alheia_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, propostas, dias = _servico()
        propostas.buscar_da_viagem.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        assert propostas.buscar_da_viagem.await_count == 1
        dias.adicionar.assert_not_called()
        dias.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, dias = _servico()
        dias.adicionar.side_effect = IntegrityError("dias_roteiro", {}, Exception("unico"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_proposta_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, dias = _servico()
        pessoa = uuid.uuid4()
        proposta = _proposta()
        atual = _dia(id_proposta=proposta.id)
        propostas.buscar_da_viagem.return_value = proposta
        dias.buscar_da_proposta.return_value = atual
        dias.listar.return_value = [atual]

        assert (await servico.buscar(pessoa, proposta.id_da_viagem, proposta.id, atual.id)).id == (
            atual.id
        )
        pagina = await servico.listar(pessoa, proposta.id_da_viagem, proposta.id, limite=10)
        assert [item.id for item in pagina] == [atual.id]
        dias.buscar_por_id.assert_not_called()

        dias.buscar_da_proposta.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(pessoa, proposta.id_da_viagem, proposta.id, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), proposta.id_da_viagem, proposta.id, limite=10)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_o_dia_e_recusa_data_fora_da_formula():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, dias = _servico()
        proposta = _proposta()
        atual = _dia(id_proposta=proposta.id, titulo_do_dia="Chegada")
        propostas.buscar_da_viagem.return_value = proposta
        dias.buscar_da_proposta.return_value = atual

        with pytest.raises(Conflito):
            await servico.atualizar(
                uuid.uuid4(),
                proposta.id_da_viagem,
                proposta.id,
                atual.id,
                AtualizacaoDeDiaRoteiro(numero_do_dia=2, data_dia=_inicio()),
            )
        assert atual.data_dia == _inicio()
        dias.atualizar.assert_not_called()

        saida = await servico.atualizar(
            uuid.uuid4(),
            proposta.id_da_viagem,
            proposta.id,
            atual.id,
            AtualizacaoDeDiaRoteiro(
                numero_do_dia=2,
                data_dia=_inicio() + timedelta(days=1),
            ),
        )
        assert saida.numero_do_dia == 2
        assert saida.data_dia == date(2026, 12, 2)
        assert atual.titulo_do_dia == "Chegada"
        assert atual.id_proposta == proposta.id
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_excluir_o_proprio_dia_e_recusar_o_de_outra_proposta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, dias = _servico()
        proposta = _proposta()
        atual = _dia(id_proposta=proposta.id)
        propostas.buscar_da_viagem.return_value = proposta
        dias.pertence_a_proposta.return_value = True
        dias.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, proposta.id, atual.id)
        dias.excluir.assert_awaited_once_with(atual.id)
        sessao.commit.assert_awaited_once()

        dias.pertence_a_proposta.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, proposta.id, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), proposta.id_da_viagem, proposta.id, atual.id)

        assert dias.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_pertence_so_confirma_o_dia_da_proposta_da_conta():
    async def executar() -> None:
        servico, _sessao, viagens, propostas, dias = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        proposta = uuid.uuid4()
        dia = uuid.uuid4()
        propostas.pertence_a_viagem.return_value = True
        dias.pertence_a_proposta.return_value = True

        assert await servico.pertence(pessoa, viagem, proposta, dia) is True
        viagens.pertence_ao_usuario.return_value = False
        assert await servico.pertence(uuid.uuid4(), viagem, proposta, dia) is False
        propostas.pertence_a_viagem.assert_awaited_once()
        dias.pertence_a_proposta.assert_awaited_once_with(dia, proposta)

    asyncio.run(executar())
