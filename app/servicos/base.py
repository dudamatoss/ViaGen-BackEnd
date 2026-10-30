"""Coordenação da sessão entre serviços e repositórios.

Não contém regra de negócio e não abre outra conexão.
"""

from collections.abc import Callable
from typing import TypeVar

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.persistencia import obter_sessao

T = TypeVar("T")


class Servico:
    """Ponto comum dos serviços de domínio.

    A sessão chega pronta, a mesma de `obter_sessao`. Repositórios e outros
    serviços construídos com `na_sessao` usam esse objeto. `concluir` grava
    a transação uma vez, no fim da operação que o endpoint chamou. Sem esse
    chamado, o fechamento da sessão desfaz o pendente. Este objeto não chama
    `rollback`: a exceção segue para os tratadores.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    def na_sessao(self, classe: type[T]) -> T:
        return classe(self._sessao)

    async def concluir(self) -> None:
        await self._sessao.commit()


def dependencia_do_servico(classe: type[T]) -> Callable[..., T]:
    """Dependência do FastAPI. Monta o serviço com a sessão do pedido."""

    def fornecer(sessao: AsyncSession = Depends(obter_sessao)) -> T:
        return classe(sessao)

    return fornecer
