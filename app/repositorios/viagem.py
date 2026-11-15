"""Acesso à tabela `viagens`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.viagem import Viagem


class ViagemRepository:
    """Consultas e gravações pendentes de `Viagem`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e as
    datas na inserção e para um conflito aparecer aqui, sem ser escondido.

    A listagem e a busca da conta filtram `id_do_usuario`. A ordem segue
    o índice `indice_viagens_do_usuario_por_data`: `data_criacao`
    decrescente e, no empate, `id`. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. Este repositório não traduz códigos da tela
    nem avança `data_atualizacao` na alteração.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Viagem | None:
        return await self._sessao.get(Viagem, identificador)

    async def buscar_do_usuario(
        self,
        identificador: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> Viagem | None:
        consulta = select(Viagem).where(
            Viagem.id == identificador,
            Viagem.id_do_usuario == id_do_usuario,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_do_usuario: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Viagem]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Viagem)
            .where(Viagem.id_do_usuario == id_do_usuario)
            .order_by(Viagem.data_criacao.desc(), Viagem.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Viagem.id).where(Viagem.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def bloquear(self, identificador: uuid.UUID) -> Viagem | None:
        """Trava a linha da viagem até o fim da transação de quem chamou."""

        consulta = select(Viagem).where(Viagem.id == identificador).with_for_update()
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def pertence_ao_usuario(
        self,
        identificador: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> bool:
        consulta = select(Viagem.id).where(
            Viagem.id == identificador,
            Viagem.id_do_usuario == id_do_usuario,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, viagem: Viagem) -> Viagem:
        self._sessao.add(viagem)
        await self._sessao.flush()
        return viagem

    async def atualizar(self, viagem: Viagem) -> Viagem:
        await self._sessao.flush()
        return viagem

    async def excluir(self, identificador: uuid.UUID) -> Viagem | None:
        viagem = await self.buscar_por_id(identificador)
        if viagem is None:
            return None
        await self._sessao.delete(viagem)
        await self._sessao.flush()
        return viagem
