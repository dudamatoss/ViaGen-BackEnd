"""Contratos do lugar.

O catálogo é compartilhado. O código do Google é único no banco; esta
camada só confere o texto. As duas coordenadas vêm juntas ou ficam vazias.
Destino, parada e viagem não entram na resposta. Não há consulta ao mapa.
"""

from typing import Annotated, Any

from pydantic import Field, PrivateAttr, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, TextoOpcional, ValorDecimal

_TIPOS = frozenset({"busca_de_texto_no_google", "geocodificacao"})

Latitude = Annotated[
    ValorDecimal,
    Field(
        ge=-90,
        le=90,
        max_digits=9,
        decimal_places=6,
        description="Latitude entre -90 e 90, em numeric(9, 6).",
    ),
]
Longitude = Annotated[
    ValorDecimal,
    Field(
        ge=-180,
        le=180,
        max_digits=9,
        decimal_places=6,
        description="Longitude entre -180 e 180, em numeric(9, 6).",
    ),
]


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


def _tipo(valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in _TIPOS:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _sigla(valor: object) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    if not texto:
        return None
    if len(texto) < 2:
        raise PydanticCustomError("string_too_short", "tamanho inválido")
    if len(texto) > 2:
        raise PydanticCustomError("string_too_long", "tamanho inválido")
    return texto


def _coordenadas_juntas(modelo: Any) -> Any:
    veio_latitude = "latitude" in modelo.model_fields_set
    veio_longitude = "longitude" in modelo.model_fields_set
    incompletas = veio_latitude != veio_longitude
    diferentes = (modelo.latitude is None) != (modelo.longitude is None)
    if incompletas or diferentes:
        raise PydanticCustomError("value_error", "valor inválido")
    return modelo


TETO_DO_NOME = 300
TETO_DO_ENDERECO = 600
TETO_DE_CIDADE_E_PAIS = 200


def aparar(valor: str | None, teto: int) -> str | None:
    """Corta texto vindo do Google que passe do teto do contrato (nome, endereço, cidade, país).

    Não inventa nada: só encurta. Sem isso, um nome muito longo devolvido pelo Google
    derrubaria a seleção ou a identificação com erro interno (AUD-09).
    """

    if valor is None or len(valor) <= teto:
        return valor
    return valor[:teto].rstrip()


class CadastroDeLugar(EsquemaCadastro):
    """Lugar já reconhecido. Esta camada não consulta o Google."""

    id_google: str = Field(
        max_length=TETO_DO_NOME,
        min_length=1,
        description="Código externo do lugar. A unicidade fica no serviço e no banco.",
        examples=["google-paris"],
    )
    nome_do_lugar: str = Field(
        max_length=TETO_DO_NOME,
        min_length=1,
        description="Nome do lugar. Não fica em branco.",
        examples=["Paris"],
    )
    endereco_completo: TextoOpcional = Field(
        max_length=TETO_DO_ENDERECO,
        default=None,
        description="Endereço. Vazio fica nulo.",
    )
    cidade: TextoOpcional = Field(max_length=TETO_DE_CIDADE_E_PAIS, default=None, description="Cidade. Vazio fica nulo.")
    pais: TextoOpcional = Field(max_length=TETO_DE_CIDADE_E_PAIS, default=None, description="País. Vazio fica nulo.")
    sigla_do_pais: str | None = Field(
        default=None,
        description="Duas letras, quando conhecidas. Vazio fica nulo.",
        examples=["FR"],
    )
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    tipo_busca: str = Field(
        description="Código do CHECK: busca de texto ou geocodificação.",
        examples=["busca_de_texto_no_google"],
    )

    # Tipos do Google só para a identificação de paradas. Atributo privado: não é
    # campo do contrato, não é validado e não é gravado em `lugares`.
    _tipos: list[str] = PrivateAttr(default_factory=list)
    _tipo_principal: str | None = PrivateAttr(default=None)

    @property
    def tipo_principal(self) -> str | None:
        return self._tipo_principal

    @property
    def tipos(self) -> list[str]:
        return self._tipos

    @field_validator("tipo_busca", mode="before")
    @classmethod
    def _tipo_informado(cls, valor: object) -> str:
        return _tipo(valor)

    @field_validator("sigla_do_pais", mode="before")
    @classmethod
    def _sigla_informada(cls, valor: object) -> str | None:
        return _sigla(valor)

    @model_validator(mode="after")
    def _par_de_coordenadas(self) -> "CadastroDeLugar":
        return _coordenadas_juntas(self)


class AtualizacaoDeLugar(EsquemaAtualizacao):
    """Dados do catálogo. A data da consulta permanece a gravada."""

    id_google: str | None = Field(
        max_length=TETO_DO_NOME,
        default=None,
        min_length=1,
        description="Código externo. Nulo não substitui o gravado.",
        examples=["google-paris"],
    )
    nome_do_lugar: str | None = Field(
        max_length=TETO_DO_NOME,
        default=None,
        min_length=1,
        description="Nome. Nulo não substitui o gravado.",
        examples=["Paris"],
    )
    endereco_completo: TextoOpcional = Field(
        max_length=TETO_DO_ENDERECO,
        default=None,
        description="Endereço. Ausente conserva; vazio ou nulo apaga.",
    )
    cidade: TextoOpcional = Field(
        max_length=TETO_DE_CIDADE_E_PAIS,
        default=None,
        description="Cidade. Ausente conserva; vazio ou nulo apaga.",
    )
    pais: TextoOpcional = Field(
        max_length=TETO_DE_CIDADE_E_PAIS,
        default=None,
        description="País. Ausente conserva; vazio ou nulo apaga.",
    )
    sigla_do_pais: str | None = Field(
        default=None,
        description="Duas letras. Ausente conserva; vazio ou nulo apaga.",
        examples=["FR"],
    )
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    tipo_busca: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["geocodificacao"],
    )

    @field_validator("id_google", "nome_do_lugar", mode="before")
    @classmethod
    def _texto_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "string_type")

    @field_validator("tipo_busca", mode="before")
    @classmethod
    def _tipo_informado(cls, valor: object) -> str:
        return _tipo(valor)

    @field_validator("sigla_do_pais", mode="before")
    @classmethod
    def _sigla_informada(cls, valor: object) -> str | None:
        return _sigla(valor)

    @model_validator(mode="after")
    def _par_de_coordenadas(self) -> "AtualizacaoDeLugar":
        return _coordenadas_juntas(self)


class LugarSaida(EsquemaSaida):
    """Lugar devolvido. Não inclui viagens, destinos nem paradas."""

    id: Identificador
    id_google: str
    nome_do_lugar: str
    endereco_completo: str | None
    cidade: str | None
    pais: str | None
    sigla_do_pais: str | None
    latitude: Latitude | None
    longitude: Longitude | None
    tipo_busca: str
    data_consulta: Instante
