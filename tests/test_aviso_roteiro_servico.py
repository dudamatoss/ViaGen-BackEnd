import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import RecursoNaoEncontrado
from app.esquemas.aviso_roteiro import (
    AtualizacaoDeAvisoRoteiro,
    AvisoRoteiroSaida,
    CadastroDeAvisoRoteiro,
)
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.persistencia import registrar_modelos
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.servicos.aviso_roteiro import AvisoRoteiroServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, 12, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeAvisoRoteiro:
    dados = {
        "conferencia": "formato",
        "decisao": "mostrar_com_aviso",
        "problema": "formato_incompleto",
        "mensagem": "Falta um dia no roteiro.",
    }
    dados.update(alteracoes)
    return CadastroDeAvisoRoteiro(**dados)


def _atualizacao(**alteracoes) -> AtualizacaoDeAvisoRoteiro:
    dados = {
        "conferencia": "horario",
        "decisao": "nao_mostrar",
        "problema": "fora_do_horario",
        "mensagem": "A visita fica fora do horário.",
    }
    dados.update(alteracoes)
    return AtualizacaoDeAvisoRoteiro(**dados)


def _aviso(**alteracoes) -> AvisoRoteiro:
    dados = {
        "id": uuid.uuid4(),
        "id_proposta": uuid.uuid4(),
        "conferencia": "formato",
        "decisao": "mostrar_com_aviso",
        "problema": "formato_incompleto",
        "mensagem": "Falta um dia no roteiro.",
        "data_criacao": _agora(),
    }
    dados.update(alteracoes)
    return AvisoRoteiro(**dados)


def _servico():
    sessao = AsyncMock()
    servico = AvisoRoteiroServico(sessao)
    viagens = AsyncMock()
    propostas = AsyncMock()
    geracoes = AsyncMock()
    chamadas = AsyncMock()
    dias = AsyncMock()
    paradas = AsyncMock()
    avisos = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    propostas.pertence_a_viagem.return_value = True
    avisos.pertence_a_proposta.return_value = True
    geracoes.listar.return_value = []
    dias.listar.return_value = []
    servico._viagens = viagens
    servico._propostas = propostas
    servico._geracoes = geracoes
    servico._chamadas = chamadas
    servico._dias = dias
    servico._paradas = paradas
    servico._avisos = avisos
    return servico, sessao, viagens, propostas, geracoes, chamadas, dias, paradas, avisos


def test_contrato_restringe_codigos_e_campos_desconhecidos():
    assert _cadastro(conferencia=" lugar ").conferencia == "lugar"
    assert _cadastro(decisao="nao_mostrar").decisao == "nao_mostrar"
    assert _cadastro(problema=" dia_sem_parada ").problema == "dia_sem_parada"
    assert set(AvisoRoteiroSaida.model_fields) == {
        "id",
        "id_proposta",
        "id_chamada",
        "id_parada",
        "conferencia",
        "decisao",
        "problema",
        "mensagem",
        "data_criacao",
    }
    with pytest.raises(ValidationError):
        _cadastro(conferencia="mapa")
    with pytest.raises(ValidationError):
        _cadastro(decisao="mostrar")
    with pytest.raises(ValidationError):
        _cadastro(problema="Falta um dia")
    with pytest.raises(ValidationError):
        _cadastro(problema="")
    with pytest.raises(ValidationError):
        _cadastro(mensagem="  ")
    with pytest.raises(ValidationError):
        _cadastro(gravidade="alta")
    with pytest.raises(ValidationError):
        _atualizacao(status_exibicao="bloqueado")
    with pytest.raises(ValidationError):
        CadastroDeAvisoRoteiro(
            conferencia="formato",
            decisao="nao_mostrar",
            problema="formato_incompleto",
        )


