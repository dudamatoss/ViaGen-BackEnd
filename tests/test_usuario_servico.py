import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import jwt
import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_CREDENCIAIS_INVALIDAS,
    MENSAGEM_NAO_AUTENTICADO,
    Conflito,
    CredenciaisInvalidas,
    NaoAutenticado,
    RecursoNaoEncontrado,
)
from app.esquemas.usuario import (
    AtualizacaoDeUsuario,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioSaida,
)
from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos
from app.senhas import proteger_senha
from app.servicos.usuario import UsuarioServico
from app.tokens import TokenInvalido, criar_token_de_acesso, ler_id_do_usuario

registrar_modelos()

_SENHA = "segredo-de-teste"
_HASH_ARGON2 = proteger_senha(_SENHA)
_SEGREDO_JWT = "c" * 32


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
        "versao_do_token": 0,
        "versao_dos_termos": "legado",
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
            usuario.versao_do_token = 0  # padrão do banco
            return usuario

        repositorio.adicionar.side_effect = guardar
        saida = await servico.cadastrar(_cadastro())
        gravado = repositorio.adicionar.await_args.args[0]

        assert gravado.senha_protegida != "segredo-de-teste"
        assert "segredo-de-teste" not in gravado.senha_protegida
        assert gravado.senha_protegida.startswith("$argon2")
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

        await servico.atualizar(
            pessoa.id,
            pessoa.id,
            AtualizacaoDeUsuario(nome_completo="Só o nome"),
        )
        assert pessoa.nome_completo == "Só o nome"
        assert pessoa.telefone == "81999990000"
        assert pessoa.email == "pessoa@exemplo.com"
        assert repositorio.buscar_id_por_email.await_count == 1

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
        pessoa = _usuario(senha_protegida=proteger_senha("segredo-de-teste"))
        outra = _usuario(email="outra@exemplo.com")
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.buscar_id_por_email.return_value = outra.id

        with pytest.raises(Conflito):
            await servico.atualizar(
                pessoa.id,
                pessoa.id,
                _atualizacao(email="Outra@Exemplo.com", senha_atual="segredo-de-teste"),
            )

        repositorio.atualizar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_conta_grava_e_a_ausente_nao():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(senha_protegida=proteger_senha("segredo-de-teste"))
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.excluir.return_value = pessoa

        await servico.excluir(pessoa.id, pessoa.id, "segredo-de-teste")
        repositorio.excluir.assert_awaited_once_with(pessoa.id)
        sessao.commit.assert_awaited_once()

        repositorio.buscar_por_id.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(pessoa.id, pessoa.id, "segredo-de-teste")

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), pessoa.id, "segredo-de-teste")

        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def _configuracao_jwt(**alteracoes: object) -> Configuracao:
    dados: dict[str, object] = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "",
        "viagen_jwt_segredo": _SEGREDO_JWT,
        "viagen_jwt_minutos": 30,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def _credenciais(**alteracoes: object) -> CredenciaisDeAcesso:
    dados: dict[str, object] = {"email": "pessoa@exemplo.com", "senha": _SENHA}
    dados.update(alteracoes)
    return CredenciaisDeAcesso(**dados)


def test_autenticar_emite_token_valido_sem_gravar_nem_devolver_senha():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(senha_protegida=_HASH_ARGON2)
        repositorio.buscar_por_email.return_value = pessoa
        configuracao = _configuracao_jwt(viagen_jwt_minutos=5)

        acesso = await servico.autenticar(
            _credenciais(email="Pessoa@Exemplo.com"),
            configuracao,
        )

        assert acesso.tipo_do_token == "Bearer"
        assert acesso.expira_em == 300
        assert acesso.usuario.id == pessoa.id
        assert acesso.usuario.email == pessoa.email
        assert "senha" not in acesso.model_dump()
        assert "senha_protegida" not in acesso.usuario.model_dump()
        assert _SENHA not in str(acesso.para_json())
        assert _SENHA not in acesso.token_de_acesso
        assert pessoa.email not in acesso.token_de_acesso
        assert _SEGREDO_JWT not in acesso.token_de_acesso
        assert ler_id_do_usuario(acesso.token_de_acesso, configuracao) == pessoa.id
        conteudo = jwt.decode(
            acesso.token_de_acesso,
            _SEGREDO_JWT,
            algorithms=["HS256"],
            audience=configuracao.viagen_jwt_audiencia,
            options={"require": ["exp", "iat", "sub", "ver", "iss", "aud", "jti"]},
        )
        assert set(conteudo) == {"sub", "iat", "exp", "ver", "iss", "aud", "jti"}
        assert conteudo["ver"] == pessoa.versao_do_token
        assert conteudo["iss"] == configuracao.viagen_jwt_emissor
        assert conteudo["sub"] == str(pessoa.id)
        assert conteudo["exp"] - conteudo["iat"] == 300
        assert jwt.get_unverified_header(acesso.token_de_acesso)["alg"] == "HS256"
        repositorio.buscar_por_email.assert_awaited_once_with("Pessoa@Exemplo.com")
        repositorio.buscar_id_por_email.assert_not_called()
        repositorio.adicionar.assert_not_called()
        repositorio.atualizar.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.add.assert_not_called()

        expirado = criar_token_de_acesso(
            pessoa.id,
            configuracao,
            agora=datetime.now(timezone.utc) - timedelta(seconds=301),
        )
        with pytest.raises(TokenInvalido):
            ler_id_do_usuario(expirado, configuracao)

    asyncio.run(executar())


