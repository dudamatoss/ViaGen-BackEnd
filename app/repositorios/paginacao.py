"""Leitura de todas as páginas de um `listar(identificador, limite=, deslocamento=)` de repositório."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any


async def listar_todas(
    listar: Callable[..., Awaitable[list[Any]]],
    identificador: uuid.UUID,
    limite: int,
) -> list[Any]:
    """Junta as páginas, na ordem do repositório, até uma página menor que `limite`."""

    itens: list[Any] = []
    deslocamento = 0
    while True:
        pagina = await listar(identificador, limite=limite, deslocamento=deslocamento)
        itens.extend(pagina)
        if len(pagina) < limite:
            return itens
        deslocamento += limite
