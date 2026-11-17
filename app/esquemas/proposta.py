"""Contratos da proposta.

A viagem chega pelo serviço. O número da versão e a marca de atual também.
O status gravado é o código do CHECK. A combinação com `atual` e a
unicidade da proposta visível ficam no serviço e no banco.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import (
    Booleano,
    Dia,
    Identificador,
    Instante,
    QuantidadeDeDias,
    dia_na_faixa_ampla,
)

_STATUS = frozenset(
    {
        "rascunho",
        "aprovado",
        "aprovado_com_ressalvas",
        "bloqueado",
    }
)


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


def _status(valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in _STATUS:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


class CadastroDeProposta(EsquemaCadastro):
    """Nova versão da viagem. Nasce sem ser a proposta que aparece na lista."""

    data_inicio: Dia = Field(description="Dia em que esta proposta começa.")
    quantidade_de_dias: QuantidadeDeDias = Field(
        description="Duração em dias, maior que zero.",
        examples=[4],
    )
    status_exibicao: str = Field(
        default="rascunho",
        description="Código do CHECK. Ausente fica rascunho.",
        examples=["rascunho"],
    )

    @field_validator("data_inicio")
    @classmethod
    def _data_na_faixa(cls, valor):
        return dia_na_faixa_ampla(valor)

    @field_validator("status_exibicao", mode="before")
    @classmethod
    def _status_informado(cls, valor: object) -> str:
        return _status(valor)


class AtualizacaoDeProposta(EsquemaAtualizacao):
    """Data, duração e status. A viagem, o número e a marca de atual ficam de fora."""

    data_inicio: Dia | None = Field(
        default=None,
        description="Dia de início. Nulo não substitui o gravado.",
    )
    quantidade_de_dias: QuantidadeDeDias | None = Field(
        default=None,
        description="Duração em dias. Nulo não substitui a gravada.",
        examples=[4],
    )
    status_exibicao: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["aprovado"],
    )

    @field_validator("data_inicio", mode="before")
    @classmethod
    def _dia_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "date_type")

    @field_validator("data_inicio")
    @classmethod
    def _data_na_faixa(cls, valor):
        return dia_na_faixa_ampla(valor)

    @field_validator("quantidade_de_dias", mode="before")
    @classmethod
    def _dias_informados(cls, valor: object) -> object:
        return _recusar_nulo(valor, "int_type")

    @field_validator("status_exibicao", mode="before")
    @classmethod
    def _status_informado(cls, valor: object) -> str:
        return _status(valor)


class PropostaSaida(EsquemaSaida):
    """Versão devolvida. Não inclui dias, avisos nem geração."""

    id: Identificador
    id_da_viagem: Identificador = Field(description="Viagem dona da proposta.")
    numero_da_proposta: int
    status_exibicao: str
    atual: Booleano
    data_inicio: Dia
    quantidade_de_dias: int
    data_criacao: Instante


class DiaDeProposta(EsquemaSaida):
    """Dia já gravado da proposta. Não inclui as paradas."""

    id: Identificador
    numero_do_dia: int
    data_dia: Dia
    titulo_do_dia: str | None


class PropostaDetalhe(PropostaSaida):
    """Proposta com os dias já consultados. Não embute a viagem."""

    dias: list[DiaDeProposta]
