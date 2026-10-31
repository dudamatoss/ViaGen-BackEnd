"""Acesso à tabela `usuarios`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.usuario import Usuario


class UsuarioRepository:
    """Consultas e gravações pendentes de `Usuario`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e as
    datas e para um conflito de e-mail aparecer aqui, sem ser escondido.

    `buscar_id_por_email` seleciona só o id. A listagem pede de 1 a
    `LIMITE_MAXIMO` linhas e devolve a entidade, inclusive o hash. O
    serviço da conta não a chama.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Usuario | None:
        return await self._sessao.get(Usuario, identificador)

    async def buscar_por_email(self, email: str) -> Usuario | None:
        consulta = select(Usuario).where(self._mesmo_email(email))
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def buscar_id_por_email(self, email: str) -> uuid.UUID | None:
        consulta = select(Usuario.id).where(self._mesmo_email(email))
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(self, *, limite: int, deslocamento: int) -> list[Usuario]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Usuario)
            .order_by(Usuario.data_criacao, Usuario.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Usuario.id).where(Usuario.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def existe_email(self, email: str) -> bool:
        consulta = select(Usuario.id).where(self._mesmo_email(email))
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, usuario: Usuario) -> Usuario:
        self._sessao.add(usuario)
        await self._sessao.flush()
        return usuario

    async def atualizar(self, usuario: Usuario) -> Usuario:
        await self._sessao.flush()
        return usuario

    async def excluir(self, identificador: uuid.UUID) -> Usuario | None:
        usuario = await self.buscar_por_id(identificador)
        if usuario is None:
            return None
        await self._sessao.delete(usuario)
        await self._sessao.flush()
        return usuario

    @staticmethod
    def _mesmo_email(email: str):
        return func.lower(Usuario.email) == func.lower(email)
