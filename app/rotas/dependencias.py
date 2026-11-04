"""Dependências HTTP das rotas.

A sessão continua em `obter_sessao`. O serviço continua em
`dependencia_do_servico`. As duas no mesmo pedido compartilham a sessão.
Esta página só acrescenta o que é próprio do HTTP.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Query

from app.esquemas.tipos import Deslocamento, LimiteDePagina


@dataclass(frozen=True)
class Pagina:
    """Recorte já validado de uma listagem."""

    limite: int
    deslocamento: int


def paginacao(
    limite: Annotated[LimiteDePagina, Query(description="Quantidade de linhas da página.")] = 20,
    deslocamento: Annotated[Deslocamento, Query(description="Quantidade de linhas puladas.")] = 0,
) -> Pagina:
    """Lê `limite` e `deslocamento` da query. O intervalo é o do repositório."""

    return Pagina(limite=limite, deslocamento=deslocamento)
