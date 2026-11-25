import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.modelos.configuracao import Configuracao
from app.persistencia import registrar_modelos
from app.servicos.configuracao import ConfiguracaoServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "idioma": "pt-BR",
        "aparencia_da_tela": "sistema",
        "tamanho_da_fonte": "padrao",
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Configuracao(**dados)


def _servico() -> tuple[ConfiguracaoServico, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = ConfiguracaoServico(sessao)
    usuarios = AsyncMock()
    configuracoes = AsyncMock()
    usuarios.existe.return_value = True
    configuracoes.existe.return_value = False
    servico._usuarios = usuarios
    servico._configuracoes = configuracoes
    return servico, sessao, usuarios, configuracoes


def test_cadastrar_grava_os_padroes_e_recusa_codigo_fora_do_banco():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()

        async def guardar(configuracao: Configuracao) -> Configuracao:
            configuracao.data_atualizacao = _agora()
            return configuracao

        configuracoes.adicionar.side_effect = guardar
        salva = await servico.cadastrar(pessoa, pessoa)
        gravada = configuracoes.adicionar.await_args.args[0]

        assert gravada.id_do_usuario == pessoa
        assert gravada.idioma == "pt-BR"
        assert gravada.aparencia_da_tela == "sistema"
        assert salva.data_atualizacao == _agora()
        usuarios.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

        escura = await servico.cadastrar(
            pessoa,
            pessoa,
            idioma=" pt-BR ",
            aparencia_da_tela=" escuro ",
        )
        assert escura.idioma == "pt-BR"
        assert escura.aparencia_da_tela == "escuro"

        with pytest.raises(ValueError):
            await servico.cadastrar(pessoa, pessoa, idioma="en")
        with pytest.raises(ValueError):
            await servico.cadastrar(pessoa, pessoa, aparencia_da_tela="Claro")

        assert configuracoes.adicionar.await_count == 2
        assert sessao.commit.await_count == 2
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_recusa_conta_inexistente_duplicada_ou_alheia():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(pessoa, pessoa)

        usuarios.existe.return_value = True
        configuracoes.existe.return_value = True
        with pytest.raises(Conflito):
            await servico.cadastrar(pessoa, pessoa, aparencia_da_tela="claro")

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), pessoa)

        configuracoes.adicionar.assert_not_called()
        configuracoes.buscar_por_usuario.assert_not_called()
        assert usuarios.existe.await_count == 2
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_pelo_identificador_da_conta_e_a_ausencia():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()
        atual = _configuracao(id_do_usuario=pessoa, aparencia_da_tela="claro")
        configuracoes.buscar_por_usuario.return_value = atual

        encontrada = await servico.buscar(pessoa, pessoa)
        do_usuario = await servico.buscar_do_usuario(pessoa, pessoa)
        assert encontrada is not None
        assert do_usuario is not None
        assert encontrada.id_do_usuario == atual.id_do_usuario
        assert do_usuario.id_do_usuario == atual.id_do_usuario
        assert encontrada.aparencia_da_tela == "claro"
        sessao.commit.assert_not_called()

        configuracoes.buscar_por_usuario.return_value = None
        assert await servico.buscar(pessoa, pessoa) is None
        assert await servico.buscar_do_usuario(pessoa, pessoa) is None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), pessoa)
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar_do_usuario(uuid.uuid4(), pessoa)

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(pessoa, pessoa)
        assert configuracoes.buscar_por_usuario.await_count == 4
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_idioma_e_aparencia_e_recusa_a_linha_ausente():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()
        atual = _configuracao(id_do_usuario=pessoa)
        configuracoes.buscar_por_usuario.return_value = atual

        saida = await servico.atualizar(
            pessoa,
            pessoa,
            idioma="pt-BR",
            aparencia_da_tela="escuro",
        )

        assert atual.idioma == "pt-BR"
        assert atual.aparencia_da_tela == "escuro"
        assert atual.id_do_usuario == pessoa
        assert atual.data_atualizacao > _agora()
        assert saida.aparencia_da_tela == "escuro"
        configuracoes.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

        with pytest.raises(ValueError):
            await servico.atualizar(pessoa, pessoa, idioma="en-US", aparencia_da_tela="sistema")
        assert atual.idioma == "pt-BR"
        assert configuracoes.atualizar.await_count == 1

        configuracoes.buscar_por_usuario.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="claro")

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), pessoa, idioma="pt-BR", aparencia_da_tela="claro")

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="claro")

        assert configuracoes.buscar_por_usuario.await_count == 3
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_linha_e_recusar_a_ausente_ou_alheia():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()
        configuracoes.excluir.return_value = _configuracao(id_do_usuario=pessoa)

        await servico.excluir(pessoa, pessoa)
        configuracoes.excluir.assert_awaited_once_with(pessoa)
        usuarios.excluir.assert_not_called()
        sessao.commit.assert_awaited_once()

        configuracoes.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(pessoa, pessoa)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), pessoa)

        assert configuracoes.excluir.await_count == 2
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_so_confirma_a_propria_conta():
    async def executar() -> None:
        servico, _sessao, _usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()
        configuracoes.existe.return_value = True

        assert await servico.existe(pessoa, pessoa) is True
        assert await servico.existe(uuid.uuid4(), pessoa) is False
        configuracoes.existe.assert_awaited_once_with(pessoa)

    asyncio.run(executar())


