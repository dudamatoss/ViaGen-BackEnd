"""Acesso à tabela `trechos_da_hospedagem`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.trecho_da_hospedagem import TrechoDaHospedagem


class TrechoDaHospedagemRepository:
    """Consultas e gravações pendentes de `TrechoDaHospedagem` (um por dia e papel)."""

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def listar_dos_dias(self, ids_dos_dias: list[uuid.UUID]) -> list[TrechoDaHospedagem]:
        if not ids_dos_dias:
            return []
        consulta = (
            select(TrechoDaHospedagem)
            .where(TrechoDaHospedagem.id_do_dia.in_(list(dict.fromkeys(ids_dos_dias))))
            .order_by(TrechoDaHospedagem.id_do_dia, TrechoDaHospedagem.papel)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def substituir_do_dia(
        self,
        id_do_dia: uuid.UUID,
        novos: list[TrechoDaHospedagem],
    ) -> list[TrechoDaHospedagem]:
        """Apaga os trechos do dia e grava os novos, na mesma transação do chamador."""

        await self.excluir_dos_dias([id_do_dia])
        for trecho in novos:
            self._sessao.add(trecho)
        await self._sessao.flush()
        return novos

    async def excluir_dos_dias(self, ids_dos_dias: list[uuid.UUID]) -> None:
        if not ids_dos_dias:
            return
        await self._sessao.execute(
            delete(TrechoDaHospedagem).where(TrechoDaHospedagem.id_do_dia.in_(ids_dos_dias))
        )
        await self._sessao.flush()

    async def excluir_das_paradas(self, ids_das_paradas: list[uuid.UUID]) -> None:
        """Apaga os trechos ligados a estas paradas (o lugar delas mudou: a medida deixou de valer)."""

        if not ids_das_paradas:
            return
        await self._sessao.execute(
            delete(TrechoDaHospedagem).where(TrechoDaHospedagem.id_parada.in_(list(dict.fromkeys(ids_das_paradas))))
        )
        await self._sessao.flush()
