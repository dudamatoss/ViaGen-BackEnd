"""Acesso à tabela `paradas`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.parada import Parada


class ParadaRepository:
    """Consultas e gravações pendentes de `Parada`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem e a busca do dia filtram `id_do_dia`. A ordem é
    `ordem_no_dia` e, no empate, `id`. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. `id_lugar` permanece o que veio no objeto:
    este repositório não grava nem apaga `lugares`. Também não compara
    `hora_de_inicio` com `hora_de_fim` nem traduz `horario_visita`.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Parada | None:
        return await self._sessao.get(Parada, identificador)

    async def buscar_do_dia(
        self,
        identificador: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> Parada | None:
        consulta = select(Parada).where(
            Parada.id == identificador,
            Parada.id_do_dia == id_do_dia,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_do_dia: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Parada]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Parada)
            .where(Parada.id_do_dia == id_do_dia)
            .order_by(Parada.ordem_no_dia, Parada.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar_dos_dias(self, ids_dos_dias: list[uuid.UUID]) -> list[Parada]:
        """Paradas dos dias já autorizados, numa consulta. Lista vazia não consulta."""

        if not ids_dos_dias:
            return []
        consulta = (
            select(Parada)
            .where(Parada.id_do_dia.in_(list(dict.fromkeys(ids_dos_dias))))
            .order_by(Parada.id_do_dia, Parada.ordem_no_dia, Parada.id)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Parada.id).where(Parada.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_ao_dia(
        self,
        identificador: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> bool:
        consulta = select(Parada.id).where(
            Parada.id == identificador,
            Parada.id_do_dia == id_do_dia,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, parada: Parada) -> Parada:
        self._sessao.add(parada)
        await self._sessao.flush()
        return parada

    async def atualizar(self, parada: Parada) -> Parada:
        await self._sessao.flush()
        return parada

    async def excluir(self, identificador: uuid.UUID) -> Parada | None:
        parada = await self.buscar_por_id(identificador)
        if parada is None:
            return None
        await self._sessao.delete(parada)
        await self._sessao.flush()
        return parada
