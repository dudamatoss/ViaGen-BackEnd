"""Contratos das preferências.

O banco grava o código do `CHECK`. O rótulo listado no dicionário entra
neste contrato e sai como esse código. A posse da conta e a segunda linha
ficam no serviço.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, TextoOpcional

_ESTILOS = {
    "relaxante": "relaxante",
    "Relaxante": "relaxante",
    "equilibrado": "equilibrado",
    "Equilibrado": "equilibrado",
    "aventureiro": "aventureiro",
    "Aventureiro": "aventureiro",
    "cultural": "cultural",
    "Cultural": "cultural",
    "luxo": "luxo",
    "Luxo": "luxo",
    "economico": "economico",
    "Econômico": "economico",
}

_ACOMODACOES = {
    "hotel": "hotel",
    "Hotel": "hotel",
    "hostel": "hostel",
    "Hostel": "hostel",
    "apartamento": "apartamento",
    "Apartamento": "apartamento",
    "pousada": "pousada",
    "Pousada": "pousada",
    "resort": "resort",
    "Resort": "resort",
}


def _codigo(valor: object, tabela: dict[str, str]) -> object:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("literal_error", "valor não permitido")
    texto = valor.strip()
    if texto == "":
        return None
    try:
        return tabela[texto]
    except KeyError:
        raise PydanticCustomError("literal_error", "valor não permitido") from None


class _CamposDePreferencia:
    """Os quatro textos da seção. Nenhum é obrigatório na coluna."""

    estilo_de_viagem: str | None = Field(
        default=None,
        description="Estilo gravado. Aceita o código do CHECK ou o rótulo do dicionário.",
        examples=["economico"],
    )
    tipo_de_acomodacao: str | None = Field(
        default=None,
        description="Acomodação gravada. Aceita o código do CHECK ou o rótulo do dicionário.",
        examples=["hotel"],
    )
    interesses: TextoOpcional = Field(
        max_length=500,
        default=None,
        description="Texto livre. Vazio fica nulo.",
        examples=["museus"],
    )
    destinos_que_quer_evitar: TextoOpcional = Field(
        max_length=500,
        default=None,
        description="Texto livre. Vazio fica nulo.",
        examples=["aeroportos lotados"],
    )

    @field_validator("estilo_de_viagem", mode="before")
    @classmethod
    def _estilo(cls, valor: object) -> object:
        return _codigo(valor, _ESTILOS)

    @field_validator("tipo_de_acomodacao", mode="before")
    @classmethod
    def _acomodacao(cls, valor: object) -> object:
        return _codigo(valor, _ACOMODACOES)


class CadastroDePreferencia(_CamposDePreferencia, EsquemaCadastro):
    """Primeira linha da conta. A chave chega pelo serviço, não por este corpo."""


class AtualizacaoDePreferencia(_CamposDePreferencia, EsquemaAtualizacao):
    """Perfil editável. Campo ausente conserva; nulo ou vazio apaga."""


class PreferenciaSaida(EsquemaSaida):
    """Preferências devolvidas com os códigos do banco. Sem a conta aninhada."""

    id_do_usuario: Identificador = Field(description="Conta dona da linha.")
    estilo_de_viagem: str | None
    tipo_de_acomodacao: str | None
    interesses: str | None
    destinos_que_quer_evitar: str | None
    data_atualizacao: Instante
