"""Contratos do lugar. O código do Google é obrigatório e único."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import Field, field_validator, model_validator

from app.validacao import ModeloApi

_TIPOS = {
    "busca_de_texto_no_google": "busca_de_texto_no_google",
    "geocodificacao": "geocodificacao",
}


def _tipo(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return _TIPOS[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    return texto or None


def _sigla(valor: object) -> str | None:
    texto = _texto_opcional(valor)
    if texto is None:
        return None
    if not isinstance(texto, str) or len(texto) != 2:
        raise ValueError("valor não permitido")
    return texto


class _CamposDeLugar(ModeloApi):
    """Catálogo compartilhado. As duas coordenadas vêm juntas ou ficam vazias."""

    id_google: str = Field(min_length=1)
    nome_do_lugar: str = Field(min_length=1)
    endereco_completo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    sigla_do_pais: str | None = None
    latitude: Decimal | None = Field(default=None, ge=-90, le=90)
    longitude: Decimal | None = Field(default=None, ge=-180, le=180)
    tipo_busca: str

    @field_validator("tipo_busca", mode="before")
    @classmethod
    def _normalizar_tipo(cls, valor: object) -> str:
        return _tipo(valor)

    @field_validator("endereco_completo", "cidade", "pais", mode="before")
    @classmethod
    def _vazio_fica_nulo(cls, valor: object) -> object:
        return _texto_opcional(valor)

    @field_validator("sigla_do_pais", mode="before")
    @classmethod
    def _normalizar_sigla(cls, valor: object) -> str | None:
        return _sigla(valor)

    @model_validator(mode="after")
    def _coordenadas_juntas(self) -> "_CamposDeLugar":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("coordenadas incompletas")
        return self


class CadastroDeLugar(_CamposDeLugar):
    """Lugar já reconhecido. Esta camada não consulta o Google."""


class AtualizacaoDeLugar(_CamposDeLugar):
    """Substitui os dados do catálogo. A data da consulta permanece a gravada."""


class LugarSaida(ModeloApi):
    """Lugar devolvido. Não inclui viagens, destinos nem paradas."""

    id: uuid.UUID
    id_google: str
    nome_do_lugar: str
    endereco_completo: str | None
    cidade: str | None
    pais: str | None
    sigla_do_pais: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    tipo_busca: str
    data_consulta: datetime
