import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.geracao import AtualizacaoDeGeracao, CadastroDeGeracao, GeracaoSaida
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.persistencia import registrar_modelos
from app.servicos.geracao import GeracaoServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeGeracao:
    dados = {"origem": "planejamento_inicial"}
    dados.update(alteracoes)
    return CadastroDeGeracao(**dados)


def _atualizacao(**alteracoes) -> AtualizacaoDeGeracao:
    dados = {"status_geracao": "em_andamento"}
    dados.update(alteracoes)
    return AtualizacaoDeGeracao(**dados)


def _geracao(**alteracoes) -> Geracao:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "origem": "planejamento_inicial",
        "status_geracao": "pendente",
        "data_pedido": _agora(),
    }
    dados.update(alteracoes)
    return Geracao(**dados)


def _servico() -> tuple[GeracaoServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = GeracaoServico(sessao)
    viagens = AsyncMock()
    conversas = AsyncMock()
    mensagens = AsyncMock()
    propostas = AsyncMock()
    geracoes = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    geracoes.pertence_a_viagem.return_value = True
    conversas.buscar_por_viagem.return_value = Conversa(id=uuid.uuid4(), id_da_viagem=uuid.uuid4())
    mensagens.pertence_a_conversa.return_value = True
    propostas.pertence_a_viagem.return_value = True
    geracoes.buscar_por_proposta.return_value = None
    servico._viagens = viagens
    servico._conversas = conversas
    servico._mensagens = mensagens
    servico._propostas = propostas
    servico._geracoes = geracoes
    return servico, sessao, viagens, conversas, mensagens, propostas, geracoes


def test_contrato_aceita_os_codigos_do_banco():
    assert _cadastro().origem == "planejamento_inicial"
    assert _cadastro(origem="ajuste_do_assistente").origem == "ajuste_do_assistente"
    assert _atualizacao(status_geracao="concluida", codigo_erro="roteiro_recusado").codigo_erro == (
        "roteiro_recusado"
    )
    assert set(GeracaoSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "origem",
        "id_mensagem",
        "status_geracao",
        "id_proposta_gerada",
        "codigo_erro",
        "data_pedido",
        "data_inicio",
        "data_fim",
        "completa",
        "pendencias",
        "total_de_locais",
        "locais_confirmados",
        "obrigatorios",
        "conflitos",
    }
    with pytest.raises(ValidationError):
        _cadastro(origem="inicial")
    with pytest.raises(ValidationError):
        _atualizacao(status_geracao="concluída")
    with pytest.raises(ValidationError):
        _atualizacao(codigo_erro="a pessoa escreveu isso")
    with pytest.raises(ValidationError):
        CadastroDeGeracao(origem="planejamento_inicial", texto_enviado="prompt")


def test_cadastrar_nasce_pendente_e_recusa_viagem_alheia():
    async def executar() -> None:
        servico, sessao, viagens, conversas, _mensagens, propostas, geracoes = _servico()
        viagem = uuid.uuid4()

        async def guardar(geracao: Geracao) -> Geracao:
            geracao.id = uuid.uuid4()
            geracao.data_pedido = _agora()
            return geracao

        geracoes.adicionar.side_effect = guardar
        saida = await servico.cadastrar(uuid.uuid4(), viagem, _cadastro())
        gravada = geracoes.adicionar.await_args.args[0]

        assert gravada.status_geracao == "pendente"
        assert gravada.id_da_viagem == viagem
        assert gravada.id_mensagem is None
        assert saida.origem == "planejamento_inicial"
        conversas.buscar_por_viagem.assert_not_called()
        propostas.pertence_a_viagem.assert_not_called()
        sessao.commit.assert_awaited_once()

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())
        assert geracoes.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_associar_mensagem_e_proposta_e_recusar_as_ausentes():
    async def executar() -> None:
        servico, sessao, _viagens, conversas, mensagens, propostas, geracoes = _servico()
        mensagem = uuid.uuid4()
        proposta = uuid.uuid4()

        async def guardar(geracao: Geracao) -> Geracao:
            geracao.id = uuid.uuid4()
            geracao.data_pedido = _agora()
            return geracao

        geracoes.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_mensagem=mensagem, id_proposta_gerada=proposta),
        )
        assert saida.id_mensagem == mensagem
        assert saida.id_proposta_gerada == proposta
        sessao.commit.assert_awaited_once()

        mensagens.pertence_a_conversa.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_mensagem=uuid.uuid4()),
            )
        mensagens.buscar_por_id.assert_not_called()

        mensagens.pertence_a_conversa.return_value = True
        conversas.buscar_por_viagem.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_mensagem=mensagem),
            )

        conversas.buscar_por_viagem.return_value = Conversa(id=uuid.uuid4(), id_da_viagem=uuid.uuid4())
        propostas.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_proposta_gerada=uuid.uuid4()),
            )
        propostas.buscar_por_id.assert_not_called()
        assert geracoes.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_proposta_repetida_e_erro_do_repositorio_nao_confirmam():
    async def executar() -> None:
        servico, sessao, _viagens, _conversas, _mensagens, _propostas, geracoes = _servico()
        ocupante = _geracao()
        geracoes.buscar_por_proposta.return_value = ocupante

        with pytest.raises(Conflito):
            await servico.cadastrar(
                uuid.uuid4(),
                ocupante.id_da_viagem,
                _cadastro(id_proposta_gerada=uuid.uuid4()),
            )
        geracoes.adicionar.assert_not_called()

        geracoes.buscar_por_proposta.return_value = None
        geracoes.adicionar.side_effect = IntegrityError("geracoes", {}, Exception("unica"))
        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())

        geracoes.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), limite=10)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_viagem_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, _conversas, _mensagens, _propostas, geracoes = _servico()
        atual = _geracao()
        geracoes.buscar_da_viagem.return_value = atual
        geracoes.listar.return_value = [atual]

        assert (
            await servico.buscar(uuid.uuid4(), atual.id_da_viagem, atual.id)
        ).status_geracao == "pendente"
        pagina = await servico.listar(uuid.uuid4(), atual.id_da_viagem, limite=10)
        assert [item.id for item in pagina] == [atual.id]
        geracoes.buscar_por_id.assert_not_called()

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), atual.id_da_viagem, atual.id)
        assert geracoes.pertence_a_viagem.await_count == 1
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_leitura_apresenta_como_interrompida_a_geracao_aberta_alem_da_janela_sem_gravar():
    # R4: presa em em_andamento (queda do processo); a leitura mostra status final e não grava.
    async def executar() -> None:
        servico, sessao, _viagens, _c, _m, _p, geracoes = _servico()
        antiga = datetime.now(timezone.utc) - timedelta(seconds=600)
        presa = _geracao(status_geracao="em_andamento", data_pedido=antiga, data_inicio=antiga)
        recente = datetime.now(timezone.utc) - timedelta(seconds=200)
        viva = _geracao(status_geracao="em_andamento", data_pedido=recente, data_inicio=recente)
        pronta = _geracao(status_geracao="concluida", data_pedido=antiga)
        do_assistente = _geracao(
            origem="ajuste_do_assistente", status_geracao="pendente", data_pedido=antiga
        )
        geracoes.listar.return_value = [presa, viva, pronta, do_assistente]
        geracoes.buscar_da_viagem.return_value = presa

        pagina = await servico.listar(uuid.uuid4(), presa.id_da_viagem, limite=10, janela_em_curso=480.0)
        assert [(g.status_geracao, g.codigo_erro) for g in pagina] == [
            ("falhou", "tentativa_interrompida"),
            ("em_andamento", None),
            ("concluida", None),
            ("pendente", None),
        ]
        um = await servico.buscar(uuid.uuid4(), presa.id_da_viagem, presa.id, janela_em_curso=480.0)
        assert (um.status_geracao, um.codigo_erro) == ("falhou", "tentativa_interrompida")
        sem_regra = await servico.buscar(uuid.uuid4(), presa.id_da_viagem, presa.id)
        assert sem_regra.status_geracao == "em_andamento"
        # só apresenta: a linha e a transação ficam como estavam
        assert presa.status_geracao == "em_andamento" and presa.codigo_erro is None
        sessao.commit.assert_not_called()
        geracoes.atualizar.assert_not_called()

    asyncio.run(executar())