def test_autenticar_aceita_hash_scrypt_ja_gravado():
    async def executar() -> None:
        sal = bytes.fromhex("00112233445566778899aabbccddeeff")
        derivado = hashlib.scrypt(_SENHA.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(senha_protegida=f"scrypt${sal.hex()}${derivado.hex()}")
        repositorio.buscar_por_email.return_value = pessoa

        acesso = await servico.autenticar(_credenciais(), _configuracao_jwt())

        assert ler_id_do_usuario(acesso.token_de_acesso, _configuracao_jwt()) == pessoa.id
        assert "scrypt" not in str(acesso.para_json())
        assert _SENHA not in str(acesso.para_json())
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_credenciais_incorretas_usam_a_mesma_recusa_e_nao_gravam(caplog):
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(senha_protegida=_HASH_ARGON2)
        configuracao = _configuracao_jwt()
        repositorio.buscar_por_email.return_value = pessoa

        with caplog.at_level(logging.DEBUG):
            with pytest.raises(CredenciaisInvalidas) as senha_errada:
                await servico.autenticar(
                    _credenciais(senha="outra-frase-de-teste"),
                    configuracao,
                )

            repositorio.buscar_por_email.return_value = None
            with pytest.raises(CredenciaisInvalidas) as ausente:
                await servico.autenticar(
                    _credenciais(email="ausente@exemplo.com"),
                    configuracao,
                )

        assert str(senha_errada.value) == str(ausente.value) == MENSAGEM_CREDENCIAIS_INVALIDAS
        assert "outra-frase-de-teste" not in str(senha_errada.value)
        assert "ausente@exemplo.com" not in str(ausente.value)
        assert "outra-frase-de-teste" not in caplog.text
        assert "ausente@exemplo.com" not in caplog.text
        assert _HASH_ARGON2 not in caplog.text
        sessao.commit.assert_not_called()
        repositorio.adicionar.assert_not_called()

    asyncio.run(executar())


def test_segredo_ausente_nao_consulta_a_conta_nem_grava():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()

        with pytest.raises(TokenInvalido):
            await servico.autenticar(_credenciais(), _configuracao_jwt(viagen_jwt_segredo=""))

        repositorio.buscar_por_email.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_falha_de_persistencia_no_login_nao_confirma_e_nao_emite_token():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        repositorio.buscar_por_email.side_effect = OperationalError(
            "SELECT email FROM usuarios",
            {"email": "pessoa@exemplo.com"},
            Exception("connection refused"),
        )

        with pytest.raises(OperationalError):
            await servico.autenticar(_credenciais(), _configuracao_jwt())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_autenticado_devolve_a_conta_sem_senha_e_a_ausente_falha():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        pessoa = _usuario(senha_protegida=_HASH_ARGON2)
        repositorio.buscar_por_id.return_value = pessoa

        saida = await servico.buscar_autenticado(pessoa.id)

        assert saida.id == pessoa.id
        assert saida.email == pessoa.email
        assert "senha" not in saida.model_dump()
        assert "senha_protegida" not in saida.model_dump()
        assert _SENHA not in str(saida.para_json())
        assert _HASH_ARGON2 not in str(saida.para_json())
        repositorio.buscar_por_id.assert_awaited_once_with(pessoa.id)
        repositorio.buscar_por_email.assert_not_called()
        sessao.commit.assert_not_called()

        repositorio.buscar_por_id.return_value = None
        with pytest.raises(NaoAutenticado) as ausente:
            await servico.buscar_autenticado(pessoa.id)

        assert str(ausente.value) == MENSAGEM_NAO_AUTENTICADO
        assert pessoa.email not in str(ausente.value)
        assert sessao.commit.await_count == 0

    asyncio.run(executar())


def test_falha_de_persistencia_ao_carregar_a_conta_autenticada_nao_confirma():
    async def executar() -> None:
        servico, sessao, repositorio = _servico()
        repositorio.buscar_por_id.side_effect = OperationalError(
            "SELECT * FROM usuarios",
            {},
            Exception("connection refused"),
        )

        with pytest.raises(OperationalError):
            await servico.buscar_autenticado(uuid.uuid4())

        sessao.commit.assert_not_called()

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
