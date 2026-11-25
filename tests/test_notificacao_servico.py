import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.notificacao import (
    AtualizacaoDeNotificacao,
    CadastroDeNotificacao,
    NotificacaoSaida,
)
from app.modelos.notificacao import Notificacao
from app.persistencia import registrar_modelos
from app.servicos.notificacao import NotificacaoServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeNotificacao:
    dados = {
        "avisa_roteiro": False,
        "avisa_viagem": True,
        "avisa_novidades": True,
    }
    dados.update(alteracoes)
    return CadastroDeNotificacao(**dados)


def _atualizacao(**alteracoes) -> AtualizacaoDeNotificacao:
    dados = {
        "avisa_roteiro": True,
        "avisa_viagem": False,
        "avisa_novidades": False,
    }
    dados.update(alteracoes)
    return AtualizacaoDeNotificacao(**dados)


def _notificacao(**alteracoes) -> Notificacao:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "avisa_roteiro": True,
        "avisa_viagem": True,
        "avisa_novidades": False,
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Notificacao(**dados)


def _servico() -> tuple[NotificacaoServico, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = NotificacaoServico(sessao)
    usuarios = AsyncMock()
    notificacoes = AsyncMock()
    usuarios.existe.return_value = True
    notificacoes.existe.return_value = False
    servico._usuarios = usuarios
    servico._notificacoes = notificacoes
    return servico, sessao, usuarios, notificacoes


def test_contrato_guarda_os_tres_interruptores_e_recusa_campo_inventado():
    padrao = CadastroDeNotificacao()
    assert padrao.avisa_roteiro is True
    assert padrao.avisa_viagem is True
    assert padrao.avisa_novidades is False
    assert set(NotificacaoSaida.model_fields) == {
        "id_do_usuario",
        "avisa_roteiro",
        "avisa_viagem",
        "avisa_novidades",
        "data_atualizacao",
    }
    with pytest.raises(ValidationError):
        CadastroDeNotificacao(lida=True)
    with pytest.raises(ValidationError):
        CadastroDeNotificacao(tipo="push", prioridade="alta")
    parcial = AtualizacaoDeNotificacao(avisa_roteiro=True, avisa_viagem=True)
    assert parcial.campos_informados() == {"avisa_roteiro": True, "avisa_viagem": True}
    assert parcial.foi_informado("avisa_novidades") is False


def test_cadastrar_grava_a_linha_e_recusa_conta_inexistente_ou_duplicada():
    async def executar() -> None:
        servico, sessao, usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()

        async def guardar(notificacao: Notificacao) -> Notificacao:
            notificacao.data_atualizacao = _agora()
            return notificacao

        notificacoes.adicionar.side_effect = guardar
        saida = await servico.cadastrar(pessoa, pessoa, _cadastro())
        gravada = notificacoes.adicionar.await_args.args[0]

        assert gravada.id_do_usuario == pessoa
        assert gravada.avisa_roteiro is False
        assert gravada.avisa_viagem is True
        assert gravada.avisa_novidades is True
        assert saida.data_atualizacao == _agora()
        usuarios.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(pessoa, pessoa, _cadastro())

        usuarios.existe.return_value = True
        notificacoes.existe.return_value = True
        with pytest.raises(Conflito):
            await servico.cadastrar(pessoa, pessoa, CadastroDeNotificacao())

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), pessoa, _cadastro())

        assert notificacoes.adicionar.await_count == 1
        assert usuarios.existe.await_count == 3
        notificacoes.buscar_por_usuario.assert_not_called()
        sessao.commit.assert_awaited_once()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_a_propria_linha_e_a_ausencia():
    async def executar() -> None:
        servico, sessao, usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()
        atual = _notificacao(id_do_usuario=pessoa)
        notificacoes.buscar_por_usuario.return_value = atual

        encontrada = await servico.buscar(pessoa, pessoa)
        assert encontrada is not None
        assert encontrada.avisa_novidades is False
        pagina = await servico.listar(pessoa, pessoa)
        assert [item.id_do_usuario for item in pagina] == [pessoa]
        sessao.commit.assert_not_called()

        notificacoes.buscar_por_usuario.return_value = None
        assert await servico.buscar(pessoa, pessoa) is None
        assert await servico.listar(pessoa, pessoa) == []

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), pessoa)
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), pessoa)

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(pessoa, pessoa)
        assert notificacoes.buscar_por_usuario.await_count == 4
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_os_interruptores_e_recusa_a_linha_ausente():
    async def executar() -> None:
        servico, sessao, usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()
        atual = _notificacao(id_do_usuario=pessoa)
        notificacoes.buscar_por_usuario.return_value = atual

        saida = await servico.atualizar(pessoa, pessoa, _atualizacao())

        assert atual.avisa_roteiro is True
        assert atual.avisa_viagem is False
        assert atual.avisa_novidades is False
        assert atual.id_do_usuario == pessoa
        assert atual.data_atualizacao > _agora()
        assert saida.avisa_viagem is False
        notificacoes.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

        await servico.atualizar(
            pessoa,
            pessoa,
            AtualizacaoDeNotificacao(avisa_novidades=True),
        )
        assert atual.avisa_roteiro is True
        assert atual.avisa_viagem is False
        assert atual.avisa_novidades is True

        notificacoes.buscar_por_usuario.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, pessoa, _atualizacao())

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), pessoa, _atualizacao())

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, pessoa, _atualizacao())

        assert notificacoes.atualizar.await_count == 2
        assert notificacoes.buscar_por_usuario.await_count == 3
        assert sessao.commit.await_count == 2
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_linha_e_recusar_a_ausente_ou_alheia():
    async def executar() -> None:
        servico, sessao, usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()
        notificacoes.excluir.return_value = _notificacao(id_do_usuario=pessoa)

        await servico.excluir(pessoa, pessoa)
        notificacoes.excluir.assert_awaited_once_with(pessoa)
        usuarios.excluir.assert_not_called()
        sessao.commit.assert_awaited_once()

        notificacoes.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(pessoa, pessoa)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), pessoa)

        assert notificacoes.excluir.await_count == 2
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_erro_do_repositorio_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()
        notificacoes.adicionar.side_effect = IntegrityError(
            "notificacoes",
            {},
            Exception("duplicado"),
        )
        with pytest.raises(IntegrityError):
            await servico.cadastrar(pessoa, pessoa, _cadastro())

        notificacoes.buscar_por_usuario.return_value = _notificacao(id_do_usuario=pessoa)
        notificacoes.atualizar.side_effect = IntegrityError(
            "notificacoes",
            {},
            Exception("fk"),
        )
        with pytest.raises(IntegrityError):
            await servico.atualizar(pessoa, pessoa, _atualizacao())

        notificacoes.excluir.side_effect = IntegrityError("notificacoes", {}, Exception("fk"))
        with pytest.raises(IntegrityError):
            await servico.excluir(pessoa, pessoa)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_so_confirma_a_propria_conta():
    async def executar() -> None:
        servico, _sessao, _usuarios, notificacoes = _servico()
        pessoa = uuid.uuid4()
        notificacoes.existe.return_value = True

        assert await servico.existe(pessoa, pessoa) is True
        assert await servico.existe(uuid.uuid4(), pessoa) is False
        notificacoes.existe.assert_awaited_once_with(pessoa)

    asyncio.run(executar())


def test_listar_e_buscar_com_id_de_outra_conta_nao_consultam_o_registro():
    async def executar() -> None:
        servico, sessao, usuarios, notificacoes = _servico()

        for operacao in (servico.listar, servico.buscar):
            with pytest.raises(RecursoNaoEncontrado):
                await operacao(uuid.uuid4(), uuid.uuid4())

        usuarios.existe.assert_not_called()
        notificacoes.buscar_por_usuario.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())
