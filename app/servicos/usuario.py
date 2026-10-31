"""Regras da conta. Não autentica e não abre outra sessão."""

import hashlib
import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.usuario import AtualizacaoDeUsuario, CadastroDeUsuario, UsuarioSaida
from app.modelos.usuario import Usuario
from app.repositorios.usuario import UsuarioRepository
from app.servicos.base import Servico

_CUSTO_SCRYPT = 2**14


class UsuarioServico(Servico):
    """Cadastro, consulta, atualização e exclusão da própria conta.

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
            senha_protegida=_proteger_senha(dados.senha),
            data_aceite_termos=dados.data_aceite_termos,
        )
        await self._usuarios.adicionar(usuario)
        await self.concluir()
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
        ocupante = await self._usuarios.buscar_id_por_email(dados.email)
        if ocupante is not None and ocupante != usuario.id:
            raise Conflito()
        usuario.nome_completo = dados.nome_completo
        usuario.email = dados.email
        usuario.telefone = dados.telefone
        usuario.pais_onde_mora = dados.pais_onde_mora
        usuario.caminho_da_foto = dados.caminho_da_foto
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


def _exigir_a_propria_conta(id_do_solicitante: uuid.UUID, identificador: uuid.UUID) -> None:
    if id_do_solicitante != identificador:
        raise RecursoNaoEncontrado()


def _proteger_senha(senha: str) -> str:
    sal = secrets.token_bytes(16)
    derivado = hashlib.scrypt(
        senha.encode(),
        salt=sal,
        n=_CUSTO_SCRYPT,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${sal.hex()}${derivado.hex()}"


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
    )
