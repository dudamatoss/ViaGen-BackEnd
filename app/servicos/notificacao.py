"""Regras dos interruptores de aviso. Não abre outra sessão e não envia aviso."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.notificacao import (
    AtualizacaoDeNotificacao,
    CadastroDeNotificacao,
    NotificacaoSaida,
)
from app.modelos.notificacao import Notificacao
from app.repositorios.notificacao import NotificacaoRepository
from app.repositorios.usuario import UsuarioRepository
from app.servicos.base import Servico


class NotificacaoServico(Servico):
    """Uma linha opcional por conta. Quem pede só alcança a própria.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A chave é `id_do_usuario`.
    O cadastro da conta não cria esta linha. Esta camada não envia
    e-mail nem aviso para o aparelho.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)
        self._notificacoes = self.na_sessao(NotificacaoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        dados: CadastroDeNotificacao,
    ) -> NotificacaoSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        if await self._notificacoes.existe(id_do_usuario):
            raise Conflito()
        notificacao = Notificacao(
            id_do_usuario=id_do_usuario,
            avisa_roteiro=dados.avisa_roteiro,
            avisa_viagem=dados.avisa_viagem,
            avisa_novidades=dados.avisa_novidades,
        )
        await self._notificacoes.adicionar(notificacao)
        await self.concluir()
        return _saida(notificacao)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> NotificacaoSaida | None:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        notificacao = await self._notificacoes.buscar_por_usuario(id_do_usuario)
        if notificacao is None:
            return None
        return _saida(notificacao)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> list[NotificacaoSaida]:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        notificacao = await self._notificacoes.buscar_por_usuario(id_do_usuario)
        if notificacao is None:
            return []
        return [_saida(notificacao)]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        dados: AtualizacaoDeNotificacao,
    ) -> NotificacaoSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        notificacao = await self._notificacoes.buscar_por_usuario(id_do_usuario)
        if notificacao is None:
            raise RecursoNaoEncontrado()
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(notificacao)
        for campo, valor in alteracoes.items():
            setattr(notificacao, campo, valor)
        notificacao.data_atualizacao = datetime.now(timezone.utc)
        await self._notificacoes.atualizar(notificacao)
        await self.concluir()
        return _saida(notificacao)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        removida = await self._notificacoes.excluir(id_do_usuario)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != id_do_usuario:
            return False
        return await self._notificacoes.existe(id_do_usuario)

    async def _exigir_a_propria_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        if not await self._usuarios.existe(id_do_usuario):
            raise RecursoNaoEncontrado()


def _recusar_outra_conta(id_do_solicitante: uuid.UUID, id_do_usuario: uuid.UUID) -> None:
    if id_do_solicitante != id_do_usuario:
        raise RecursoNaoEncontrado()


def _saida(notificacao: Notificacao) -> NotificacaoSaida:
    return NotificacaoSaida(
        id_do_usuario=notificacao.id_do_usuario,
        avisa_roteiro=notificacao.avisa_roteiro,
        avisa_viagem=notificacao.avisa_viagem,
        avisa_novidades=notificacao.avisa_novidades,
        data_atualizacao=notificacao.data_atualizacao,
    )