def test_atualizar_troca_o_resultado_e_preserva_origem():
    async def executar() -> None:
        servico, sessao, viagens, _conversas, _mensagens, _propostas, geracoes = _servico()
        atual = _geracao(id_mensagem=uuid.uuid4(), id_proposta_gerada=uuid.uuid4())
        geracoes.buscar_da_viagem.return_value = atual
        geracoes.buscar_por_proposta.return_value = atual
        inicio = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)

        saida = await servico.atualizar(
            uuid.uuid4(),
            atual.id_da_viagem,
            atual.id,
            _atualizacao(
                status_geracao="concluida",
                data_inicio=inicio,
                data_fim=inicio,
            ),
        )

        assert atual.status_geracao == "concluida"
        assert atual.id_mensagem is None
        assert atual.id_proposta_gerada is None
        assert atual.origem == "planejamento_inicial"
        assert atual.data_pedido == _agora()
        assert saida.data_inicio == inicio
        sessao.commit.assert_awaited_once()

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                atual.id_da_viagem,
                atual.id,
                _atualizacao(status_geracao="falhou", codigo_erro="tempo_esgotado"),
            )
        assert geracoes.atualizar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, _conversas, _mensagens, _propostas, geracoes = _servico()
        atual = _geracao()
        geracoes.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), atual.id_da_viagem, atual.id)
        geracoes.excluir.assert_awaited_once_with(atual.id)
        assert not hasattr(servico, "_chamadas")
        sessao.commit.assert_awaited_once()

        geracoes.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), atual.id_da_viagem, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), atual.id_da_viagem, atual.id)

        assert geracoes.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())
