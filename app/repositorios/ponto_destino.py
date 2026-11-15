"""Acesso à tabela `pontos_destino`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.ponto_destino import PontoDestino


class PontoDestinoRepository:
    """Consultas e gravações pendentes das seleções de um destino.

    A sessão chega pronta. Os métodos não chamam `commit`. `id_google`
    permanece o Place ID recebido: este repositório não grava `lugares`.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def listar_dos_destinos(
        self,
        ids_dos_destinos: list[uuid.UUID],
    ) -> list[PontoDestino]:
        if not ids_dos_destinos:
            return []
        consulta = (
            select(PontoDestino)
            .where(PontoDestino.id_do_destino.in_(ids_dos_destinos))
            .order_by(PontoDestino.id_do_destino, PontoDestino.ordem, PontoDestino.id)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def substituir(
        self,
        id_do_destino: uuid.UUID,
        pontos: list[PontoDestino],
    ) -> list[PontoDestino]:
        await self._sessao.execute(
            delete(PontoDestino).where(PontoDestino.id_do_destino == id_do_destino)
        )
        await self._sessao.flush()
        for ponto in pontos:
            self._sessao.add(ponto)
        await self._sessao.flush()
        return pontos
