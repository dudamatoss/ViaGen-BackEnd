"""Proposta de ordem de um dia. A resposta não grava parada nem trajeto."""

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.tipos import Identificador


class ParadaNaOrdem(EsquemaSaida):
    """Parada na posição em que a lista a apresenta. `ordem_no_dia` continua o valor gravado."""

    id: Identificador
    ordem_no_dia: int
    nome_da_parada: str


class PropostaDeOrdem(EsquemaSaida):
    """Comparação da sequência atual com a sequência sugerida.

    A diferença é o total atual menos o total sugerido. Valor positivo é
    redução. Sem medida, os totais e as diferenças ficam nulos.
    """

    adequada: bool
    ordem_atual: list[ParadaNaOrdem]
    ordem_sugerida: list[ParadaNaOrdem]
    distancia_atual_em_metros: int | None = None
    distancia_sugerida_em_metros: int | None = None
    tempo_atual_em_segundos: int | None = None
    tempo_sugerido_em_segundos: int | None = None
    diferenca_distancia_em_metros: int | None = None
    diferenca_tempo_em_segundos: int | None = None
    justificativa: str
    # Aditivos: a ordem só reorganiza blocos de paradas localizáveis; as demais ficam fixas na posição.
    parcial: bool = False
    paradas_fixas: list[ParadaNaOrdem] = Field(default_factory=list)
