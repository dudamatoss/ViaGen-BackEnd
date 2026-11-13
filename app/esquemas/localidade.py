"""Contratos da pesquisa de países e de cidades. Nenhum dos dois grava o catálogo."""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES

_SIGLAS = frozenset(sigla for sigla, _nome in CATALOGO_DE_PAISES)


class PedidoDePesquisaDePais(EsquemaCadastro):
    """Termo digitado no autocomplete de país."""

    termo: str = Field(
        min_length=1,
        max_length=80,
        description="Nome parcial ou completo do país. Vazio não é consultado.",
        examples=["ita"],
    )


class PaisSaida(EsquemaSaida):
    """País da lista ISO. Não representa cidade nem estabelecimento."""

    nome: str = Field(description="Nome do país em português.", examples=["Itália"])
    sigla: str = Field(
        min_length=2,
        max_length=2,
        description="Código ISO 3166-1 alpha-2.",
        examples=["IT"],
    )


class PedidoDePesquisaDeCidade(EsquemaCadastro):
    """Termo e país já escolhido. A sigla restringe a consulta."""

    termo: str = Field(
        min_length=1,
        max_length=120,
        description="Nome parcial ou completo da cidade.",
        examples=["Rom"],
    )
    sigla_do_pais: str = Field(
        min_length=2,
        max_length=2,
        description="Código ISO 3166-1 alpha-2 do país selecionado.",
        examples=["IT"],
    )

    @field_validator("sigla_do_pais")
    @classmethod
    def _sigla_atribuida(cls, valor: str) -> str:
        sigla = valor.upper()
        if not sigla.isalpha() or sigla not in _SIGLAS:
            raise PydanticCustomError("value_error", "valor inválido")
        return sigla


class CidadeSaida(EsquemaSaida):
    """Cidade sugerida pelo autocomplete. Não traz avaliação, foto nem endereço de estabelecimento."""

    nome: str = Field(description="Nome da cidade.", examples=["Roma"])
    id_google: str = Field(
        description="Place ID devolvido pelo Google.",
        examples=["ChIJexemplo"],
    )
    texto: str | None = Field(
        default=None,
        description="Texto de apresentação, quando o Google envia a descrição completa.",
        examples=["Roma, Itália"],
    )
