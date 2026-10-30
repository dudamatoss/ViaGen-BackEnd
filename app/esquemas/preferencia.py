"""Contratos das preferências. O banco recebe o código, não o rótulo da tela."""

import uuid
from datetime import datetime

from pydantic import field_validator

from app.validacao import ModeloApi

_ESTILOS = {
    "relaxante": "relaxante",
    "Relaxante": "relaxante",
    "equilibrado": "equilibrado",
    "Equilibrado": "equilibrado",
    "aventureiro": "aventureiro",
    "Aventureiro": "aventureiro",
    "cultural": "cultural",
    "Cultural": "cultural",
    "luxo": "luxo",
    "Luxo": "luxo",
    "economico": "economico",
    "Econômico": "economico",
}

_ACOMODACOES = {
    "hotel": "hotel",
    "Hotel": "hotel",
    "hostel": "hostel",
    "Hostel": "hostel",
    "apartamento": "apartamento",
    "Apartamento": "apartamento",
    "pousada": "pousada",
    "Pousada": "pousada",
    "resort": "resort",
    "Resort": "resort",
}


def _codigo(valor: object, tabela: dict[str, str]) -> str | None:
    if valor is None or valor == "":
        return None
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return tabela[valor]
    except KeyError:
        raise ValueError("valor não permitido") from None


class _CamposDePreferencia(ModeloApi):
    """Os quatro campos da seção. Ausência vira nulo, não um código inventado."""

    estilo_de_viagem: str | None = None
    tipo_de_acomodacao: str | None = None
    interesses: str | None = None
    destinos_que_quer_evitar: str | None = None

    @field_validator("estilo_de_viagem", mode="before")
    @classmethod
    def _estilo(cls, valor: object) -> str | None:
        return _codigo(valor, _ESTILOS)

    @field_validator("tipo_de_acomodacao", mode="before")
    @classmethod
    def _acomodacao(cls, valor: object) -> str | None:
        return _codigo(valor, _ACOMODACOES)


class CadastroDePreferencia(_CamposDePreferencia):
    """Preferências que a pessoa salva pela primeira vez."""


class AtualizacaoDePreferencia(_CamposDePreferencia):
    """Conjunto completo que substitui a linha. Campo omitido fica nulo."""


class PreferenciaSaida(ModeloApi):
    """Preferências devolvidas com os códigos do banco."""

    id_do_usuario: uuid.UUID
    estilo_de_viagem: str | None
    tipo_de_acomodacao: str | None
    interesses: str | None
    destinos_que_quer_evitar: str | None
    data_atualizacao: datetime
