"""Acesso à tabela `trajetos`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.trajeto import Trajeto


class TrajetoRepository:
    """Consultas e gravações pendentes de `Trajeto`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    `id_saida` é a parada de origem e `id_chegada` é a de destino. Cada
    uma é única, então a listagem de uma ponta devolve no máximo uma
    linha. Este repositório não troca as pontas, não calcula distância
    nem tempo e não grava paradas.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Trajeto | None:
        return await self._sessao.get(Trajeto, identificador)

    async def listar_por_saida(self, id_saida: uuid.UUID) -> list[Trajeto]:
        consulta = (
            select(Trajeto)
            .where(Trajeto.id_saida == id_saida)
            .order_by(Trajeto.id)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar_por_chegada(self, id_chegada: uuid.UUID) -> list[Trajeto]:
        consulta = (
            select(Trajeto)
            .where(Trajeto.id_chegada == id_chegada)
            .order_by(Trajeto.id)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar_por_saidas(self, ids_de_saida: list[uuid.UUID]) -> list[Trajeto]:
        """Deslocamentos que saem das paradas já autorizadas. Lista vazia não consulta."""

        if not ids_de_saida:
            return []
        consulta = (
            select(Trajeto)
            .where(Trajeto.id_saida.in_(list(dict.fromkeys(ids_de_saida))))
            .order_by(Trajeto.id)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def buscar_pelas_paradas(
        self,
        identificador: uuid.UUID,
        id_saida: uuid.UUID,
        id_chegada: uuid.UUID,
    ) -> Trajeto | None:
        consulta = select(Trajeto).where(
            Trajeto.id == identificador,
            Trajeto.id_saida == id_saida,
            Trajeto.id_chegada == id_chegada,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Trajeto.id).where(Trajeto.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, trajeto: Trajeto) -> Trajeto:
        self._sessao.add(trajeto)
        await self._sessao.flush()
        return trajeto

    async def atualizar(self, trajeto: Trajeto) -> Trajeto:
        await self._sessao.flush()
        return trajeto

    async def excluir(self, identificador: uuid.UUID) -> Trajeto | None:
        trajeto = await self.buscar_por_id(identificador)
        if trajeto is None:
            return None
        await self._sessao.delete(trajeto)
        await self._sessao.flush()
        return trajeto
