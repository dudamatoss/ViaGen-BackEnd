"""Contratos da geração.

A viagem chega pelo serviço. A origem não muda depois do cadastro.
Os códigos gravados são os do CHECK. Mensagem e proposta, quando vêm,
são só identificadores. Custo, modelo e contagem ficam em `chamadas_ia`.
"""

import re

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.pendencia import Conflito, ObrigatorioSaida, Pendencia
from app.esquemas.tipos import Identificador, Instante

_ORIGENS = frozenset({"planejamento_inicial", "ajuste_do_assistente"})
_STATUS = frozenset({"pendente", "em_andamento", "concluida", "bloqueada", "falhou"})
_CODIGO = re.compile(r"^[a-z0-9_]{1,64}$")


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


class CadastroDeGeracao(EsquemaCadastro):
    """Tentativa nova. O status nasce pendente e as datas ficam com o banco."""

    origem: str = Field(
        description="Código do CHECK: planejamento_inicial ou ajuste_do_assistente.",
        examples=["planejamento_inicial"],
    )
    id_mensagem: Identificador | None = Field(
        default=None,
        description="Fala da mesma viagem que pediu o ajuste. Ausente não liga mensagem.",
    )
    id_proposta_gerada: Identificador | None = Field(
        default=None,
        description="Proposta já gravada na mesma viagem. Ausente não liga proposta.",
    )

    @field_validator("origem", mode="before")
    @classmethod
    def _origem_informada(cls, valor: object) -> str:
        return _codigo(_ORIGENS, valor)


class AtualizacaoDeGeracao(EsquemaAtualizacao):
    """Estado, vínculos e datas de trabalho. Viagem, origem e pedido ficam de fora."""

    status_geracao: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["em_andamento"],
    )
    id_mensagem: Identificador | None = Field(
        default=None,
        description="Fala ligada à tentativa. Ausente conserva; nulo apaga.",
    )
    id_proposta_gerada: Identificador | None = Field(
        default=None,
        description="Proposta produzida. Ausente conserva; nulo apaga.",
    )
    codigo_erro: str | None = Field(
        max_length=64,
        default=None,
        description="Nome curto do erro, até 64 caracteres em minúsculas, dígitos e _.",
        examples=["tempo_esgotado"],
    )
    data_inicio: Instante | None = Field(
        default=None,
        description="Quando o trabalho começou. Ausente conserva; nulo apaga.",
    )
    data_fim: Instante | None = Field(
        default=None,
        description="Quando o trabalho terminou. Ausente conserva; nulo apaga.",
    )

    @field_validator("status_geracao", mode="before")
    @classmethod
    def _status_informado(cls, valor: object) -> str:
        return _codigo(_STATUS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _erro_informado(cls, valor: object) -> str | None:
        return _codigo_erro(valor)


class GeracaoSaida(EsquemaSaida):
    """Geração devolvida. Não inclui chamadas, proposta nem mensagem."""

    id: Identificador
    id_da_viagem: Identificador = Field(description="Viagem a que a tentativa pertence.")
    origem: str
    id_mensagem: Identificador | None
    status_geracao: str
    id_proposta_gerada: Identificador | None
    codigo_erro: str | None
    data_pedido: Instante = Field(description="Quando a pessoa pediu para gerar.")
    data_inicio: Instante | None
    data_fim: Instante | None
    # T18 (aditivos, derivados na leitura): rascunho completo? O que falta? Nulo quando a tentativa não tem rascunho.
    completa: bool | None = Field(default=None, description="Sem pendências nem ponto obrigatório sem janela (T18).")
    pendencias: list[Pendencia] = Field(default_factory=list)
    total_de_locais: int | None = None
    locais_confirmados: int | None = None
    obrigatorios: list[ObrigatorioSaida] = Field(default_factory=list, description="Só no GET de uma tentativa.")
    conflitos: list[Conflito] = Field(default_factory=list, description="Só no GET de uma tentativa (sem alternativas).")
