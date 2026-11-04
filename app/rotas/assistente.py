"""Rotas do assistente.

Agrupa conversa, mensagem, geração, chamada à IA e aviso de roteiro.
O prefixo de cada recurso entra com a primeira rota autorizada. Este módulo
ainda não publica operação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Assistente"])
