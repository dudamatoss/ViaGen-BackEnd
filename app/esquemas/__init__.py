"""Contratos de entrada e saída da API.

O padrão comum está em `base` e `tipos`. Cada entidade continua no próprio módulo
e herda `ModeloApi`. O módulo da entidade entra quando a tarefa do domínio autorizar.
"""

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import (
    Booleano,
    Deslocamento,
    Dia,
    Horario,
    Identificador,
    Instante,
    InteiroPositivo,
    LimiteDePagina,
    TextoOpcional,
    ValorDecimal,
)

__all__ = [
    "Booleano",
    "Deslocamento",
    "Dia",
    "EsquemaAtualizacao",
    "EsquemaCadastro",
    "EsquemaSaida",
    "Horario",
    "Identificador",
    "Instante",
    "InteiroPositivo",
    "LimiteDePagina",
    "TextoOpcional",
    "ValorDecimal",
]
