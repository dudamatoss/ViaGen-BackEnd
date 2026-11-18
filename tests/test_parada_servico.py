import asyncio
import uuid
from datetime import date, time
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import RecursoNaoEncontrado
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.parada import Parada
from app.persistencia import registrar_modelos
from app.servicos.parada import ParadaServico

registrar_modelos()


def _cadastro(**alteracoes) -> CadastroDeParada:
    dados = {
        "ordem_no_dia": 2,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
        "comentario": "fila curta",
    }
    dados.update(alteracoes)
    return CadastroDeParada(**dados)


def _atualizar(**alteracoes) -> AtualizacaoDeParada:
    dados = {
        "ordem_no_dia": 2,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
        "horario_visita": "dentro_do_horario",
    }
    dados.update(alteracoes)
    return AtualizacaoDeParada(**dados)


def _dia() -> DiaRoteiro:
    return DiaRoteiro(
        id=uuid.uuid4(),
        id_proposta=uuid.uuid4(),
        numero_do_dia=1,
        data_dia=date(2026, 12, 1),
    )


def _parada(**alteracoes) -> Parada:
    dados = {
        "id": uuid.uuid4(),
        "id_do_dia": uuid.uuid4(),
        "ordem_no_dia": 2,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
        "horario_visita": "ainda_nao_verificado",
        "comentario": "fila curta",
    }
    dados.update(alteracoes)
    return Parada(**dados)


def _servico() -> tuple[ParadaServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = ParadaServico(sessao)
    viagens = AsyncMock()
    propostas = AsyncMock()
    dias = AsyncMock()
    paradas = AsyncMock()
    lugares = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    propostas.pertence_a_viagem.return_value = True
    dias.buscar_da_proposta.return_value = _dia()
    servico._viagens = viagens
    servico._propostas = propostas
    servico._dias = dias
    servico._paradas = paradas
    servico._lugares = lugares
    return servico, sessao, viagens, propostas, dias, paradas, lugares


def test_contrato_exige_texto_e_aceita_o_horario_padrao():
    assert _cadastro().horario_visita == "ainda_nao_verificado"
    assert _cadastro(comentario="  ").comentario is None
    assert _cadastro(horario_visita="fora_do_horario").horario_visita == "fora_do_horario"
    assert set(ParadaSaida.model_fields) == {
        "id",
        "id_do_dia",
        "ordem_no_dia",
        "id_lugar",
        "nome_da_parada",
        "cidade",
        "pais",
        "hora_de_inicio",
        "hora_de_fim",
        "horario_visita",
        "comentario",
        "tipo_da_parada",
        "atividade_principal",
        "descricao",
        "destaques",
        "dicas",
    }
    with pytest.raises(ValidationError):
        _cadastro(ordem_no_dia=0)
    with pytest.raises(ValidationError):
        _cadastro(nome_da_parada="  ")
    with pytest.raises(ValidationError):
        _cadastro(horario_visita="aberto")
    with pytest.raises(ValidationError):
        AtualizacaoDeParada(
            ordem_no_dia=1,
            nome_da_parada="Museu",
            cidade="Paris",
            pais="França",
            horario_visita="aberto",
        )


def test_cadastrar_grava_a_ordem_informada_sem_lugar():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, lugares = _servico()

        async def guardar(parada: Parada) -> Parada:
            parada.id = uuid.uuid4()
            return parada

        paradas.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(hora_de_fim=time(9, 0), hora_de_inicio=time(18, 0)),
        )
        gravada = paradas.adicionar.await_args.args[0]

        assert gravada.ordem_no_dia == 2
        assert gravada.horario_visita == "ainda_nao_verificado"
        assert gravada.id_lugar is None
        assert gravada.hora_de_inicio == time(18, 0)
        assert saida.nome_da_parada == "Museu"
        lugares.existe.assert_not_called()
        lugares.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_cadastrar_com_lugar_existente_e_recusa_o_inexistente():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, lugares = _servico()
        lugar = uuid.uuid4()
        lugares.existe.return_value = True

        async def guardar(parada: Parada) -> Parada:
            parada.id = uuid.uuid4()
            return parada

        paradas.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_lugar=lugar),
        )
        assert saida.id_lugar == lugar
        lugares.adicionar.assert_not_called()

        lugares.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_lugar=uuid.uuid4()),
            )
        assert paradas.adicionar.await_count == 1
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_cadastrar_em_dia_ausente_ou_viagem_alheia_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, propostas, dias, paradas, lugares = _servico()
        dias.buscar_da_proposta.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        assert propostas.pertence_a_viagem.await_count == 1
        assert dias.buscar_da_proposta.await_count == 1
        paradas.adicionar.assert_not_called()
        lugares.existe.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, _lugares = _servico()
        paradas.adicionar.side_effect = IntegrityError("paradas", {}, Exception("unico"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_o_dia_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, _propostas, _dias, paradas, _lugares = _servico()
        atual = _parada()
        paradas.buscar_do_dia.return_value = atual
        paradas.listar.return_value = [atual]

        assert (
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, atual.id)
        ).id == atual.id
        pagina = await servico.listar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_do_dia,
            limite=10,
        )
        assert [item.id for item in pagina] == [atual.id]
        paradas.buscar_por_id.assert_not_called()

        paradas.buscar_do_dia.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, limite=10)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_os_dados_e_mantem_o_dia():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, lugares = _servico()
        atual = _parada(comentario="fila curta")
        lugar = uuid.uuid4()
        paradas.buscar_do_dia.return_value = atual
        lugares.existe.return_value = True

        saida = await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_do_dia,
            atual.id,
            _atualizar(nome_da_parada="Louvre", id_lugar=lugar, ordem_no_dia=1),
        )

        assert atual.nome_da_parada == "Louvre"
        assert atual.ordem_no_dia == 1
        assert atual.id_lugar == lugar
        assert atual.comentario == "fila curta"
        assert atual.id_do_dia == saida.id_do_dia
        assert saida.horario_visita == "dentro_do_horario"
        paradas.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_de_outro_dia():
    async def executar() -> None:
        servico, sessao, viagens, _propostas, _dias, paradas, _lugares = _servico()
        atual = _parada()
        paradas.pertence_ao_dia.return_value = True
        paradas.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, atual.id)
        paradas.excluir.assert_awaited_once_with(atual.id)
        sessao.commit.assert_awaited_once()

        paradas.pertence_ao_dia.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id_do_dia, atual.id)

        assert paradas.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_pertence_so_confirma_a_parada_do_dia_da_conta():
    async def executar() -> None:
        servico, _sessao, viagens, propostas, dias, paradas, _lugares = _servico()
        viagem = uuid.uuid4()
        proposta = uuid.uuid4()
        dia = uuid.uuid4()
        parada = uuid.uuid4()
        propostas.pertence_a_viagem.return_value = True
        dias.pertence_a_proposta.return_value = True
        paradas.pertence_ao_dia.return_value = True

        assert await servico.pertence(uuid.uuid4(), viagem, proposta, dia, parada) is True
        viagens.pertence_ao_usuario.return_value = False
        assert await servico.pertence(uuid.uuid4(), viagem, proposta, dia, parada) is False
        propostas.pertence_a_viagem.assert_awaited_once_with(proposta, viagem)
        dias.pertence_a_proposta.assert_awaited_once_with(dia, proposta)
        paradas.pertence_ao_dia.assert_awaited_once_with(parada, dia)

    asyncio.run(executar())
