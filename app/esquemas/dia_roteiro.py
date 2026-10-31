"""Contratos do dia de roteiro. A data conferida com a proposta fica no serviço."""

import uuid
from datetime import date

from pydantic import Field, field_validator

from app.validacao import ModeloApi


def _titulo(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    return texto or None


class _CamposDeDia(ModeloApi):
    """Número, data e título. A proposta vem do serviço."""

    numero_do_dia: int = Field(gt=0)
    data_dia: date
    titulo_do_dia: str | None = None

    @field_validator("titulo_do_dia", mode="before")
    @classmethod
    def _titulo_vazio(cls, valor: object) -> object:
        return _titulo(valor)


class CadastroDeDiaRoteiro(_CamposDeDia):
    """Dia que entra numa proposta já gravada."""


class AtualizacaoDeDiaRoteiro(_CamposDeDia):
    """Substitui número, data e título. Título omitido fica nulo."""


class DiaRoteiroSaida(ModeloApi):
    """Dia devolvido. Não inclui as paradas."""

    id: uuid.UUID
    id_proposta: uuid.UUID
    numero_do_dia: int
    data_dia: date
    titulo_do_dia: str | None
