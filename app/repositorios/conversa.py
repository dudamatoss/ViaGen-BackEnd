"""Acesso à tabela `conversas`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.conversa import Conversa


class ConversaRepository:
    """Consultas e gravações pendentes de `Conversa`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e as
    datas na inserção e para um conflito aparecer aqui, sem ser escondido.

    `id_da_viagem` é único: zero ou uma conversa por viagem. Este
    repositório não abre conversa ao gravar a viagem, não grava mensagens
    e não avança `data_atualizacao` na alteração.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Conversa | None:
        return await self._sessao.get(Conversa, identificador)

    async def buscar_por_viagem(self, id_da_viagem: uuid.UUID) -> Conversa | None:
        consulta = select(Conversa).where(Conversa.id_da_viagem == id_da_viagem)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def bloquear_da_viagem(self, id_da_viagem: uuid.UUID) -> Conversa | None:
        """Trava a conversa desta viagem até o fim da transação."""

        consulta = (
            select(Conversa)
            .where(Conversa.id_da_viagem == id_da_viagem)
            .with_for_update()
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Conversa.id).where(Conversa.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def existe_da_viagem(self, id_da_viagem: uuid.UUID) -> bool:
        consulta = select(Conversa.id).where(Conversa.id_da_viagem == id_da_viagem)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, conversa: Conversa) -> Conversa:
        self._sessao.add(conversa)
        await self._sessao.flush()
        return conversa

    async def atualizar(self, conversa: Conversa) -> Conversa:
        await self._sessao.flush()
        return conversa

    async def excluir(self, identificador: uuid.UUID) -> Conversa | None:
        conversa = await self.buscar_por_id(identificador)
        if conversa is None:
            return None
        await self._sessao.delete(conversa)
        await self._sessao.flush()
        return conversa
