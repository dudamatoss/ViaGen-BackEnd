"""Contratos do aviso de roteiro.

A proposta chega pelo serviço. Conferência e decisão são os códigos do
CHECK. Chamada e parada, quando vêm, são só identificadores. A combinação
com o status da proposta fica na aplicação.
"""

import re

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante

_CONFERENCIAS = frozenset(
    {"formato", "coerencia_com_o_pedido", "lugar", "horario", "trajeto"}
)
_DECISOES = frozenset({"nao_mostrar", "mostrar_com_aviso"})
_PROBLEMA = re.compile(r"^[a-z0-9_]{1,64}$")


def _codigo(tabela: frozenset[str], valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in tabela:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _problema(valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if _PROBLEMA.fullmatch(codigo):
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


class CadastroDeAvisoRoteiro(EsquemaCadastro):
    """Aviso novo. A proposta vem do serviço. A data fica com o banco."""

    conferencia: str = Field(
        description="Código do CHECK: formato, coerencia_com_o_pedido, lugar, horario ou trajeto.",
        examples=["formato"],
    )
    decisao: str = Field(
        description="Código do CHECK: nao_mostrar ou mostrar_com_aviso.",
        examples=["mostrar_com_aviso"],
    )
    problema: str = Field(
        description="Nome curto do problema, até 64 caracteres em minúsculas, dígitos e _.",
        examples=["formato_incompleto"],
    )
    mensagem: str = Field(
        max_length=1000,
        min_length=1,
        description="Frase que a pessoa lê. Não fica em branco. Até 1000 caracteres (a coluna não tem teto).",
        examples=["Falta um dia no roteiro."],
    )
    id_chamada: Identificador | None = Field(
        default=None,
        description="Chamada da mesma viagem. Ausente não liga chamada.",
    )
    id_parada: Identificador | None = Field(
        default=None,
        description="Parada da mesma proposta. Ausente não liga parada.",
    )

    @field_validator("conferencia", mode="before")
    @classmethod
    def _conferencia_informada(cls, valor: object) -> str:
        return _codigo(_CONFERENCIAS, valor)

    @field_validator("decisao", mode="before")
    @classmethod
    def _decisao_informada(cls, valor: object) -> str:
        return _codigo(_DECISOES, valor)

    @field_validator("problema", mode="before")
    @classmethod
    def _problema_informado(cls, valor: object) -> str:
        return _problema(valor)


class AtualizacaoDeAvisoRoteiro(EsquemaAtualizacao):
    """Conferência, textos e vínculos. A proposta e a data de criação ficam de fora."""

    conferencia: str | None = Field(
        default=None,
        description="Código da conferência. Ausente conserva; nulo é recusado.",
        examples=["horario"],
    )
    decisao: str | None = Field(
        default=None,
        description="Código da decisão. Ausente conserva; nulo é recusado.",
        examples=["nao_mostrar"],
    )
    problema: str | None = Field(
        default=None,
        description="Nome curto do problema. Ausente conserva; nulo é recusado.",
        examples=["fora_do_horario"],
    )
    mensagem: str | None = Field(
        max_length=1000,
        default=None,
        min_length=1,
        description="Frase exibida. Ausente conserva; nulo é recusado.",
        examples=["A visita fica fora do horário."],
    )
    id_chamada: Identificador | None = Field(
        default=None,
        description="Chamada ligada ao aviso. Ausente conserva; nulo apaga.",
    )
    id_parada: Identificador | None = Field(
        default=None,
        description="Parada ligada ao aviso. Ausente conserva; nulo apaga.",
    )

    @field_validator("conferencia", mode="before")
    @classmethod
    def _conferencia_informada(cls, valor: object) -> str:
        return _codigo(_CONFERENCIAS, valor)

    @field_validator("decisao", mode="before")
    @classmethod
    def _decisao_informada(cls, valor: object) -> str:
        return _codigo(_DECISOES, valor)

    @field_validator("problema", mode="before")
    @classmethod
    def _problema_informado(cls, valor: object) -> str:
        return _problema(valor)

    @field_validator("mensagem", mode="before")
    @classmethod
    def _mensagem_informada(cls, valor: object) -> object:
        return _recusar_nulo(valor, "string_type")


class AvisoRoteiroSaida(EsquemaSaida):
    """Aviso devolvido. Não inclui proposta, chamada nem parada aninhadas."""

    id: Identificador
    id_proposta: Identificador = Field(description="Proposta a que o aviso pertence.")
    id_chamada: Identificador | None
    id_parada: Identificador | None
    conferencia: str
    decisao: str
    problema: str
    mensagem: str
    data_criacao: Instante = Field(description="Momento em que o resultado foi gravado.")
