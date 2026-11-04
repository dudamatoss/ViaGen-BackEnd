"""Rotas da viagem e do roteiro.

Agrupa viagem, destino, proposta, dia, parada e trajeto. O lugar compartilhado
fica em outro módulo. Viagem, destino, proposta, dia, parada e trajeto exigem o token.
"""

from fastapi import APIRouter

from app.rotas.planejamento import roteador as roteador_do_planejamento

roteador = APIRouter(tags=["Viagem"])
roteador.include_router(roteador_do_planejamento)
