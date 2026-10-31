import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.usuario import AtualizacaoDeUsuario, CadastroDeUsuario, UsuarioSaida
from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos
from app.servicos.usuario import UsuarioServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeUsuario:
    dados = {
        "nome_completo": "Pessoa de teste",
        "email": "pessoa@exemplo.com",
        "senha": "segredo-de-teste",
        "data_aceite_termos": _agora(),
    }
    dados.update(alteracoes)
    return CadastroDeUsuario(**dados)


def _atualizacao(**alteracoes) -> AtualizacaoDeUsuario:
    dados = {
        "nome_completo": "Pessoa atualizada",
        "email": "pessoa@exemplo.com",
        "telefone": "81999990000",
        "pais_onde_mora": "Brasil",
        "caminho_da_foto": "fotos/pessoa",
    }
    dados.update(alteracoes)
    return AtualizacaoDeUsuario(**dados)


def _usuario(**alteracoes) -> Usuario:
    dados = {
        "id": uuid.uuid4(),
        "nome_completo": "Pessoa de teste",
        "email": "pessoa@exemplo.com",
        "senha_protegida": "scrypt$sal$derivado",
        "data_aceite_termos": _agora(),
        "data_criacao": _agora(),
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Usuario(**dados)


def _servico() -> tuple[UsuarioServico, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = UsuarioServico(sessao)
    repositorio = AsyncMock()
    servico._usuarios = repositorio
    return servico, sessao, repositorio


def test_contrato_de_saida_nao_tem_senha_nem_hash():
    assert "senha" not in UsuarioSaida.model_fields
    assert "senha_protegida" not in UsuarioSaida.model_fields


def test_cadastro_rejeita_nome_vazio_e_atualizacao_rejeita_senha():
    with pytest.raises(ValidationError):
        _cadastro(nome_completo="  ")
    with pytest.raises(ValidationError):
        AtualizacaoDeUsuario(
            nome_completo="Pessoa",
            email="pessoa@exemplo.com",
            senha="outra-senha",
        )


def test_cadastrar_grava_hash_e_nao_devolve_a_senha():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        repositorio.existe_email.return_value = False

        async def guardar(usuario: Usuario) -> Usuario:
            usuario.id = uuid.uuid4()
            usuario.data_criacao = _agora()
            usuario.data_atualizacao = _agora()
            return usuario

        repositorio.adicionar.side_effect = guardar
        saida = await servico.cadastrar(_cadastro())
        gravado = repositorio.adicionar.await_args.args[0]

        assert gravado.senha_protegida != "segredo-de-teste"
        assert "segredo-de-teste" not in gravado.senha_protegida
        assert gravado.senha_protegida.startswith("scrypt$")
        assert saida.email == "pessoa@exemplo.com"
        assert "senha" not in saida.model_dump()
        assert "segredo-de-teste" not in str(saida.model_dump())
        sessao.commit.assert_awaited_once()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_com_email_duplicado_nao_grava():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        repositorio.existe_email.return_value = True

        with pytest.raises(Conflito):
            await servico.cadastrar(_cadastro(email="Pessoa@Exemplo.com"))

        repositorio.existe_email.assert_awaited_once_with("Pessoa@Exemplo.com")
        repositorio.adicionar.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        repositorio.existe_email.return_value = False
        repositorio.adicionar.side_effect = IntegrityError("usuarios", {}, Exception("duplicado"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(_cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_id_existente_e_inexistente():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario()
        repositorio.buscar_por_id.return_value = pessoa

        saida = await servico.buscar(pessoa.id, pessoa.id)
        assert saida.id == pessoa.id
        assert "senha_protegida" not in saida.model_dump()

        repositorio.buscar_por_id.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(pessoa.id, pessoa.id)

        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_com_id_de_outra_conta_nao_consulta_o_registro():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4())

        repositorio.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_por_email_ignora_maiusculas_e_esconde_outra_conta():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(email="pessoa@exemplo.com")
        repositorio.buscar_id_por_email.return_value = pessoa.id
        repositorio.buscar_por_id.return_value = pessoa

        saida = await servico.buscar_por_email(pessoa.id, "PESSOA@exemplo.com")
        assert saida.id == pessoa.id
        repositorio.buscar_id_por_email.assert_awaited_with("PESSOA@exemplo.com")
        repositorio.buscar_por_email.assert_not_called()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar_por_email(uuid.uuid4(), "PESSOA@exemplo.com")
        assert repositorio.buscar_por_id.await_count == 1

        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_grava_os_dados_cadastrais_e_preserva_o_hash():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario()
        hash_original = pessoa.senha_protegida
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.buscar_id_por_email.return_value = pessoa.id

        saida = await servico.atualizar(pessoa.id, pessoa.id, _atualizacao())

        assert saida.nome_completo == "Pessoa atualizada"
        assert saida.telefone == "81999990000"
        assert pessoa.senha_protegida == hash_original
        assert pessoa.data_atualizacao > _agora()
        repositorio.atualizar.assert_awaited_once_with(pessoa)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_conta_inexistente_ou_de_outro_nao_grava():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario()
        repositorio.buscar_por_id.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa.id, pessoa.id, _atualizacao())

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), pessoa.id, _atualizacao())

        repositorio.atualizar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_para_email_de_outra_conta_nao_grava():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario()
        outra = _usuario(email="outra@exemplo.com")
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.buscar_id_por_email.return_value = outra.id

        with pytest.raises(Conflito):
            await servico.atualizar(
                pessoa.id,
                pessoa.id,
                _atualizacao(email="Outra@Exemplo.com"),
            )

        repositorio.atualizar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_conta_grava_e_a_ausente_nao():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario()
        repositorio.excluir.return_value = pessoa

        await servico.excluir(pessoa.id, pessoa.id)
        repositorio.excluir.assert_awaited_once_with(pessoa.id)
        sessao.commit.assert_awaited_once()

        repositorio.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(pessoa.id, pessoa.id)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), pessoa.id)

        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_so_confirma_a_propria_conta():
    async def executar() -> None:
        servico, _sessao, repositorio = _servico()
        pessoa = _usuario()
        repositorio.existe.return_value = True

        assert await servico.existe(pessoa.id, pessoa.id) is True
        assert await servico.existe(uuid.uuid4(), pessoa.id) is False
        repositorio.existe.assert_awaited_once_with(pessoa.id)

    asyncio.run(executar())
