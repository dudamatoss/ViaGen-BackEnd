"""Contrato da conversa.

A viagem chega pelo serviço, não por um corpo de cadastro. Não há coluna
que o cliente altere: `data_atualizacao` avança quando uma mensagem muda.
A resposta não inclui as mensagens.
"""

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.tipos import Identificador, Instante


class ConversaSaida(EsquemaSaida):
    """Conversa devolvida. Não inclui as mensagens nem a viagem."""

    id: Identificador
    id_da_viagem: Identificador = Field(
        description="Viagem a que a conversa pertence. No máximo uma por viagem.",
    )
    data_criacao: Instante = Field(
        description="Momento em que a conversa foi aberta.",
    )
    data_atualizacao: Instante = Field(
        description="Momento da última mensagem.",
    )
