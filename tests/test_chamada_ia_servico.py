import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import RecursoNaoEncontrado
from app.esquemas.chamada_ia import (
    AtualizacaoDeChamadaIA,
    CadastroDeChamadaIA,
    ChamadaIASaida,
)
from app.modelos.chamada_ia import ChamadaIA
from app.persistencia import registrar_modelos
from app.servicos.chamada_ia import ChamadaIAServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, 12, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeChamadaIA:
    dados = {
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "modelo-gravado",
        "motivo": "gerar_roteiro",
        "resultado": "concluida",
        "data_inicio": _agora(),
    }
    dados.update(alteracoes)
    return CadastroDeChamadaIA(**dados)


def _atualizacao(**alteracoes) -> AtualizacaoDeChamadaIA:
    dados = {"resultado": "concluida"}
    dados.update(alteracoes)
    return AtualizacaoDeChamadaIA(**dados)


def _chamada(**alteracoes) -> ChamadaIA:
    dados = {
        "id": uuid.uuid4(),
        "id_geracao": uuid.uuid4(),
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "modelo-gravado",
        "motivo": "gerar_roteiro",
        "resultado": "falhou",
        "codigo_erro": "tempo_esgotado",
        "texto_enviado_para_ia": 12,
        "data_inicio": _agora(),
    }
    dados.update(alteracoes)
    return ChamadaIA(**dados)


def _servico() -> tuple[ChamadaIAServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = ChamadaIAServico(sessao)
    viagens = AsyncMock()
    geracoes = AsyncMock()
    chamadas = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    geracoes.pertence_a_viagem.return_value = True
    chamadas.pertence_a_geracao.return_value = True
    servico._viagens = viagens
    servico._geracoes = geracoes
    servico._chamadas = chamadas
    return servico, sessao, viagens, geracoes, chamadas


def test_contrato_restringe_codigos_consumo_e_campos_desconhecidos():
    assert _cadastro(motivo=" extrair_dados ").motivo == "extrair_dados"
    assert _cadastro(resultado="recusada").resultado == "recusada"
    assert _cadastro(esforco="  ").esforco is None
    assert _atualizacao(codigo_erro=" roteiro_recusado ").codigo_erro == "roteiro_recusado"
    assert _cadastro(custo_dolar=Decimal("999999.999999")).custo_dolar == Decimal("999999.999999")
    assert _cadastro(texto_enviado_para_ia=0).texto_enviado_para_ia == 0
    assert set(ChamadaIASaida.model_fields) == {
        "id",
        "id_geracao",
        "ordem_da_chamada",
        "fornecedor",
        "modelo",
        "esforco",
        "modo_de_raciocinio",
        "motivo",
        "resultado",
        "texto_enviado_para_ia",
        "texto_reusado",
        "texto_resposta",
        "custo_dolar",
        "codigo_erro",
        "data_inicio",
        "data_fim",
    }
    with pytest.raises(ValidationError):
        _cadastro(motivo="escrever")
    with pytest.raises(ValidationError):
        _cadastro(resultado="pendente")
    with pytest.raises(ValidationError):
        _cadastro(ordem_da_chamada=0)
    with pytest.raises(ValidationError):
        _cadastro(fornecedor="  ")
    with pytest.raises(ValidationError):
        _cadastro(modelo="")
    with pytest.raises(ValidationError):
        _cadastro(texto_reusado=-1)
    with pytest.raises(ValidationError):
        _cadastro(custo_dolar=Decimal("-0.01"))
    with pytest.raises(ValidationError):
        _cadastro(custo_dolar=Decimal("1000000"))
    with pytest.raises(ValidationError):
        _cadastro(custo_dolar=Decimal("0.0000001"))
    with pytest.raises(ValidationError):
        _atualizacao(codigo_erro="a pessoa escreveu isso")
    with pytest.raises(ValidationError):
        _cadastro(prompt="texto enviado ao modelo")
    with pytest.raises(ValidationError):
        _atualizacao(fornecedor="outro", data_inicio=_agora())
    with pytest.raises(ValidationError):
        CadastroDeChamadaIA(
            ordem_da_chamada=1,
            fornecedor="openai",
            modelo="modelo-gravado",
            motivo="gerar_roteiro",
            resultado="concluida",
        )


def test_cadastrar_grava_a_chamada_e_recusa_geracao_ausente():
    async def executar() -> None:
        servico, sessao, _viagens, geracoes, chamadas = _servico()
        geracao = uuid.uuid4()
        viagem = uuid.uuid4()
        inicio = _agora()

        async def guardar(chamada: ChamadaIA) -> ChamadaIA:
            chamada.id = uuid.uuid4()
            return chamada

        chamadas.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            uuid.uuid4(),
            viagem,
            geracao,
            _cadastro(
                ordem_da_chamada=2,
                esforco="baixo",
                texto_enviado_para_ia=20,
                custo_dolar=Decimal("0.015000"),
                data_inicio=inicio,
            ),
        )
        gravada = chamadas.adicionar.await_args.args[0]

        assert gravada.id_geracao == geracao
        assert gravada.ordem_da_chamada == 2
        assert gravada.fornecedor == "openai"
        assert gravada.modelo == "modelo-gravado"
        assert gravada.motivo == "gerar_roteiro"
        assert gravada.resultado == "concluida"
        assert gravada.data_inicio == inicio
        assert saida.id_geracao == geracao
        assert saida.custo_dolar == Decimal("0.015000")
        sessao.commit.assert_awaited_once()

        geracoes.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), viagem, uuid.uuid4(), _cadastro())
        assert chamadas.adicionar.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_cadastrar_recusa_viagem_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, geracoes, chamadas = _servico()
        viagens.pertence_ao_usuario.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _cadastro())

        geracoes.pertence_a_viagem.assert_not_called()
        chamadas.adicionar.assert_not_called()
        chamadas.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_geracao_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, geracoes, chamadas = _servico()
        atual = _chamada()
        chamadas.buscar_da_geracao.return_value = atual
        chamadas.listar.return_value = [atual]

        assert (
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)
        ).resultado == "falhou"
        pagina = await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, limite=10)
        assert [item.id for item in pagina] == [atual.id]
        chamadas.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

        chamadas.listar.return_value = []
        assert await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, limite=10) == []

        chamadas.buscar_da_geracao.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, uuid.uuid4())

        listagens = chamadas.listar.await_count
        geracoes.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), limite=10)
        assert chamadas.listar.await_count == listagens

        consultas = geracoes.pertence_a_viagem.await_count
        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)
        assert geracoes.pertence_a_viagem.await_count == consultas
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_troca_resultado_e_consumo_e_preserva_a_identidade():
    async def executar() -> None:
        servico, sessao, viagens, _geracoes, chamadas = _servico()
        atual = _chamada(esforco="baixo", modo_de_raciocinio="padrao", ordem_da_chamada=3)
        chamadas.buscar_da_geracao.return_value = atual
        fim = datetime(2026, 10, 30, 12, 1, tzinfo=timezone.utc)

        saida = await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_geracao,
            atual.id,
            _atualizacao(
                resultado="concluida",
                texto_enviado_para_ia=40,
                texto_reusado=8,
                texto_resposta=15,
                custo_dolar=Decimal("0.020000"),
                codigo_erro=None,
                data_fim=fim,
            ),
        )

        assert atual.resultado == "concluida"
        assert atual.texto_enviado_para_ia == 40
        assert atual.texto_reusado == 8
        assert atual.texto_resposta == 15
        assert atual.custo_dolar == Decimal("0.020000")
        assert atual.codigo_erro is None
        assert atual.data_fim == fim
        assert atual.ordem_da_chamada == 3
        assert atual.fornecedor == "openai"
        assert atual.modelo == "modelo-gravado"
        assert atual.motivo == "gerar_roteiro"
        assert atual.esforco == "baixo"
        assert atual.modo_de_raciocinio == "padrao"
        assert atual.data_inicio == _agora()
        assert atual.id_geracao == saida.id_geracao
        sessao.commit.assert_awaited_once()

        await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            atual.id_geracao,
            atual.id,
            _atualizacao(resultado="recusada"),
        )
        assert atual.texto_enviado_para_ia is None
        assert atual.custo_dolar is None
        assert atual.data_fim is None
        assert atual.fornecedor == "openai"
        assert sessao.commit.await_count == 2

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_geracao,
                atual.id,
                _atualizacao(resultado="falhou", codigo_erro="tempo_esgotado"),
            )
        assert chamadas.atualizar.await_count == 2
        assert chamadas.buscar_da_geracao.await_count == 2
        assert sessao.commit.await_count == 2

    asyncio.run(executar())


