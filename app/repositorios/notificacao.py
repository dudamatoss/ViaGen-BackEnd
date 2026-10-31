"""Acesso à tabela `notificacoes`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.notificacao import Notificacao


class NotificacaoRepository:
    """Consultas e gravações pendentes de `Notificacao`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher
    `data_atualizacao` na inserção e para um conflito aparecer aqui, sem
    ser escondido.

    A chave é `id_do_usuario`: zero ou uma linha por conta. Linha ausente
    devolve `None` ou `False`. Uma segunda linha ou uma conta que não
    existe falham no `flush`. Este repositório não envia aviso e não
    avança `data_atualizacao` na alteração.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_usuario(self, id_do_usuario: uuid.UUID) -> Notificacao | None:
        return await self._sessao.get(Notificacao, id_do_usuario)

    async def existe(self, id_do_usuario: uuid.UUID) -> bool:
        consulta = select(Notificacao.id_do_usuario).where(
            Notificacao.id_do_usuario == id_do_usuario
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, notificacao: Notificacao) -> Notificacao:
        self._sessao.add(notificacao)
        await self._sessao.flush()
        return notificacao

    async def atualizar(self, notificacao: Notificacao) -> Notificacao:
        await self._sessao.flush()
        return notificacao

    async def excluir(self, id_do_usuario: uuid.UUID) -> Notificacao | None:
        notificacao = await self.buscar_por_usuario(id_do_usuario)
        if notificacao is None:
            return None
        await self._sessao.delete(notificacao)
        await self._sessao.flush()
        return notificacao
