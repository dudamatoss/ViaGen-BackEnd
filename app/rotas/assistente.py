"""Rotas do assistente.

Agrupa conversa, mensagem, geração, chamada à IA e aviso de roteiro.
O prefixo de cada recurso entra com a primeira rota autorizada. Conversa, mensagem e geração continuam sem rota: o
serviço exige o id de quem pede, e esse id só pode vir da autenticação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Assistente"])
