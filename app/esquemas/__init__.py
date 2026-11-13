"""Contratos de entrada e saída da API.

O padrão comum está em `base` e `tipos`. Cada entidade continua no próprio módulo.
Conta, preferências, viagens, destinos, propostas, dias de roteiro, paradas, lugares, trajetos, mensagens, gerações, chamadas à IA, avisos de roteiro, notificações, configurações da conta e as pesquisas de país e cidade herdam o papel em `base`. A conversa herda `EsquemaSaida`.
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
