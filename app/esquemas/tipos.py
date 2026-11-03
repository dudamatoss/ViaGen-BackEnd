"""Tipos reutilizáveis dos contratos.

Cada tipo corresponde a uma coluna do PostgreSQL e aceita o texto do JSON
sem transformar um número solto em data, horário ou identificador. A escala
e a lista de códigos de cada coluna continuam no contrato da entidade.
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BeforeValidator, Field
from pydantic_core import PydanticCustomError


def _texto_ou_tipo(valor: object, tipo: type, codigo: str) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if type(valor) is tipo:
        return valor
    raise PydanticCustomError(codigo, "tipo inválido")


def _identificador(valor: object) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, uuid.UUID):
        return valor
    raise PydanticCustomError("uuid_type", "tipo inválido")


def _dia(valor: object) -> object:
    return _texto_ou_tipo(valor, date, "date_type")


def _instante(valor: object) -> object:
    return _texto_ou_tipo(valor, datetime, "datetime_type")


def _horario(valor: object) -> object:
    return _texto_ou_tipo(valor, time, "time_type")


def _sem_fuso(valor: object) -> object:
    if isinstance(valor, time) and valor.tzinfo is not None:
        raise PydanticCustomError("timezone_naive", "valor inválido")
    return valor


def _decimal(valor: object) -> object:
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        raise PydanticCustomError("decimal_type", "tipo inválido")
    return valor


def _inteiro(valor: object) -> object:
    if isinstance(valor, bool) or isinstance(valor, float):
        raise PydanticCustomError("int_type", "tipo inválido")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        return valor.strip()
    raise PydanticCustomError("int_type", "tipo inválido")


def _booleano(valor: object) -> object:
    if isinstance(valor, bool):
        return valor
    raise PydanticCustomError("bool_type", "tipo inválido")


def _texto_opcional(valor: object) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    return texto or None


Identificador = Annotated[
    uuid.UUID,
    BeforeValidator(_identificador),
    Field(
        description="Identificador UUID.",
        examples=["6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"],
    ),
]
Dia = Annotated[
    date,
    BeforeValidator(_dia),
    Field(
        description="Data de calendário, no formato AAAA-MM-DD.",
        examples=["2026-11-03"],
    ),
]
Horario = Annotated[
    time,
    BeforeValidator(_horario),
    AfterValidator(_sem_fuso),
    Field(
        description="Horário sem fuso, no formato HH:MM:SS.",
        examples=["09:30:00"],
    ),
]
Instante = Annotated[
    AwareDatetime,
    BeforeValidator(_instante),
    Field(
        description="Instante com fuso, no formato ISO-8601.",
        examples=["2026-11-03T19:00:00Z"],
    ),
]
ValorDecimal = Annotated[
    Decimal,
    BeforeValidator(_decimal),
    Field(
        description="Número exato. No JSON, chega e sai como texto.",
        examples=["1.250000"],
    ),
]
InteiroPositivo = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(gt=0, description="Inteiro maior que zero.", examples=[1]),
]
LimiteDePagina = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(ge=1, le=100, description="Quantidade de linhas da página.", examples=[20]),
]
Deslocamento = Annotated[
    int,
    BeforeValidator(_inteiro),
    Field(ge=0, description="Quantidade de linhas puladas.", examples=[0]),
]
Booleano = Annotated[
    bool,
    BeforeValidator(_booleano),
    Field(description="Valor lógico.", examples=[True]),
]
TextoOpcional = Annotated[
    str | None,
    BeforeValidator(_texto_opcional),
    Field(description="Texto opcional. Vazio fica nulo."),
]
