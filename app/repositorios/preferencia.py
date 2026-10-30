"""Acesso à tabela `preferencias`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.preferencia import Preferencia


class PreferenciaRepository:
    """Consultas e gravações pendentes de `Preferencia`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher
    `data_atualizacao` na inserção e para um conflito aparecer aqui, sem
    ser escondido.

    A chave é `id_do_usuario`: zero ou uma linha por conta. Linha ausente
    devolve `None` ou `False`. Uma segunda linha, uma conta que não existe
    ou um código fora do `CHECK` falham no `flush`. Este repositório não
    traduz códigos da tela nem avança `data_atualizacao` na alteração.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_usuario(self, id_do_usuario: uuid.UUID) -> Preferencia | None:
        return await self._sessao.get(Preferencia, id_do_usuario)

    async def existe(self, id_do_usuario: uuid.UUID) -> bool:
        consulta = select(Preferencia.id_do_usuario).where(
            Preferencia.id_do_usuario == id_do_usuario
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, preferencia: Preferencia) -> Preferencia:
        self._sessao.add(preferencia)
        await self._sessao.flush()
        return preferencia

    async def atualizar(self, preferencia: Preferencia) -> Preferencia:
        await self._sessao.flush()
        return preferencia

    async def excluir(self, id_do_usuario: uuid.UUID) -> Preferencia | None:
        preferencia = await self.buscar_por_usuario(id_do_usuario)
        if preferencia is None:
            return None
        await self._sessao.delete(preferencia)
        await self._sessao.flush()
        return preferencia
