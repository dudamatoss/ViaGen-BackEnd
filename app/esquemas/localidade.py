"""Contratos da pesquisa de países, cidades e pontos turísticos.

Nenhum dos três grava o catálogo. `id_google` é o Place ID e não é o UUID de `lugares`.
"""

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


class PedidoDePesquisaDePontoTuristico(EsquemaCadastro):
    """Termo digitado depois que país e cidade já foram escolhidos. Não cria lugar."""

    termo: str = Field(
        min_length=2,
        max_length=120,
        description="Trecho do nome do ponto turístico. Campo vazio não é consultado.",
        examples=["Pão"],
    )
    sigla_do_pais: str = Field(
        min_length=2,
        max_length=2,
        description="Código ISO 3166-1 alpha-2 do país selecionado.",
        examples=["BR"],
    )
    cidade: str = Field(
        min_length=1,
        max_length=120,
        description="Nome da cidade selecionada em POST /cidades/pesquisa.",
        examples=["Rio de Janeiro"],
    )
    id_google_cidade: str = Field(
        min_length=1,
        max_length=300,
        description="Place ID da cidade selecionada. Delimita a área e não é o UUID de lugares.id.",
        examples=["ChIJrio"],
    )

    @field_validator("termo", "cidade")
    @classmethod
    def _texto_consultavel(cls, valor: str) -> str:
        if not any(caractere.isalnum() for caractere in valor):
            raise PydanticCustomError("value_error", "valor inválido")
        return valor

    @field_validator("sigla_do_pais")
    @classmethod
    def _sigla_atribuida(cls, valor: str) -> str:
        sigla = valor.upper()
        if not sigla.isalpha() or sigla not in _SIGLAS:
            raise PydanticCustomError("value_error", "valor inválido")
        return sigla

    @field_validator("id_google_cidade")
    @classmethod
    def _codigo_da_cidade(cls, valor: str) -> str:
        if "/" in valor or any(caractere.isspace() for caractere in valor):
            raise PydanticCustomError("value_error", "valor inválido")
        return valor


class PontoTuristicoSaida(EsquemaSaida):
    """Sugestão de ponto turístico. A seleção deste objeto não grava `lugares`."""

    nome: str = Field(description="Nome do estabelecimento ou ponto turístico.", examples=["Coliseu"])
    id_google: str = Field(
        description="Place ID devolvido pelo Google. Não é o UUID de lugares.id.",
        examples=["ChIJexemplo"],
    )
    texto: str | None = Field(
        default=None,
        description="Descrição completa, quando o Google a envia.",
        examples=["Coliseu, Roma, Itália"],
    )
    local: str | None = Field(
        default=None,
        description="Linha de localização, sem o nome do ponto.",
        examples=["Roma, Itália"],
    )
    cidade: str | None = Field(
        default=None,
        description="Cidade, quando a linha de localização é só cidade e país.",
        examples=["Roma"],
    )
    pais: str | None = Field(
        default=None,
        description="País em português, quando o último trecho da localização está no catálogo ISO.",
        examples=["Itália"],
    )
