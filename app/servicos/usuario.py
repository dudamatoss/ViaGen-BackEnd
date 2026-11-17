"""Regras da conta. O login confere a senha e emite o token. Não abre outra sessão."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import Conflito, CredenciaisInvalidas, NaoAutenticado, RecursoNaoEncontrado
from app.esquemas.usuario import (
    AcessoSaida,
    AtualizacaoDeUsuario,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioSaida,
)
from app.modelos.usuario import Usuario
from app.repositorios.usuario import UsuarioRepository
from app.senhas import conferir_senha, proteger_senha
from app.servicos.base import Servico, dependencia_do_servico
from app.tokens import criar_token_de_acesso

_hash_de_ausencia: str | None = None


class UsuarioServico(Servico):
    """Cadastro, login, consulta, atualização e exclusão da própria conta.

    A sessão chega pronta. O repositório é o `UsuarioRepository` dessa sessão.
    Gravação chama `concluir` uma vez. Leitura não grava. Não há listagem:
    o modelo não tem papel de administrador.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)

    async def cadastrar(self, dados: CadastroDeUsuario) -> UsuarioSaida:
        if await self._usuarios.existe_email(dados.email):
            raise Conflito()
        usuario = Usuario(
            nome_completo=dados.nome_completo,
            email=dados.email,
            telefone=dados.telefone,
            pais_onde_mora=dados.pais_onde_mora,
            caminho_da_foto=dados.caminho_da_foto,
            senha_protegida=proteger_senha(dados.senha),
            data_aceite_termos=dados.data_aceite_termos,
        )
        await self._usuarios.adicionar(usuario)
        await self.concluir()
        return _saida(usuario)

    async def autenticar(
        self,
        dados: CredenciaisDeAcesso,
        configuracao: Configuracao,
    ) -> AcessoSaida:
        """Confere e-mail e senha e devolve o token. Não grava o token nem a sessão."""

        _exigir_emissao_de_token(configuracao)
        usuario = await self._usuarios.buscar_por_email(dados.email)
        if usuario is None:
            _ocupar_conferencia(dados.senha)
            raise CredenciaisInvalidas()
        if not conferir_senha(dados.senha, usuario.senha_protegida):
            raise CredenciaisInvalidas()
        token = criar_token_de_acesso(usuario.id, configuracao, versao=usuario.versao_do_token)
        return AcessoSaida(
            token_de_acesso=token,
            tipo_do_token="Bearer",
            expira_em=configuracao.viagen_jwt_minutos * 60,
            usuario=_saida(usuario),
        )

    async def buscar_autenticado(self, identificador: uuid.UUID) -> UsuarioSaida:
        """Lê a conta do id assinado. Uma consulta. Ausência falha como autenticação."""

        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise NaoAutenticado()
        return _saida(usuario)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
    ) -> UsuarioSaida:
        _exigir_a_propria_conta(id_do_solicitante, identificador)
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        return _saida(usuario)

    async def buscar_por_email(
        self,
        id_do_solicitante: uuid.UUID,
        email: str,
    ) -> UsuarioSaida:
        identificador = await self._usuarios.buscar_id_por_email(email)
        if identificador is None or identificador != id_do_solicitante:
            raise RecursoNaoEncontrado()
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        return _saida(usuario)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
        dados: AtualizacaoDeUsuario,
    ) -> UsuarioSaida:
        _exigir_a_propria_conta(id_do_solicitante, identificador)
        usuario = await self._usuarios.buscar_por_id(identificador)
        if usuario is None:
            raise RecursoNaoEncontrado()
        if dados.foi_informado("email"):
            ocupante = await self._usuarios.buscar_id_por_email(dados.email)
            if ocupante is not None and ocupante != usuario.id:
                raise Conflito()
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(usuario)
        for campo, valor in alteracoes.items():
            setattr(usuario, campo, valor)
        usuario.data_atualizacao = datetime.now(timezone.utc)
        await self._usuarios.atualizar(usuario)
        await self.concluir()
        return _saida(usuario)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
    ) -> None:
        _exigir_a_propria_conta(id_do_solicitante, identificador)
        removido = await self._usuarios.excluir(identificador)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        identificador: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != identificador:
            return False
        return await self._usuarios.existe(identificador)


def _exigir_emissao_de_token(configuracao: Configuracao) -> None:
    """Descarta um token de prova. Segredo inutilizável falha antes da consulta."""

    criar_token_de_acesso(uuid.UUID(int=0), configuracao)


def _ocupar_conferencia(senha: str) -> None:
    """Confere um hash descartável quando a conta não existe. O resultado não autentica."""

    global _hash_de_ausencia
    if _hash_de_ausencia is None:
        _hash_de_ausencia = proteger_senha("ausencia-de-conta")
    conferir_senha(senha, _hash_de_ausencia)


def _exigir_a_propria_conta(id_do_solicitante: uuid.UUID, identificador: uuid.UUID) -> None:
    if id_do_solicitante != identificador:
        raise RecursoNaoEncontrado()


def _saida(usuario: Usuario) -> UsuarioSaida:
    return UsuarioSaida(
        id=usuario.id,
        nome_completo=usuario.nome_completo,
        email=usuario.email,
        telefone=usuario.telefone,
        pais_onde_mora=usuario.pais_onde_mora,
        caminho_da_foto=usuario.caminho_da_foto,
        data_aceite_termos=usuario.data_aceite_termos,
        data_criacao=usuario.data_criacao,
        data_atualizacao=usuario.data_atualizacao,
        versao_do_token=usuario.versao_do_token,
    )


obter_servico_de_usuario = dependencia_do_servico(UsuarioServico)
