"""Rotas da viagem e do roteiro.

Agrupa viagem, destino, proposta, dia, parada e trajeto. O lugar compartilhado
fica em outro módulo. O prefixo de cada recurso entra com a primeira rota
autorizada. Este módulo ainda não publica operação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Viagem"])
