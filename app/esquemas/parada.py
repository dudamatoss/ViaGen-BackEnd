"""Contratos da parada. O horário de visita gravado é o código do banco."""

import uuid
from datetime import time

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_HORARIOS = {
    "ainda_nao_verificado": "ainda_nao_verificado",
    "horario_desconhecido": "horario_desconhecido",
    "dentro_do_horario": "dentro_do_horario",
    "fora_do_horario": "fora_do_horario",
}


def _horario(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return _HORARIOS[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    return texto or None


class _CamposDeParada(ModeloApi):
    """Atividade do dia. O dia vem do serviço. A ordem vem no pedido."""

    ordem_no_dia: int = Field(gt=0)
    nome_da_parada: str = Field(min_length=1)
    cidade: str = Field(min_length=1)
    pais: str = Field(min_length=1)
    id_lugar: uuid.UUID | None = None
    hora_de_inicio: time | None = None
    hora_de_fim: time | None = None
    comentario: str | None = None

    @field_validator("comentario", mode="before")
    @classmethod
    def _comentario_vazio(cls, valor: object) -> object:
        return _texto_opcional(valor)


class CadastroDeParada(_CamposDeParada):
    """Parada nova. Sem horário informado, a visita ainda não foi verificada."""

    horario_visita: str = "ainda_nao_verificado"

    @field_validator("horario_visita", mode="before")
    @classmethod
    def _normalizar_horario(cls, valor: object) -> str:
        return _horario(valor)


class AtualizacaoDeParada(_CamposDeParada):
    """Substitui os dados da parada. O horário de visita precisa ser enviado."""

    horario_visita: str

    @field_validator("horario_visita", mode="before")
    @classmethod
    def _normalizar_horario(cls, valor: object) -> str:
        return _horario(valor)


class ParadaSaida(ModeloApi):
    """Parada devolvida. Não inclui dia, lugar nem trajeto aninhados."""

    id: uuid.UUID
    id_do_dia: uuid.UUID
    ordem_no_dia: int
    id_lugar: uuid.UUID | None
    nome_da_parada: str
    cidade: str
    pais: str
    hora_de_inicio: time | None
    hora_de_fim: time | None
    horario_visita: str
    comentario: str | None
