"""Acesso à tabela `mensagens`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.mensagem import Mensagem


class MensagemRepository:
    """Consultas e gravações pendentes de `Mensagem`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e
    `data_envio` na inserção e para um conflito aparecer aqui, sem ser
    escondido.

    A listagem filtra `id_da_conversa` e ordena por `data_envio` e, no
    empate, `ordem_da_mensagem`. Cada página pede de 1 a `LIMITE_MAXIMO`
    linhas. A geração aponta para a mensagem por `geracoes.id_mensagem`.
    Esta tabela não guarda essa chave, então este repositório não busca
    por geração nem grava tentativas.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Mensagem | None:
        return await self._sessao.get(Mensagem, identificador)

    async def buscar_da_conversa(
        self,
        identificador: uuid.UUID,
        id_da_conversa: uuid.UUID,
    ) -> Mensagem | None:
        consulta = select(Mensagem).where(
            Mensagem.id == identificador,
            Mensagem.id_da_conversa == id_da_conversa,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_da_conversa: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Mensagem]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Mensagem)
            .where(Mensagem.id_da_conversa == id_da_conversa)
            .order_by(Mensagem.data_envio, Mensagem.ordem_da_mensagem)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def listar_recentes(
        self,
        id_da_conversa: uuid.UUID,
        *,
        limite: int,
    ) -> list[Mensagem]:
        """Devolve as últimas falas desta conversa, da mais antiga para a mais nova."""

        if limite < 1 or limite > self.LIMITE_MAXIMO:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Mensagem)
            .where(Mensagem.id_da_conversa == id_da_conversa)
            .order_by(Mensagem.ordem_da_mensagem.desc())
            .limit(limite)
        )
        resultado = await self._sessao.execute(consulta)
        recentes = list(resultado.scalars().all())
        recentes.reverse()
        return recentes

    async def maior_ordem(self, id_da_conversa: uuid.UUID) -> int:
        """Devolve a maior ordem já gravada nesta conversa, ou zero."""

        consulta = select(func.max(Mensagem.ordem_da_mensagem)).where(
            Mensagem.id_da_conversa == id_da_conversa,
        )
        resultado = await self._sessao.execute(consulta)
        valor = resultado.scalar_one()
        if valor is None:
            return 0
        return int(valor)

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Mensagem.id).where(Mensagem.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_conversa(
        self,
        identificador: uuid.UUID,
        id_da_conversa: uuid.UUID,
    ) -> bool:
        consulta = select(Mensagem.id).where(
            Mensagem.id == identificador,
            Mensagem.id_da_conversa == id_da_conversa,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, mensagem: Mensagem) -> Mensagem:
        self._sessao.add(mensagem)
        await self._sessao.flush()
        return mensagem

    async def atualizar(self, mensagem: Mensagem) -> Mensagem:
        await self._sessao.flush()
        return mensagem

    async def excluir(self, identificador: uuid.UUID) -> Mensagem | None:
        mensagem = await self.buscar_por_id(identificador)
        if mensagem is None:
            return None
        await self._sessao.delete(mensagem)
        await self._sessao.flush()
        return mensagem