def test_erro_do_repositorio_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()
        configuracoes.adicionar.side_effect = IntegrityError(
            "configuracoes",
            {},
            Exception("duplicado"),
        )
        with pytest.raises(IntegrityError):
            await servico.cadastrar(pessoa, pessoa)

        configuracoes.buscar_por_usuario.return_value = _configuracao(id_do_usuario=pessoa)
        configuracoes.atualizar.side_effect = IntegrityError(
            "configuracoes",
            {},
            Exception("check"),
        )
        with pytest.raises(IntegrityError):
            await servico.atualizar(pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="sistema")

        configuracoes.excluir.side_effect = IntegrityError("configuracoes", {}, Exception("fk"))
        with pytest.raises(IntegrityError):
            await servico.excluir(pessoa, pessoa)

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_tamanho_da_fonte_padrao_no_cadastro_e_conservado_ou_trocado_na_atualizacao():
    async def executar() -> None:
        servico, _sessao, _usuarios, configuracoes = _servico()
        pessoa = uuid.uuid4()

        async def guardar(configuracao: Configuracao) -> Configuracao:
            configuracao.data_atualizacao = _agora()
            return configuracao

        configuracoes.adicionar.side_effect = guardar
        padrao = await servico.cadastrar(pessoa, pessoa)
        assert padrao.tamanho_da_fonte == "padrao"
        grande = await servico.cadastrar(pessoa, pessoa, tamanho_da_fonte="grande")
        assert grande.tamanho_da_fonte == "grande"
        with pytest.raises(ValueError):
            await servico.cadastrar(pessoa, pessoa, tamanho_da_fonte="enorme")

        atual = _configuracao(id_do_usuario=pessoa, tamanho_da_fonte="grande")
        configuracoes.buscar_por_usuario.return_value = atual
        mantida = await servico.atualizar(pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="claro")
        assert mantida.tamanho_da_fonte == "grande" and atual.tamanho_da_fonte == "grande"
        trocada = await servico.atualizar(
            pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="claro", tamanho_da_fonte="pequeno"
        )
        assert trocada.tamanho_da_fonte == "pequeno"
        with pytest.raises(ValueError):
            await servico.atualizar(
                pessoa, pessoa, idioma="pt-BR", aparencia_da_tela="claro", tamanho_da_fonte="enorme"
            )
        assert atual.tamanho_da_fonte == "pequeno"

    asyncio.run(executar())


def test_buscar_com_id_de_outra_conta_nao_consulta_o_registro():
    async def executar() -> None:
        servico, sessao, usuarios, configuracoes = _servico()

        for operacao in (servico.buscar, servico.buscar_do_usuario):
            with pytest.raises(RecursoNaoEncontrado):
                await operacao(uuid.uuid4(), uuid.uuid4())

        usuarios.existe.assert_not_called()
        configuracoes.buscar_por_usuario.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())
