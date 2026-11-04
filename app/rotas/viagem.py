"""Rotas da viagem e do roteiro.

Agrupa viagem, destino, proposta, dia, parada e trajeto. O lugar compartilhado
fica em outro módulo. O prefixo de cada recurso entra com a primeira rota
autorizada. Viagem, destino, proposta, dia, parada e trajeto continuam
sem rota: o serviço exige o id de quem pede, e esse id só pode vir da autenticação.
"""

from fastapi import APIRouter

roteador = APIRouter(tags=["Viagem"])