def test_cadastrar_grava_o_aviso_e_recusa_proposta_ausente():
    async def executar() -> None:
        servico, sessao, _viagens, propostas, geracoes, chamadas, dias, _paradas, avisos = _servico()
        proposta = uuid.uuid4()

        async def guardar(aviso: AvisoRoteiro) -> AvisoRoteiro:
            aviso.id = uuid.uuid4()
            aviso.data_criacao = _agora()
            return aviso

        avisos.adicionar.side_effect = guardar
        saida = await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), proposta, _cadastro())
        gravado = avisos.adicionar.await_args.args[0]

        assert gravado.id_proposta == proposta
        assert gravado.id_chamada is None
        assert gravado.id_parada is None
        assert gravado.conferencia == "formato"
        assert gravado.decisao == "mostrar_com_aviso"
        assert saida.mensagem == "Falta um dia no roteiro."
        assert saida.data_criacao == _agora()
        geracoes.listar.assert_not_called()
        chamadas.buscar_por_id.assert_not_called()
        dias.listar.assert_not_called()
        sessao.commit.assert_awaited_once()

        propostas.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())
        assert avisos.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_cadastrar_recusa_viagem_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, geracoes, chamadas, _dias, _paradas, avisos = _servico()
        viagens.pertence_ao_usuario.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        propostas.pertence_a_viagem.assert_not_called()
        avisos.adicionar.assert_not_called()
        avisos.buscar_por_id.assert_not_called()
        geracoes.listar.assert_not_called()
        chamadas.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_associar_chamada_e_parada_ou_recusar_as_ausentes():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, geracoes, chamadas, dias, paradas, avisos = _servico()
        chamada = uuid.uuid4()
        parada = uuid.uuid4()
        geracao = SimpleNamespace(id=uuid.uuid4())
        dia = SimpleNamespace(id=uuid.uuid4())

        async def guardar(aviso: AvisoRoteiro) -> AvisoRoteiro:
            aviso.id = uuid.uuid4()
            aviso.data_criacao = _agora()
            return aviso

        avisos.adicionar.side_effect = guardar
        geracoes.listar.return_value = [geracao]
        chamadas.pertence_a_geracao.return_value = True
        dias.listar.return_value = [dia]
        paradas.pertence_ao_dia.return_value = True

        saida = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_chamada=chamada, id_parada=parada),
        )
        assert saida.id_chamada == chamada
        assert saida.id_parada == parada
        chamadas.buscar_por_id.assert_not_called()
        paradas.buscar_por_id.assert_not_called()
        sessao.commit.assert_awaited_once()

        chamadas.pertence_a_geracao.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_chamada=uuid.uuid4()),
            )
        dias.listar.assert_awaited_once()

        geracoes.listar.return_value = []
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_chamada=uuid.uuid4()),
            )

        paradas.pertence_ao_dia.return_value = False
        geracoes.listar.return_value = [geracao]
        chamadas.pertence_a_geracao.return_value = True
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_parada=uuid.uuid4()),
            )

        dono = SimpleNamespace(id=uuid.uuid4())
        consultas = geracoes.listar.await_count

        async def paginas(_id_da_viagem, *, limite, deslocamento):
            if deslocamento == 0:
                return [SimpleNamespace(id=uuid.uuid4()) for _ in range(limite)]
            return [dono]

        geracoes.listar.side_effect = paginas
        chamadas.pertence_a_geracao.side_effect = (
            lambda _identificador, id_geracao: id_geracao == dono.id
        )
        dias.listar.return_value = []
        achada = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_chamada=chamada),
        )
        assert achada.id_chamada == chamada
        assert geracoes.listar.await_count == consultas + 2

        outra = SimpleNamespace(id=uuid.uuid4())
        limite_dias = DiaRoteiroRepository.LIMITE_MAXIMO

        async def paginas_de_dia(_id_da_proposta, *, limite, deslocamento):
            if deslocamento == 0:
                return [SimpleNamespace(id=uuid.uuid4()) for _ in range(limite)]
            return [outra]

        geracoes.listar.side_effect = None
        geracoes.listar.return_value = []
        chamadas.pertence_a_geracao.side_effect = None
        dias.listar.side_effect = paginas_de_dia
        paradas.pertence_ao_dia.side_effect = lambda _identificador, id_do_dia: id_do_dia == outra.id
        achada_parada = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_parada=parada),
        )
        assert achada_parada.id_parada == parada
        assert dias.listar.await_args.kwargs["limite"] == limite_dias
        assert avisos.adicionar.await_count == 3
        assert sessao.commit.await_count == 3

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_proposta_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _geracoes, _chamadas, _dias, _paradas, avisos = _servico()
        atual = _aviso()
        avisos.buscar_da_proposta.return_value = atual
        avisos.listar.return_value = [atual]

        assert (
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)
        ).problema == "formato_incompleto"
        pagina = await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, limite=10)
        assert [item.id for item in pagina] == [atual.id]
        avisos.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

        avisos.listar.return_value = []
        assert await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, limite=10) == []

        avisos.buscar_da_proposta.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, uuid.uuid4())

        listagens = avisos.listar.await_count
        propostas.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), limite=10)
        assert avisos.listar.await_count == listagens

        consultas = propostas.pertence_a_viagem.await_count
        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)
        assert propostas.pertence_a_viagem.await_count == consultas
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_troca_os_campos_e_preserva_proposta_e_data():
    async def executar() -> None:
        servico, sessao, viagens, _propostas, geracoes, chamadas, dias, paradas, avisos = _servico()
        chamada = uuid.uuid4()
        atual = _aviso(id_chamada=uuid.uuid4(), id_parada=uuid.uuid4())
        parada = atual.id_parada
        avisos.buscar_da_proposta.return_value = atual
        geracoes.listar.return_value = [SimpleNamespace(id=uuid.uuid4())]
        chamadas.pertence_a_geracao.return_value = True
        dias.listar.return_value = [SimpleNamespace(id=uuid.uuid4())]
        paradas.pertence_ao_dia.return_value = True

        saida = await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_proposta,
            atual.id,
            _atualizacao(id_chamada=chamada),
        )

        assert atual.conferencia == "horario"
        assert atual.decisao == "nao_mostrar"
        assert atual.problema == "fora_do_horario"
        assert atual.mensagem == "A visita fica fora do horário."
        assert atual.id_chamada == chamada
        assert atual.id_parada == parada
        assert atual.id_proposta == saida.id_proposta
        assert atual.data_criacao == _agora()
        sessao.commit.assert_awaited_once()

        await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_proposta,
            atual.id,
            _atualizacao(),
        )
        assert atual.id_chamada == chamada
        assert atual.id_parada == parada
        assert atual.id_proposta == saida.id_proposta
        assert atual.data_criacao == _agora()
        assert sessao.commit.await_count == 2

        chamadas.pertence_a_geracao.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_proposta,
                atual.id,
                _atualizacao(id_chamada=uuid.uuid4()),
            )
        assert avisos.atualizar.await_count == 2

        paradas.pertence_ao_dia.return_value = False
        dias.listar.return_value = [SimpleNamespace(id=uuid.uuid4())]
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_proposta,
                atual.id,
                _atualizacao(id_parada=uuid.uuid4()),
            )
        assert avisos.atualizar.await_count == 2

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_proposta,
                atual.id,
                _atualizacao(),
            )
        assert avisos.buscar_da_proposta.await_count == 4
        assert sessao.commit.await_count == 2

    asyncio.run(executar())


