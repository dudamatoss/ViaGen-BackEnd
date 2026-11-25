"""Viagem, destino, proposta, dia, parada e trajeto da conta autenticada.

O id de quem pede sai de `obter_usuario_atual`. Os UUIDs do caminho são
alvos. A posse percorre a cadeia no serviço: conta, viagem, proposta, dia,
parada e trajeto.

Um módulo por recurso. `roteador` junta todos e as dependências dos serviços
continuam importáveis daqui (os testes as substituem por `dependency_overrides`).
"""

from fastapi import APIRouter

from app.rotas.planejamento.dependencias import (
    obter_servico_de_deslocamento,
    obter_servico_de_destino,
    obter_servico_de_dia,
    obter_servico_de_parada,
    obter_servico_de_proposta,
    obter_servico_de_roteiro_completo,
    obter_servico_de_trajeto,
    obter_servico_de_viagem,
)
from app.rotas.planejamento.destinos import roteador as roteador_dos_destinos
from app.rotas.planejamento.dias import roteador as roteador_dos_dias
from app.rotas.planejamento.paradas import roteador as roteador_das_paradas
from app.rotas.planejamento.propostas import roteador as roteador_das_propostas
from app.rotas.planejamento.trajetos import roteador as roteador_dos_trajetos
from app.rotas.planejamento.viagens import roteador as roteador_das_viagens

roteador = APIRouter()
for _roteador in (
    roteador_das_viagens,
    roteador_dos_destinos,
    roteador_das_propostas,
    roteador_dos_dias,
    roteador_das_paradas,
    roteador_dos_trajetos,
):
    roteador.include_router(_roteador)

__all__ = [
    "obter_servico_de_deslocamento",
    "obter_servico_de_destino",
    "obter_servico_de_dia",
    "obter_servico_de_parada",
    "obter_servico_de_proposta",
    "obter_servico_de_roteiro_completo",
    "obter_servico_de_trajeto",
    "obter_servico_de_viagem",
    "roteador",
]
