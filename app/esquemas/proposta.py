"""Contratos da proposta. O status gravado é o código do banco."""

import uuid
from datetime import date, datetime

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_STATUS = {
    "rascunho": "rascunho",
    "aprovado": "aprovado",
    "aprovado_com_ressalvas": "aprovado_com_ressalvas",
    "bloqueado": "bloqueado",
}


def _status(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return _STATUS[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


class _CamposDeProposta(ModeloApi):
    """Dados do roteiro que a pessoa informa. A versão e a marca de atual ficam no serviço."""

    data_inicio: date
    quantidade_de_dias: int = Field(gt=0)
    status_exibicao: str = "rascunho"

    @field_validator("status_exibicao", mode="before")
    @classmethod
    def _normalizar_status(cls, valor: object) -> str:
        return _status(valor)


class CadastroDeProposta(_CamposDeProposta):
    """Nova versão da viagem. Nasce sem ser a proposta que aparece na lista."""


class AtualizacaoDeProposta(ModeloApi):
    """Substitui data, duração e status. O status precisa ser enviado."""

    data_inicio: date
    quantidade_de_dias: int = Field(gt=0)
    status_exibicao: str

    @field_validator("status_exibicao", mode="before")
    @classmethod
    def _normalizar_status(cls, valor: object) -> str:
        return _status(valor)


class PropostaSaida(ModeloApi):
    """Versão devolvida. Não inclui dias, avisos nem geração."""

    id: uuid.UUID
    id_da_viagem: uuid.UUID
    numero_da_proposta: int
    status_exibicao: str
    atual: bool
    data_inicio: date
    quantidade_de_dias: int
    data_criacao: datetime


class DiaDeProposta(ModeloApi):
    """Dia já gravado da proposta. Não inclui as paradas."""

    id: uuid.UUID
    numero_do_dia: int
    data_dia: date
    titulo_do_dia: str | None


class PropostaDetalhe(PropostaSaida):
    """Proposta com os dias consultados no repositório."""

    dias: list[DiaDeProposta]
