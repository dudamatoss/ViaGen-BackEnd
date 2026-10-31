"""Contratos do trajeto. Distância e tempo, quando vêm, já estão calculados."""

import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.validacao import ModeloApi


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    return texto or None


class _CamposDeTrajeto(ModeloApi):
    """Ligação entre duas paradas. O serviço confere se elas se seguem no dia."""

    id_saida: uuid.UUID
    id_chegada: uuid.UUID
    transporte: str | None = None
    distancia_em_metros: int | None = Field(default=None, ge=0)
    tempo_em_segundos: int | None = Field(default=None, ge=0)
    data_calculo: datetime | None = None

    @field_validator("transporte", mode="before")
    @classmethod
    def _transporte_vazio(cls, valor: object) -> object:
        return _texto_opcional(valor)


class CadastroDeTrajeto(_CamposDeTrajeto):
    """Trajeto novo. Sem serviço informado, fica o padrão da coluna."""

    servico: str = "rotas_do_google"

    @field_validator("servico", mode="before")
    @classmethod
    def _servico_informado(cls, valor: object) -> str:
        if not isinstance(valor, str) or not valor.strip():
            raise ValueError("valor não permitido")
        return valor.strip()


class AtualizacaoDeTrajeto(_CamposDeTrajeto):
    """Substitui as pontas e as medidas. O serviço que mediu precisa ser enviado."""

    servico: str

    @field_validator("servico", mode="before")
    @classmethod
    def _servico_informado(cls, valor: object) -> str:
        if not isinstance(valor, str) or not valor.strip():
            raise ValueError("valor não permitido")
        return valor.strip()


class TrajetoSaida(ModeloApi):
    """Trajeto devolvido. Não inclui as paradas aninhadas."""

    id: uuid.UUID
    id_saida: uuid.UUID
    id_chegada: uuid.UUID
    transporte: str | None
    distancia_em_metros: int | None
    tempo_em_segundos: int | None
    servico: str
    data_calculo: datetime | None