def test_excluir_o_proprio_e_recusar_o_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _geracoes, chamadas, _dias, paradas, avisos = _servico()
        atual = _aviso()
        avisos.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)
        avisos.excluir.assert_awaited_once_with(atual.id)
        chamadas.excluir.assert_not_called()
        paradas.excluir.assert_not_called()
        propostas.excluir.assert_not_called()
        sessao.delete.assert_not_called()
        sessao.commit.assert_awaited_once()

        avisos.pertence_a_proposta.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, uuid.uuid4())

        avisos.pertence_a_proposta.return_value = True
        propostas.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id)

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)

        assert avisos.excluir.await_count == 1
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_do_repositorio_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _geracoes, _chamadas, _dias, _paradas, avisos = _servico()
        atual = _aviso()
        avisos.adicionar.side_effect = IntegrityError("avisos_roteiro", {}, Exception("fk"))
        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, _cadastro())

        avisos.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, limite=0)

        avisos.buscar_da_proposta.return_value = atual
        avisos.atualizar.side_effect = IntegrityError("avisos_roteiro", {}, Exception("check"))
        with pytest.raises(IntegrityError):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_proposta,
                atual.id,
                _atualizacao(),
            )

        avisos.excluir.side_effect = IntegrityError("avisos_roteiro", {}, Exception("fk"))
        with pytest.raises(IntegrityError):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)

        avisos.excluir.side_effect = None
        avisos.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_proposta, atual.id)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
