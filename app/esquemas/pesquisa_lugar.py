"""Contratos da pesquisa de lugares. A busca não grava o catálogo."""

from decimal import Decimal
from typing import Literal

from pydantic import Field, PrivateAttr, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.lugar import Latitude, Longitude, LugarSaida

CategoriaDeLugar = Literal[
    "restaurante",
    "cafeteria",
    "bar",
    "balada",
    "museu",
    "parque",
    "compras",
    "hospedagem",
    "aeroporto",
    "ponto_turistico",
    "atracao",
    "atividade",
    "outros",
]


class PedidoDePesquisa(EsquemaCadastro):
    """Filtros da busca textual. Coordenadas e raio vêm juntos."""

    texto: str | None = Field(
        default=None,
        max_length=200,
        description="Nome, categoria livre ou texto da pesquisa.",
        examples=["museu"],
    )
    destino: str | None = Field(
        default=None,
        max_length=120,
        description="Cidade ou destino que contextualiza o texto.",
        examples=["Lisboa"],
    )
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    raio_metros: int | None = Field(
        default=None,
        ge=1,
        le=50000,
        description="Raio em metros, obrigatório quando há coordenadas. O máximo do Google é 50000.",
    )
    categoria: CategoriaDeLugar | None = Field(
        default=None,
        description="Categoria estável do ViaGen. Vira o tipo incluído na Places API.",
    )
    limite: int = Field(
        default=10,
        ge=1,
        le=20,
        description="Quantidade máxima de resultados. O Google aceita até 20 nesta busca.",
    )

    @model_validator(mode="after")
    def _pedido_util(self) -> "PedidoDePesquisa":
        if not self.texto and not self.destino and self.categoria is None:
            raise PydanticCustomError("value_error", "valor inválido")
        tem_latitude = self.latitude is not None
        tem_longitude = self.longitude is not None
        if tem_latitude != tem_longitude:
            raise PydanticCustomError("value_error", "valor inválido")
        if (tem_latitude or self.raio_metros is not None) and not (
            tem_latitude and tem_longitude and self.raio_metros is not None
        ):
            raise PydanticCustomError("value_error", "valor inválido")
        return self


class FotoDeLugar(EsquemaSaida):
    """Referência da fotografia. O arquivo não é baixado nesta etapa."""

    referencia: str
    largura: int | None = None
    altura: int | None = None


class ResultadoDePesquisa(EsquemaSaida):
    """Lugar devolvido pelo Google. Campos ausentes ficam nulos."""

    id_google: str
    nome_do_lugar: str
    endereco_completo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    sigla_do_pais: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    categoria: str | None = None
    avaliacao: float | None = None
    quantidade_de_avaliacoes: int | None = None
    faixa_de_preco: str | None = None
    horarios: list[str] | None = None
    telefone: str | None = None
    site: str | None = None
    fotografias: list[FotoDeLugar] = Field(default_factory=list)
    ja_cadastrado: bool = False
    # Tipos do Google só para a identificação de paradas. Atributo privado: não entra
    # no JSON, no OpenAPI nem na validação, então o contrato da pesquisa não muda.
    _tipos: list[str] = PrivateAttr(default_factory=list)
    _tipo_principal: str | None = PrivateAttr(default=None)

    @property
    def tipo_principal(self) -> str | None:
        """`primaryType` do Google. Só para decidir a aceitação e o log; não é serializado."""

        return self._tipo_principal

    @property
    def tipos(self) -> list[str]:
        return self._tipos


class PedidoDeSelecao(EsquemaCadastro):
    """Lugar escolhido. O servidor relê o Google e não aceita o restante do resultado."""

    id_google: str = Field(min_length=1, max_length=300)

    @field_validator("id_google")
    @classmethod
    def _codigo_do_lugar(cls, valor: str) -> str:
        if "/" in valor or any(caractere.isspace() for caractere in valor):
            raise PydanticCustomError("value_error", "valor inválido")
        return valor


class SelecaoDeLugar(EsquemaSaida):
    """Catálogo depois da escolha. `criado` falso reutiliza o lugar já gravado."""

    lugar: LugarSaida
    criado: bool
