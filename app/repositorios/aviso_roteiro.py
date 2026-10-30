"""Acesso à tabela `avisos_roteiro`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.aviso_roteiro import AvisoRoteiro


class AvisoRoteiroRepository:
    """Consultas e gravações pendentes de `AvisoRoteiro`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` na
    inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem filtra `id_proposta` e ordena por `data_criacao` e, no
    empate, `id`. Não há coluna de sequência. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. A listagem da chamada também filtra
    `id_proposta`, porque `id_chamada` é opcional e vive nesta tabela.
    `conferencia` e `decisao` permanecem os códigos recebidos. Este
    repositório não valida roteiro, não chama a IA e não muda o status
    da proposta.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> AvisoRoteiro | None:
        return await self._sessao.get(AvisoRoteiro, identificador)

    async def buscar_da_proposta(
        self,
        identificador: uuid.UUID,
        id_proposta: uuid.UUID,
    ) -> AvisoRoteiro | None:
        consulta = select(AvisoRoteiro).where(
            AvisoRoteiro.id == identificador,
            AvisoRoteiro.id_proposta == id_proposta,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_proposta: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[AvisoRoteiro]:
        self._conferir_pagina(limite, deslocamento)
        consulta = (
            select(AvisoRoteiro)
            .where(AvisoRoteiro.id_proposta == id_proposta)
            .order_by(AvisoRoteiro.data_criacao, AvisoRoteiro.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar_da_chamada(
        self,
        id_proposta: uuid.UUID,
        id_chamada: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[AvisoRoteiro]:
        self._conferir_pagina(limite, deslocamento)
        consulta = (
            select(AvisoRoteiro)
            .where(
                AvisoRoteiro.id_proposta == id_proposta,
                AvisoRoteiro.id_chamada == id_chamada,
            )
            .order_by(AvisoRoteiro.data_criacao, AvisoRoteiro.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(AvisoRoteiro.id).where(AvisoRoteiro.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_proposta(
        self,
        identificador: uuid.UUID,
        id_proposta: uuid.UUID,
    ) -> bool:
        consulta = select(AvisoRoteiro.id).where(
            AvisoRoteiro.id == identificador,
            AvisoRoteiro.id_proposta == id_proposta,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, aviso: AvisoRoteiro) -> AvisoRoteiro:
        self._sessao.add(aviso)
        await self._sessao.flush()
        return aviso

    async def atualizar(self, aviso: AvisoRoteiro) -> AvisoRoteiro:
        await self._sessao.flush()
        return aviso

    async def excluir(self, identificador: uuid.UUID) -> AvisoRoteiro | None:
        aviso = await self.buscar_por_id(identificador)
        if aviso is None:
            return None
        await self._sessao.delete(aviso)
        await self._sessao.flush()
        return aviso

    def _conferir_pagina(self, limite: int, deslocamento: int) -> None:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
