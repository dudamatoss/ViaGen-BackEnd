"""Contratos do trajeto.

As duas pontas são paradas diferentes. A existência, a ordem seguida e
a unicidade de cada ponta ficam no serviço. Distância e tempo, quando
vêm, já estão calculados. Não há custo nem desenho da rota.
"""

from typing import Any

from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, TextoOpcional


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


def _medida(valor: object) -> object:
    if valor is None:
        return None
    if isinstance(valor, bool) or isinstance(valor, float):
        raise PydanticCustomError("int_type", "tipo inválido")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        return valor.strip()
    raise PydanticCustomError("int_type", "tipo inválido")


def _servico(valor: object) -> str:
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    if not texto:
        raise PydanticCustomError("string_too_short", "tamanho inválido")
    return texto


def _pontas_diferentes(modelo: Any) -> Any:
    if "id_saida" not in modelo.model_fields_set or "id_chegada" not in modelo.model_fields_set:
        return modelo
    if modelo.id_saida == modelo.id_chegada:
        raise PydanticCustomError("value_error", "valor inválido")
    return modelo


class CadastroDeTrajeto(EsquemaCadastro):
    """Trajeto novo. Sem serviço informado, fica o padrão da coluna."""

    id_saida: Identificador = Field(description="Parada de onde o trajeto sai.")
    id_chegada: Identificador = Field(description="Parada onde o trajeto chega.")
    transporte: TextoOpcional = Field(
        max_length=40,
        default=None,
        description="Meio de transporte. A lista ainda não está fechada.",
        examples=["a pé"],
    )
    distancia_em_metros: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Distância já calculada, em metros. Nulo quando ainda não medida.",
        examples=[400],
    )
    tempo_em_segundos: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Tempo já calculado, em segundos. Nulo quando ainda não medido.",
        examples=[300],
    )
    servico: str = Field(
        max_length=64,
        default="rotas_do_google",
        min_length=1,
        description="Quem mediu. Ausente fica rotas_do_google.",
        examples=["rotas_do_google"],
    )
    data_calculo: Instante | None = Field(
        default=None,
        description="Instante da medição. Nulo quando ainda não houve cálculo.",
    )

    @field_validator("distancia_em_metros", "tempo_em_segundos", mode="before")
    @classmethod
    def _medida_informada(cls, valor: object) -> object:
        return _medida(valor)

    @field_validator("servico", mode="before")
    @classmethod
    def _servico_informado(cls, valor: object) -> str:
        return _servico(valor)

    @model_validator(mode="after")
    def _saida_diferente_da_chegada(self) -> "CadastroDeTrajeto":
        return _pontas_diferentes(self)


class AtualizacaoDeTrajeto(EsquemaAtualizacao):
    """Pontas e medidas. Uma ponta não substitui a outra."""

    id_saida: Identificador | None = Field(
        default=None,
        description="Parada de saída. Nulo não substitui a gravada.",
    )
    id_chegada: Identificador | None = Field(
        default=None,
        description="Parada de chegada. Nulo não substitui a gravada.",
    )
    transporte: TextoOpcional = Field(
        max_length=40,
        default=None,
        description="Meio de transporte. Ausente conserva; vazio ou nulo apaga.",
        examples=["a pé"],
    )
    distancia_em_metros: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Distância em metros. Ausente conserva; nulo apaga.",
        examples=[400],
    )
    tempo_em_segundos: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Tempo em segundos. Ausente conserva; nulo apaga.",
        examples=[300],
    )
    servico: str | None = Field(
        max_length=64,
        default=None,
        min_length=1,
        description="Quem mediu. Ausente conserva; nulo é recusado.",
        examples=["rotas_do_google"],
    )
    data_calculo: Instante | None = Field(
        default=None,
        description="Instante da medição. Ausente conserva; nulo apaga.",
    )

    @field_validator("id_saida", "id_chegada", mode="before")
    @classmethod
    def _ponta_informada(cls, valor: object) -> object:
        return _recusar_nulo(valor, "uuid_type")

    @field_validator("distancia_em_metros", "tempo_em_segundos", mode="before")
    @classmethod
    def _medida_informada(cls, valor: object) -> object:
        return _medida(valor)

    @field_validator("servico", mode="before")
    @classmethod
    def _servico_informado(cls, valor: object) -> str:
        return _servico(valor)

    @model_validator(mode="after")
    def _saida_diferente_da_chegada(self) -> "AtualizacaoDeTrajeto":
        return _pontas_diferentes(self)


class TrajetoSaida(EsquemaSaida):
    """Trajeto devolvido. Não inclui as paradas."""

    id: Identificador
    id_saida: Identificador = Field(description="Parada de onde o trajeto sai.")
    id_chegada: Identificador = Field(description="Parada onde o trajeto chega.")
    transporte: str | None
    distancia_em_metros: int | None
    tempo_em_segundos: int | None
    servico: str
    data_calculo: Instante | None
