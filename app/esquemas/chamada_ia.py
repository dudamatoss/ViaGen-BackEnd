"""Contratos da chamada à IA.

A geração chega pelo serviço. Contagens e custo já vêm calculados: são
números, não o texto enviado nem a resposta. Os códigos gravados são os
do CHECK. O aviso que aponta para a chamada fica em `avisos_roteiro`.
"""

import re
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, InteiroPositivo, TextoOpcional, ValorDecimal

_MOTIVOS = frozenset({"extrair_dados", "gerar_roteiro", "corrigir_roteiro"})
_RESULTADOS = frozenset({"concluida", "falhou", "recusada"})
_CODIGO = re.compile(r"^[a-z0-9_]{1,64}$")

CustoDolar = Annotated[
    ValorDecimal,
    Field(
        ge=0,
        max_digits=12,
        decimal_places=6,
        description="Custo em dólar, em numeric(12, 6). Nulo quando ainda não medido.",
        examples=["0.001200"],
    ),
]


def _codigo(tabela: frozenset[str], valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in tabela:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _codigo_erro(valor: object) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, str):
        codigo = valor.strip()
        if _CODIGO.fullmatch(codigo):
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _contagem(valor: object) -> object:
    if valor is None:
        return None
    if isinstance(valor, bool) or isinstance(valor, float):
        raise PydanticCustomError("int_type", "tipo inválido")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        return valor.strip()
    raise PydanticCustomError("int_type", "tipo inválido")


class CadastroDeChamadaIA(EsquemaCadastro):
    """Chamada nova. A geração vem do serviço. Contagens e custo já vêm calculados."""

    ordem_da_chamada: InteiroPositivo = Field(
        le=1000,
        description="Posição na geração. O CHECK exige maior que zero. 1 é a primeira.",
        examples=[1],
    )
    fornecedor: str = Field(
        max_length=64,
        min_length=1,
        description="Nome do serviço. Não fica em branco.",
        examples=["openai"],
    )
    modelo: str = Field(
        max_length=128,
        min_length=1,
        description="Identificador oficial do modelo. Não fica em branco.",
        examples=["gpt-6-luna"],
    )
    esforco: TextoOpcional = Field(
        max_length=32,
        default=None,
        description="Quanto foi pedido para a IA pensar. Vazio fica nulo.",
    )
    modo_de_raciocinio: TextoOpcional = Field(
        max_length=32,
        default=None,
        description="Modo enviado, se houver. Vazio fica nulo.",
    )
    motivo: str = Field(
        description="Código do CHECK: extrair_dados, gerar_roteiro ou corrigir_roteiro.",
        examples=["gerar_roteiro"],
    )
    resultado: str = Field(
        description="Código do CHECK: concluida, falhou ou recusada.",
        examples=["concluida"],
    )
    texto_enviado_para_ia: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem de pedaços enviados. Não é o texto. Nulo quando ainda não medido.",
        examples=[12],
    )
    texto_reusado: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem de pedaços reaproveitados. Não é o texto. Nulo quando ainda não medido.",
        examples=[0],
    )
    texto_resposta: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem de pedaços da resposta. Não é o texto. Nulo quando ainda não medido.",
        examples=[8],
    )
    custo_dolar: CustoDolar | None = None
    codigo_erro: str | None = Field(
        max_length=64,
        default=None,
        description="Nome curto do erro, até 64 caracteres em minúsculas, dígitos e _.",
        examples=["tempo_esgotado"],
    )
    data_inicio: Instante = Field(description="Quando a consulta começou.")
    data_fim: Instante | None = Field(
        default=None,
        description="Quando a consulta terminou. Nulo enquanto não terminou.",
    )

    @field_validator("motivo", mode="before")
    @classmethod
    def _motivo_informado(cls, valor: object) -> str:
        return _codigo(_MOTIVOS, valor)

    @field_validator("resultado", mode="before")
    @classmethod
    def _resultado_informado(cls, valor: object) -> str:
        return _codigo(_RESULTADOS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _erro_informado(cls, valor: object) -> str | None:
        return _codigo_erro(valor)

    @field_validator("texto_enviado_para_ia", "texto_reusado", "texto_resposta", mode="before")
    @classmethod
    def _contagem_informada(cls, valor: object) -> object:
        return _contagem(valor)


class AtualizacaoDeChamadaIA(EsquemaAtualizacao):
    """Resultado, consumo e fim. Geração, ordem e identidade da chamada ficam de fora."""

    resultado: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["falhou"],
    )
    texto_enviado_para_ia: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem enviada. Ausente conserva; nulo apaga.",
        examples=[12],
    )
    texto_reusado: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem reaproveitada. Ausente conserva; nulo apaga.",
        examples=[0],
    )
    texto_resposta: int | None = Field(
        le=2000000000,
        default=None,
        ge=0,
        description="Contagem da resposta. Ausente conserva; nulo apaga.",
        examples=[8],
    )
    custo_dolar: CustoDolar | None = Field(
        default=None,
        description="Custo em dólar. Ausente conserva; nulo apaga.",
    )
    codigo_erro: str | None = Field(
        max_length=64,
        default=None,
        description="Nome curto do erro. Ausente conserva; nulo apaga.",
        examples=["tempo_esgotado"],
    )
    data_fim: Instante | None = Field(
        default=None,
        description="Fim da consulta. Ausente conserva; nulo apaga.",
    )

    @field_validator("resultado", mode="before")
    @classmethod
    def _resultado_informado(cls, valor: object) -> str:
        return _codigo(_RESULTADOS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _erro_informado(cls, valor: object) -> str | None:
        return _codigo_erro(valor)

    @field_validator("texto_enviado_para_ia", "texto_reusado", "texto_resposta", mode="before")
    @classmethod
    def _contagem_informada(cls, valor: object) -> object:
        return _contagem(valor)


class ChamadaIASaida(EsquemaSaida):
    """Chamada devolvida. Não inclui geração nem aviso aninhados."""

    id: Identificador
    id_geracao: Identificador = Field(description="Geração a que a chamada pertence.")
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
    custo_dolar: CustoDolar | None
    codigo_erro: str | None
    data_inicio: Instante
    data_fim: Instante | None


class ChamadaIAResumo(EsquemaSaida):
    """O pouco que a resposta de um turno ou de uma geração mostra sobre a chamada (AUD-39).

    Sem fornecedor, modelo, esforço, modo de raciocínio, contagens de texto, custo
    nem horários. O detalhe completo continua em `GET .../chamadas-ia`, só do dono.
    """

    id: Identificador
    resultado: str = Field(description="concluida, falhou ou recusada.")
    codigo_erro: str | None = Field(description="Nome curto do erro, quando houve.")
