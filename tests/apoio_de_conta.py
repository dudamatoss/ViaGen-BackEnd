"""Apoio dos testes de integração: exclusão de conta SEM senha, só para limpeza.

`UsuarioServico.excluir` exige a senha atual (AUD-33) e é o único caminho da API. A limpeza dos
testes não tem a senha das contas semeadas e não deve enfraquecer o serviço, então apaga pelo
repositório (que não é exposto em rota). Grava a transação, como o serviço fazia.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositorios.usuario import UsuarioRepository


async def excluir_conta_de_teste(sessao: AsyncSession, identificador: uuid.UUID) -> None:
    await UsuarioRepository(sessao).excluir(identificador)
    await sessao.commit()
