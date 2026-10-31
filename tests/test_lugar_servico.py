import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.lugar import AtualizacaoDeLugar, CadastroDeLugar, LugarSaida
from app.modelos.lugar import Lugar
from app.persistencia import registrar_modelos
from app.servicos.lugar import LugarServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeLugar:
    dados = {
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "tipo_busca": "busca_de_texto_no_google",
        "cidade": "Paris",
        "pais": "França",
        "sigla_do_pais": "FR",
    }
    dados.update(alteracoes)
    return CadastroDeLugar(**dados)


def _atualizar(**alteracoes) -> AtualizacaoDeLugar:
    dados = {
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "tipo_busca": "geocodificacao",
    }
    dados.update(alteracoes)
    return AtualizacaoDeLugar(**dados)


def _lugar(**alteracoes) -> Lugar:
    dados = {
        "id": uuid.uuid4(),
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "tipo_busca": "busca_de_texto_no_google",
        "cidade": "Paris",
        "pais": "França",
        "sigla_do_pais": "FR",
        "data_consulta": _agora(),
    }
    dados.update(alteracoes)
    return Lugar(**dados)


def _completar(lugar: Lugar) -> Lugar:
    lugar.id = lugar.id or uuid.uuid4()
    lugar.data_consulta = lugar.data_consulta or _agora()
    return lugar


def _servico() -> tuple[LugarServico, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = LugarServico(sessao)
    lugares = AsyncMock()
    lugares.existe_id_google.return_value = False
    servico._lugares = lugares
    return servico, sessao, lugares


def test_contrato_exige_codigo_e_coordenadas_juntas():
    assert _cadastro().tipo_busca == "busca_de_texto_no_google"
    assert _cadastro(cidade="  ").cidade is None
    assert _cadastro(sigla_do_pais="").sigla_do_pais is None
    lugar = _cadastro(latitude=Decimal("48.856613"), longitude=Decimal("2.352222"))
    assert lugar.latitude == Decimal("48.856613")
    assert set(LugarSaida.model_fields) == {
        "id",
        "id_google",
        "nome_do_lugar",
        "endereco_completo",
        "cidade",
        "pais",
        "sigla_do_pais",
        "latitude",
        "longitude",
        "tipo_busca",
        "data_consulta",
    }
    with pytest.raises(ValidationError):
        _cadastro(id_google="  ")
    with pytest.raises(ValidationError):
        _cadastro(tipo_busca="mapa")
    with pytest.raises(ValidationError):
        _cadastro(latitude=Decimal("48.8"))
    with pytest.raises(ValidationError):
        _cadastro(latitude=Decimal("91"), longitude=Decimal("0"))
    with pytest.raises(ValidationError):
        _cadastro(sigla_do_pais="FRA")


def test_cadastrar_grava_o_codigo_como_veio():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        lugares.adicionar.side_effect = _completar

        saida = await servico.cadastrar(_cadastro(id_google="ChIJ-Paris"))
        gravado = lugares.adicionar.await_args.args[0]

        assert gravado.id_google == "ChIJ-Paris"
        assert gravado.tipo_busca == "busca_de_texto_no_google"
        assert saida.nome_do_lugar == "Paris"
        assert saida.data_consulta == _agora()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_codigo_duplicado_nao_grava():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        lugares.existe_id_google.return_value = True

        with pytest.raises(Conflito):
            await servico.cadastrar(_cadastro())

        lugares.adicionar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        lugares.adicionar.side_effect = IntegrityError("lugares", {}, Exception("unico"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(_cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_id_e_por_codigo_do_google():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        atual = _lugar()
        lugares.buscar_por_id.return_value = atual
        lugares.buscar_por_id_google.return_value = atual

        assert (await servico.buscar(atual.id)).id_google == "google-paris"
        assert (await servico.buscar_por_id_google("google-paris")).id == atual.id

        lugares.buscar_por_id.return_value = None
        lugares.buscar_por_id_google.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4())
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar_por_id_google("ausente")
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listar_repassa_a_pagina_do_repositorio():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        atual = _lugar()
        lugares.listar.return_value = [atual]

        saida = await servico.listar(limite=2, deslocamento=20)
        assert [item.id for item in saida] == [atual.id]
        lugares.listar.assert_awaited_once_with(limite=2, deslocamento=20)

        lugares.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(limite=0)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_preserva_a_data_da_consulta_e_recusa_codigo_de_outro():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        atual = _lugar()
        lugares.buscar_por_id.return_value = atual
        lugares.buscar_por_id_google.return_value = atual

        saida = await servico.atualizar(
            atual.id,
            _atualizar(nome_do_lugar="Paris centro", cidade=None),
        )
        assert atual.nome_do_lugar == "Paris centro"
        assert atual.cidade is None
        assert atual.data_consulta == _agora()
        assert saida.tipo_busca == "geocodificacao"
        lugares.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

        outro = _lugar(id=uuid.uuid4(), id_google="google-roma")
        lugares.buscar_por_id_google.return_value = outro
        with pytest.raises(Conflito):
            await servico.atualizar(atual.id, _atualizar(id_google="google-roma"))
        assert atual.id_google == "google-paris"
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_excluir_o_livre_grava_e_o_referenciado_nao_confirma():
    async def executar() -> None:
        servico, sessao, lugares = _servico()
        atual = _lugar()
        lugares.excluir.return_value = atual

        await servico.excluir(atual.id)
        lugares.excluir.assert_awaited_once_with(atual.id)
        sessao.commit.assert_awaited_once()

        lugares.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4())

        lugares.excluir.side_effect = IntegrityError("lugares", {}, Exception("restrict"))
        with pytest.raises(IntegrityError):
            await servico.excluir(atual.id)

        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())
