"""Acesso à tabela `destinos`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.destino import Destino


class DestinoRepository:
    """Consultas e gravações pendentes de `Destino`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem e a busca da viagem filtram `id_da_viagem`. A ordem é
    `ordem_do_destino` e, no empate, `id`. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. `id_lugar` e `id_google_cidade` permanecem o
    que veio no objeto: este repositório não grava nem apaga `lugares`
    e não trata o Place ID como UUID interno.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Destino | None:
        return await self._sessao.get(Destino, identificador)

    async def buscar_da_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> Destino | None:
        consulta = select(Destino).where(
            Destino.id == identificador,
            Destino.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Destino]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Destino)
            .where(Destino.id_da_viagem == id_da_viagem)
            .order_by(Destino.ordem_do_destino, Destino.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Destino.id).where(Destino.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> bool:
        consulta = select(Destino.id).where(
            Destino.id == identificador,
            Destino.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, destino: Destino) -> Destino:
        self._sessao.add(destino)
        await self._sessao.flush()
        return destino

    async def atualizar(self, destino: Destino) -> Destino:
        await self._sessao.flush()
        return destino

    async def excluir(self, identificador: uuid.UUID) -> Destino | None:
        destino = await self.buscar_por_id(identificador)
        if destino is None:
            return None
        await self._sessao.delete(destino)
        await self._sessao.flush()
        return destino
