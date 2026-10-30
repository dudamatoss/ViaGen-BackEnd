"""Acesso à tabela `chamadas_ia`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.chamada_ia import ChamadaIA


class ChamadaIARepository:
    """Consultas e gravações pendentes de `ChamadaIA`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem filtra `id_geracao` e ordena por `data_inicio` e, no
    empate, `ordem_da_chamada`. Cada página pede de 1 a `LIMITE_MAXIMO`
    linhas. Contagens e `custo_dolar` permanecem os números recebidos.
    O aviso aponta para a chamada por `avisos_roteiro.id_chamada`. Esta
    tabela não guarda essa chave, então este repositório não busca por
    aviso, não calcula custo e não grava texto de prompt nem de resposta.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> ChamadaIA | None:
        return await self._sessao.get(ChamadaIA, identificador)

    async def buscar_da_geracao(
        self,
        identificador: uuid.UUID,
        id_geracao: uuid.UUID,
    ) -> ChamadaIA | None:
        consulta = select(ChamadaIA).where(
            ChamadaIA.id == identificador,
            ChamadaIA.id_geracao == id_geracao,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_geracao: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[ChamadaIA]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(ChamadaIA)
            .where(ChamadaIA.id_geracao == id_geracao)
            .order_by(ChamadaIA.data_inicio, ChamadaIA.ordem_da_chamada)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(ChamadaIA.id).where(ChamadaIA.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_geracao(
        self,
        identificador: uuid.UUID,
        id_geracao: uuid.UUID,
    ) -> bool:
        consulta = select(ChamadaIA.id).where(
            ChamadaIA.id == identificador,
            ChamadaIA.id_geracao == id_geracao,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, chamada: ChamadaIA) -> ChamadaIA:
        self._sessao.add(chamada)
        await self._sessao.flush()
        return chamada

    async def atualizar(self, chamada: ChamadaIA) -> ChamadaIA:
        await self._sessao.flush()
        return chamada

    async def excluir(self, identificador: uuid.UUID) -> ChamadaIA | None:
        chamada = await self.buscar_por_id(identificador)
        if chamada is None:
            return None
        await self._sessao.delete(chamada)
        await self._sessao.flush()
        return chamada
