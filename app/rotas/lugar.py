"""Rotas do catálogo de lugares.

O catálogo não tem dono. Trajeto entre paradas fica no módulo da viagem.
O prefixo entra com a primeira rota autorizada. Este módulo ainda não
publica operação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Lugar"])
