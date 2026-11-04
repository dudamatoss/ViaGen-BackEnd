"""Rotas da conta.

Agrupa usuário, preferência, notificação e configuração. O prefixo de cada
recurso entra com a primeira rota autorizada. Este módulo ainda não publica
operação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Conta"])
