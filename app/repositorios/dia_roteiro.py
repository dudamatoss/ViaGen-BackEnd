"""Acesso à tabela `dias_roteiro`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.dia_roteiro import DiaRoteiro


class DiaRoteiroRepository:
    """Consultas e gravações pendentes de `DiaRoteiro`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem e a busca da proposta filtram `id_proposta`. A ordem é
    `numero_do_dia` e, no empate, `id`. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. Este repositório não grava a proposta nem
    as paradas do dia.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> DiaRoteiro | None:
        return await self._sessao.get(DiaRoteiro, identificador)

    async def buscar_da_proposta(
        self,
        identificador: uuid.UUID,
        id_proposta: uuid.UUID,
    ) -> DiaRoteiro | None:
        consulta = select(DiaRoteiro).where(
            DiaRoteiro.id == identificador,
            DiaRoteiro.id_proposta == id_proposta,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_proposta: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[DiaRoteiro]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(DiaRoteiro)
            .where(DiaRoteiro.id_proposta == id_proposta)
            .order_by(DiaRoteiro.numero_do_dia, DiaRoteiro.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(DiaRoteiro.id).where(DiaRoteiro.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_proposta(
        self,
        identificador: uuid.UUID,
        id_proposta: uuid.UUID,
    ) -> bool:
        consulta = select(DiaRoteiro.id).where(
            DiaRoteiro.id == identificador,
            DiaRoteiro.id_proposta == id_proposta,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, dia: DiaRoteiro) -> DiaRoteiro:
        self._sessao.add(dia)
        await self._sessao.flush()
        return dia

    async def atualizar(self, dia: DiaRoteiro) -> DiaRoteiro:
        await self._sessao.flush()
        return dia

    async def excluir(self, identificador: uuid.UUID) -> DiaRoteiro | None:
        dia = await self.buscar_por_id(identificador)
        if dia is None:
            return None
        await self._sessao.delete(dia)
        await self._sessao.flush()
        return dia
