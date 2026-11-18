"""Contratos do cálculo de deslocamento. A linha do mapa não entra no banco."""

from typing import Any

from pydantic import Field

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante
from app.esquemas.trajeto import TrajetoSaida

_OBSOLETO = "Obsoleto. Aceito e ignorado: o deslocamento é sempre calculado em carro."


class _PedidoDeCalculo(EsquemaCadastro):
    transporte: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)
    evitar_pedagios: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)
    partida: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)


class PedidoDeTrecho(_PedidoDeCalculo):
    """Duas paradas seguidas do mesmo dia."""

    id_saida: Identificador
    id_chegada: Identificador


class PedidoDoDia(_PedidoDeCalculo):
    """Todas as paradas consecutivas do dia, na ordem já gravada."""


class TrechoCalculado(EsquemaSaida):
    """Medida gravada. A polilinha do trecho volta no cálculo do trecho e do dia e não é persistida."""

    transporte: str
    distancia_em_metros: int
    tempo_em_segundos: int
    polilinha: str | None = None
    trajeto: TrajetoSaida


class CalculoDoDia(EsquemaSaida):
    """Trechos que a Routes API confirmou, na ordem do dia.

    Par consecutivo sem coordenada nas duas pontas não entra na lista
    e não é gravado como trajeto.
    """

    trechos: list[TrechoCalculado]
