"""Acesso à tabela `confirmacoes`. Não abre sessão e não grava a transação."""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.confirmacao import Confirmacao


class ConfirmacaoRepository:
    """Consultas e gravações pendentes de `Confirmacao`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    `bloquear` trava a linha para a execução não acontecer duas vezes.
    """

    LIMITE_MAXIMO = 200

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def adicionar(self, confirmacao: Confirmacao) -> Confirmacao:
        self._sessao.add(confirmacao)
        await self._sessao.flush()
        return confirmacao

    async def atualizar(self, confirmacao: Confirmacao) -> Confirmacao:
        await self._sessao.flush()
        return confirmacao

    async def bloquear(self, identificador: uuid.UUID) -> Confirmacao | None:
        consulta = (
            select(Confirmacao)
            .where(Confirmacao.id == identificador)
            .with_for_update()
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def cancelar_pendentes(
        self,
        id_da_viagem: uuid.UUID,
        id_do_usuario: uuid.UUID,
        agora: datetime,
    ) -> int:
        """Cancela as pendentes da conta nesta viagem. Trava as linhas e não grava a transação."""

        consulta = (
            select(Confirmacao)
            .where(
                Confirmacao.id_da_viagem == id_da_viagem,
                Confirmacao.id_do_usuario == id_do_usuario,
                Confirmacao.situacao == "pendente",
            )
            .with_for_update()
        )
        linhas = list((await self._sessao.execute(consulta)).scalars().all())
        for linha in linhas:
            linha.situacao = "cancelada"
            linha.data_cancelamento = agora
        if linhas:
            await self._sessao.flush()
        return len(linhas)

    async def listar_pendentes(
        self,
        id_da_viagem: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> list[Confirmacao]:
        """Pendentes da viagem, da mais antiga à mais nova, até `LIMITE_MAXIMO` (AUD-35)."""

        consulta = (
            select(Confirmacao)
            .where(
                Confirmacao.id_da_viagem == id_da_viagem,
                Confirmacao.id_do_usuario == id_do_usuario,
                Confirmacao.situacao == "pendente",
            )
            .order_by(Confirmacao.data_criacao, Confirmacao.id)
            .limit(self.LIMITE_MAXIMO)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())