def test_excluir_a_propria_e_recusar_a_de_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, geracoes, chamadas = _servico()
        atual = _chamada()
        chamadas.excluir.return_value = atual

        await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)
        chamadas.excluir.assert_awaited_once_with(atual.id)
        assert not hasattr(servico, "_avisos")
        sessao.delete.assert_not_called()
        sessao.commit.assert_awaited_once()

        chamadas.pertence_a_geracao.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, uuid.uuid4())

        chamadas.pertence_a_geracao.return_value = True
        geracoes.pertence_a_viagem.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), atual.id)

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)

        assert chamadas.excluir.await_count == 1
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_do_repositorio_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, _geracoes, chamadas = _servico()
        atual = _chamada()
        chamadas.adicionar.side_effect = IntegrityError("chamadas_ia", {}, Exception("ordem"))
        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, _cadastro())

        chamadas.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, limite=0)

        chamadas.buscar_da_geracao.return_value = atual
        chamadas.atualizar.side_effect = IntegrityError("chamadas_ia", {}, Exception("check"))
        with pytest.raises(IntegrityError):
            await servico.atualizar(
                uuid.uuid4(),
                uuid.uuid4(),
                atual.id_geracao,
                atual.id,
                _atualizacao(),
            )

        chamadas.excluir.side_effect = IntegrityError("chamadas_ia", {}, Exception("fk"))
        with pytest.raises(IntegrityError):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)

        chamadas.excluir.side_effect = None
        chamadas.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), atual.id_geracao, atual.id)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
