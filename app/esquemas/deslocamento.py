"""Contratos do cálculo de deslocamento. A linha do mapa não entra no banco."""

from typing import Literal

from pydantic import Field, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante
from app.esquemas.trajeto import TrajetoSaida

Transporte = Literal["carro", "caminhada", "bicicleta", "transporte_publico"]


class _PedidoDeCalculo(EsquemaCadastro):
    transporte: Transporte | None = Field(
        default=None,
        description="Ignorado. O meio usado na Routes API é o de viagens.meio_de_locomocao.",
    )
    evitar_pedagios: bool = Field(
        default=False,
        description="Ignorado. O cálculo usa viagens.evitar_pedagios e só liga a opção quando o meio é carro.",
    )
    partida: Instante | None = Field(
        default=None,
        description="Ignorado no transporte público: a partida sai da data do dia.",
    )

    @model_validator(mode="after")
    def _preferencias_do_meio(self) -> "_PedidoDeCalculo":
        if self.transporte is None:
            return self
        if self.transporte != "carro" and self.evitar_pedagios:
            raise PydanticCustomError("value_error", "valor inválido")
        if self.transporte == "transporte_publico" and self.partida is None:
            raise PydanticCustomError("value_error", "valor inválido")
        return self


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
