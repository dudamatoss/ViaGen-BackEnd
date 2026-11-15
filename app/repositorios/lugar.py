"""Acesso à tabela `lugares`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.lugar import Lugar


class LugarRepository:
    """Consultas e gravações pendentes de `Lugar`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e
    `data_consulta` na inserção e para um conflito aparecer aqui, sem ser
    escondido.

    A listagem ordena por `data_consulta` e, no empate, `id`. Cada página
    pede de 1 a `LIMITE_MAXIMO` linhas. `id_google` é comparado como está
    gravado: a unicidade é a coluna, sem `lower`. Este repositório não
    grava viagens, destinos nem paradas e não avança `data_consulta` na
    alteração.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Lugar | None:
        return await self._sessao.get(Lugar, identificador)

    async def buscar_por_id_google(self, id_google: str) -> Lugar | None:
        consulta = select(Lugar).where(Lugar.id_google == id_google)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def buscar_por_ids_google(self, identificadores: list[str]) -> list[Lugar]:
        """Lugares já gravados com esses Place IDs. Lista vazia não consulta."""

        if not identificadores:
            return []
        consulta = select(Lugar).where(
            Lugar.id_google.in_(list(dict.fromkeys(identificadores)))
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def buscar_por_ids(self, identificadores: list[uuid.UUID]) -> list[Lugar]:
        """Lugares já apontados pela viagem. Lista vazia não consulta."""

        if not identificadores:
            return []
        consulta = select(Lugar).where(Lugar.id.in_(list(dict.fromkeys(identificadores))))
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar(self, *, limite: int, deslocamento: int) -> list[Lugar]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Lugar)
            .order_by(Lugar.data_consulta, Lugar.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Lugar.id).where(Lugar.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def ids_google_existentes(self, identificadores: list[str]) -> set[str]:
        """Códigos já gravados entre os informados. Lista vazia não consulta."""

        if not identificadores:
            return set()
        consulta = select(Lugar.id_google).where(
            Lugar.id_google.in_(list(dict.fromkeys(identificadores)))
        )
        resultado = await self._sessao.execute(consulta)
        return set(resultado.scalars().all())

    async def existe_id_google(self, id_google: str) -> bool:
        consulta = select(Lugar.id).where(Lugar.id_google == id_google)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, lugar: Lugar) -> Lugar:
        self._sessao.add(lugar)
        await self._sessao.flush()
        return lugar

    async def atualizar(self, lugar: Lugar) -> Lugar:
        await self._sessao.flush()
        return lugar

    async def excluir(self, identificador: uuid.UUID) -> Lugar | None:
        lugar = await self.buscar_por_id(identificador)
        if lugar is None:
            return None
        await self._sessao.delete(lugar)
        await self._sessao.flush()
        return lugar
