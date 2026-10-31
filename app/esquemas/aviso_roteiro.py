"""Contratos do aviso de roteiro. Os códigos gravados são os do banco."""

import re
import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_CONFERENCIAS = {
    "formato": "formato",
    "coerencia_com_o_pedido": "coerencia_com_o_pedido",
    "lugar": "lugar",
    "horario": "horario",
    "trajeto": "trajeto",
}
_DECISOES = {
    "nao_mostrar": "nao_mostrar",
    "mostrar_com_aviso": "mostrar_com_aviso",
}
_PROBLEMA = re.compile(r"^[a-z0-9_]{1,64}$")


def _codigo_de(tabela: dict[str, str], valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return tabela[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _problema(valor: object) -> str:
    if not isinstance(valor, str) or _PROBLEMA.fullmatch(valor.strip()) is None:
        raise ValueError("valor não permitido")
    return valor.strip()


class _CamposDeAviso(ModeloApi):
    """Conferência gravada antes de mostrar a proposta. Os vínculos são opcionais."""

    conferencia: str
    decisao: str
    problema: str
    mensagem: str = Field(min_length=1)
    id_chamada: uuid.UUID | None = None
    id_parada: uuid.UUID | None = None

    @field_validator("conferencia", mode="before")
    @classmethod
    def _normalizar_conferencia(cls, valor: object) -> str:
        return _codigo_de(_CONFERENCIAS, valor)

    @field_validator("decisao", mode="before")
    @classmethod
    def _normalizar_decisao(cls, valor: object) -> str:
        return _codigo_de(_DECISOES, valor)

    @field_validator("problema", mode="before")
    @classmethod
    def _normalizar_problema(cls, valor: object) -> str:
        return _problema(valor)


class CadastroDeAvisoRoteiro(_CamposDeAviso):
    """Aviso novo. A proposta vem do serviço. A data fica com o banco."""


class AtualizacaoDeAvisoRoteiro(_CamposDeAviso):
    """Substitui a conferência, a decisão, os textos e os vínculos opcionais."""


class AvisoRoteiroSaida(ModeloApi):
    """Aviso devolvido. Não inclui proposta, chamada nem parada aninhadas."""

    id: uuid.UUID
    id_proposta: uuid.UUID
    id_chamada: uuid.UUID | None
    id_parada: uuid.UUID | None
    conferencia: str
    decisao: str
    problema: str
    mensagem: str
    data_criacao: datetime
