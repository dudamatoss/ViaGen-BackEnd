"""Contratos da chamada à IA. Os códigos gravados são os do banco."""

import re
import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_MOTIVOS = {
    "extrair_dados": "extrair_dados",
    "gerar_roteiro": "gerar_roteiro",
    "corrigir_roteiro": "corrigir_roteiro",
}
_RESULTADOS = {
    "concluida": "concluida",
    "falhou": "falhou",
    "recusada": "recusada",
}
_CODIGO = re.compile(r"^[a-z0-9_]{1,64}$")


def _codigo_de(tabela: dict[str, str], valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return tabela[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _codigo_erro(valor: object) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str) or _CODIGO.fullmatch(valor.strip()) is None:
        raise ValueError("valor não permitido")
    return valor.strip()


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    return texto or None


class CadastroDeChamadaIA(ModeloApi):
    """Chamada nova. A geração vem do serviço. Contagens e custo já vêm calculados."""

    ordem_da_chamada: int = Field(gt=0)
    fornecedor: str = Field(min_length=1)
    modelo: str = Field(min_length=1)
    esforco: str | None = None
    modo_de_raciocinio: str | None = None
    motivo: str
    resultado: str
    texto_enviado_para_ia: int | None = Field(default=None, ge=0)
    texto_reusado: int | None = Field(default=None, ge=0)
    texto_resposta: int | None = Field(default=None, ge=0)
    custo_dolar: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=6,
    )
    codigo_erro: str | None = None
    data_inicio: datetime
    data_fim: datetime | None = None

    @field_validator("motivo", mode="before")
    @classmethod
    def _normalizar_motivo(cls, valor: object) -> str:
        return _codigo_de(_MOTIVOS, valor)

    @field_validator("resultado", mode="before")
    @classmethod
    def _normalizar_resultado(cls, valor: object) -> str:
        return _codigo_de(_RESULTADOS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _normalizar_codigo_erro(cls, valor: object) -> str | None:
        return _codigo_erro(valor)

    @field_validator("esforco", "modo_de_raciocinio", mode="before")
    @classmethod
    def _texto_vazio(cls, valor: object) -> object:
        return _texto_opcional(valor)


class AtualizacaoDeChamadaIA(ModeloApi):
    """Substitui resultado e consumo. A identidade da chamada permanece."""

    resultado: str
    texto_enviado_para_ia: int | None = Field(default=None, ge=0)
    texto_reusado: int | None = Field(default=None, ge=0)
    texto_resposta: int | None = Field(default=None, ge=0)
    custo_dolar: Decimal | None = Field(
        default=None,
        ge=0,
        max_digits=12,
        decimal_places=6,
    )
    codigo_erro: str | None = None
    data_fim: datetime | None = None

    @field_validator("resultado", mode="before")
    @classmethod
    def _normalizar_resultado(cls, valor: object) -> str:
        return _codigo_de(_RESULTADOS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _normalizar_codigo_erro(cls, valor: object) -> str | None:
        return _codigo_erro(valor)


class ChamadaIASaida(ModeloApi):
    """Chamada devolvida. Não inclui geração nem aviso aninhados."""

    id: uuid.UUID
    id_geracao: uuid.UUID
    ordem_da_chamada: int
    fornecedor: str
    modelo: str
    esforco: str | None
    modo_de_raciocinio: str | None
    motivo: str
    resultado: str
    texto_enviado_para_ia: int | None
    texto_reusado: int | None
    texto_resposta: int | None
    custo_dolar: Decimal | None
    codigo_erro: str | None
    data_inicio: datetime
    data_fim: datetime | None
