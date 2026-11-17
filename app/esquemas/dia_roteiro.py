"""Contratos do dia de roteiro.

A proposta chega pelo serviço. O número e a data entram aqui; a conferência
com o início da proposta, a sequência e a lacuna ficam no serviço. A parada
não entra neste contrato.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.configuracao import limites
from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Dia, Identificador, InteiroPositivo, TextoOpcional, dia_na_faixa_ampla


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


class CadastroDeDiaRoteiro(EsquemaCadastro):
    """Dia que entra numa proposta já gravada."""

    numero_do_dia: InteiroPositivo = Field(
        le=366,
        description="Posição do dia na proposta. O CHECK exige maior que zero.",
        examples=[1],
    )
    data_dia: Dia = Field(description="Data desse dia, sem hora.")
    titulo_do_dia: TextoOpcional = Field(
        max_length=200,
        default=None,
        description="Título opcional. Vazio fica nulo.",
        examples=["Chegada"],
    )

    @field_validator("data_dia")
    @classmethod
    def _data_na_faixa(cls, valor):
        return dia_na_faixa_ampla(valor, folga_em_dias=limites().viagen_limite_dias_maximo)


class AtualizacaoDeDiaRoteiro(EsquemaAtualizacao):
    """Número, data e título. A proposta de origem fica de fora."""

    numero_do_dia: InteiroPositivo | None = Field(
        le=366,
        default=None,
        description="Posição do dia. Nulo não substitui a gravada.",
        examples=[1],
    )
    data_dia: Dia | None = Field(
        default=None,
        description="Data do dia. Nulo não substitui a gravada.",
    )
    titulo_do_dia: TextoOpcional = Field(
        max_length=200,
        default=None,
        description="Título. Ausente conserva; vazio ou nulo apaga.",
        examples=["Chegada"],
    )

    @field_validator("numero_do_dia", mode="before")
    @classmethod
    def _numero_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "int_type")

    @field_validator("data_dia", mode="before")
    @classmethod
    def _dia_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "date_type")

    @field_validator("data_dia")
    @classmethod
    def _data_na_faixa(cls, valor):
        return dia_na_faixa_ampla(valor, folga_em_dias=limites().viagen_limite_dias_maximo)


class DiaRoteiroSaida(EsquemaSaida):
    """Dia devolvido. Não inclui as paradas."""

    id: Identificador
    id_proposta: Identificador = Field(description="Proposta a que o dia pertence.")
    numero_do_dia: int
    data_dia: Dia
    titulo_do_dia: str | None
