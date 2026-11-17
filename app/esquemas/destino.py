"""Contratos do destino.

A viagem chega pelo serviço. A ordem também: o cadastro não escolhe a
posição e a atualização não a troca. O lugar interno, quando vem, é só o
identificador UUID. O Place ID da cidade fica em outro campo e não
substitui esse UUID. A existência do lugar fica no serviço. Os pontos
turísticos escolhidos entram na mesma requisição e guardam o Place ID
do ponto, que também não é UUID de `lugares`.
"""

import uuid

from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.configuracao import limites
from app.esquemas.tipos import Identificador, TextoOpcional
from app.localidades.paises import sigla_conhecida


def _recusar_nulo(valor: object) -> object:
    if valor is None:
        raise PydanticCustomError("string_type", "tipo inválido")
    return valor


def _sigla_iso(valor: object) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    if not texto:
        return None
    if len(texto) != 2 or not texto.isascii() or not texto.isalpha():
        raise PydanticCustomError("string_pattern_mismatch", "formato inválido")
    sigla = texto.upper()
    if not sigla_conhecida(sigla):
        raise PydanticCustomError("value_error", "valor inválido")
    return sigla


def _dias(valor: object) -> object:
    if valor is None:
        return None
    if isinstance(valor, bool) or isinstance(valor, float):
        raise PydanticCustomError("int_type", "tipo inválido")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            raise PydanticCustomError("int_type", "tipo inválido")
        return texto
    raise PydanticCustomError("int_type", "tipo inválido")


def _dias_positivos(valor: int | None) -> int | None:
    if valor is None:
        return None
    if valor < 1:
        raise PydanticCustomError("greater_than", "valor inválido")
    if valor > limites().viagen_limite_dias_maximo:
        raise PydanticCustomError("less_than_equal", "valor fora do limite")
    return valor


def _place_id(valor: str) -> str:
    if "/" in valor or any(caractere.isspace() for caractere in valor):
        raise PydanticCustomError("string_pattern_mismatch", "formato inválido")
    try:
        uuid.UUID(valor)
    except ValueError:
        return valor
    raise PydanticCustomError("value_error", "valor inválido")


def _pontos_unicos(pontos: list["PontoDoDestino"]) -> None:
    vistos: set[str] = set()
    for ponto in pontos:
        if ponto.id_google in vistos:
            raise PydanticCustomError("value_error", "valor inválido")
        vistos.add(ponto.id_google)


class PontoDoDestino(EsquemaCadastro):
    """Seleção de um ponto turístico. O Place ID não cadastra `lugares`."""

    nome: str = Field(
        max_length=200,
        min_length=1,
        description="Nome mostrado na sugestão.",
        examples=["Coliseu"],
    )
    id_google: str = Field(
        min_length=1,
        max_length=300,
        description="Place ID do ponto. Não é o UUID de lugares.id.",
        examples=["ChIJcoliseu"],
    )
    texto: TextoOpcional = Field(
        max_length=500,
        default=None,
        description="Descrição completa, quando a sugestão a trouxe.",
    )
    local: TextoOpcional = Field(
        max_length=300,
        default=None,
        description="Linha de localização, sem o nome do ponto.",
    )
    cidade: TextoOpcional = Field(max_length=120, default=None, description="Cidade, quando a sugestão a trouxe.")
    pais: TextoOpcional = Field(max_length=120, default=None, description="País, quando a sugestão o trouxe.")

    @field_validator("id_google")
    @classmethod
    def _codigo_do_ponto(cls, valor: str) -> str:
        return _place_id(valor)


class PontoDestinoSaida(EsquemaSaida):
    """Ponto escolhido devolvido com o destino. Sem o catálogo de lugares."""

    id: Identificador
    id_do_destino: Identificador
    ordem: int
    nome: str
    id_google: str
    texto: str | None = None
    local: str | None = None
    cidade: str | None = None
    pais: str | None = None


class CadastroDeDestino(EsquemaCadastro):
    """Um nome informado para a viagem. O texto não é dividido em outros destinos."""

    nome_destino: str = Field(
        max_length=120,
        min_length=1,
        description=(
            "Nome usado pelos fluxos já publicados. No formulário, é o nome "
            "da cidade escolhida. Não fica em branco."
        ),
        examples=["Roma"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar já cadastrado. A existência fica no serviço. Não aceita Place ID.",
    )
    pais: TextoOpcional = Field(
        max_length=120,
        default=None,
        description="Nome do país selecionado. Vazio fica nulo.",
        examples=["Itália"],
    )
    sigla_do_pais: str | None = Field(
        default=None,
        description="ISO 3166-1 alpha-2 do catálogo local. Vazio fica nulo.",
        examples=["IT"],
    )
    cidade: TextoOpcional = Field(
        max_length=120,
        default=None,
        description="Nome da cidade selecionada. Vazio fica nulo. Não substitui o nome do destino.",
        examples=["Roma"],
    )
    id_google_cidade: TextoOpcional = Field(
        max_length=300,
        default=None,
        description="Place ID da cidade. Identificador externo, não é UUID de lugares.",
        examples=["ChIJpermanencia"],
    )
    quantidade_de_dias: int | None = Field(
        default=None,
        description="Dias de permanência neste destino. Inteiro maior que zero.",
        examples=[5],
    )

    @field_validator("sigla_do_pais", mode="before")
    @classmethod
    def _sigla_informada(cls, valor: object) -> str | None:
        return _sigla_iso(valor)

    @field_validator("id_google_cidade")
    @classmethod
    def _codigo_da_cidade(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        return _place_id(valor)

    @field_validator("quantidade_de_dias", mode="before")
    @classmethod
    def _dias_informados(cls, valor: object) -> object:
        return _dias(valor)

    pontos: list[PontoDoDestino] = Field(
        max_length=limites().viagen_limite_pontos_por_destino,
        default_factory=list,
        description=(
            "Pontos turísticos escolhidos para este destino, na ordem da seleção. "
            "Lista vazia não grava ponto. O mesmo Place ID não se repete."
        ),
    )

    @field_validator("quantidade_de_dias")
    @classmethod
    def _dias_validos(cls, valor: int | None) -> int | None:
        return _dias_positivos(valor)

    @model_validator(mode="after")
    def _sem_ponto_repetido(self) -> "CadastroDeDestino":
        _pontos_unicos(self.pontos)
        return self


class AtualizacaoDeDestino(EsquemaAtualizacao):
    """Campos editáveis. A viagem e a posição ficam de fora."""

    nome_destino: str | None = Field(
        max_length=120,
        default=None,
        min_length=1,
        description="Nome do destino. Nulo não substitui o gravado.",
        examples=["Roma"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar do destino. Ausente conserva; nulo apaga. Não aceita Place ID.",
    )
    pais: TextoOpcional = Field(
        max_length=120,
        default=None,
        description="País. Ausente conserva; vazio ou nulo apaga.",
        examples=["Itália"],
    )
    sigla_do_pais: str | None = Field(
        default=None,
        description="ISO 3166-1 alpha-2. Ausente conserva; vazio ou nulo apaga.",
        examples=["IT"],
    )
    cidade: TextoOpcional = Field(
        max_length=120,
        default=None,
        description="Cidade. Ausente conserva; vazio ou nulo apaga.",
        examples=["Roma"],
    )
    id_google_cidade: TextoOpcional = Field(
        max_length=300,
        default=None,
        description="Place ID da cidade. Ausente conserva; vazio ou nulo apaga.",
        examples=["ChIJpermanencia"],
    )
    quantidade_de_dias: int | None = Field(
        default=None,
        description="Dias neste destino. Ausente conserva; nulo apaga.",
        examples=[5],
    )
    pontos: list[PontoDoDestino] | None = Field(
        max_length=limites().viagen_limite_pontos_por_destino,
        default=None,
        description=(
            "Substitui as seleções deste destino. Ausente conserva. "
            "Lista vazia remove todas. Nulo é recusado."
        ),
    )

    @field_validator("nome_destino", mode="before")
    @classmethod
    def _nome_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor)

    @field_validator("sigla_do_pais", mode="before")
    @classmethod
    def _sigla_informada(cls, valor: object) -> str | None:
        return _sigla_iso(valor)

    @field_validator("id_google_cidade")
    @classmethod
    def _codigo_da_cidade(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        return _place_id(valor)

    @field_validator("quantidade_de_dias", mode="before")
    @classmethod
    def _dias_informados(cls, valor: object) -> object:
        return _dias(valor)

    @field_validator("quantidade_de_dias")
    @classmethod
    def _dias_validos(cls, valor: int | None) -> int | None:
        return _dias_positivos(valor)

    @field_validator("pontos", mode="before")
    @classmethod
    def _lista_de_pontos(cls, valor: object) -> object:
        if valor is None:
            raise PydanticCustomError("list_type", "tipo inválido")
        return valor

    @model_validator(mode="after")
    def _sem_ponto_repetido(self) -> "AtualizacaoDeDestino":
        if self.pontos is not None:
            _pontos_unicos(self.pontos)
        return self


class ReordenacaoDeDestinos(EsquemaCadastro):
    """Identificadores da viagem, na ordem em que devem ficar. 1 é o primeiro."""

    ids: list[Identificador] = Field(
        description="Todos os destinos da viagem, na ordem desejada.",
        examples=[["6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"]],
    )


class DestinoSaida(EsquemaSaida):
    """Destino devolvido. Não inclui a viagem nem o lugar aninhados."""

    id: Identificador
    id_da_viagem: Identificador = Field(description="Viagem a que o destino pertence.")
    ordem_do_destino: int
    nome_destino: str
    id_lugar: Identificador | None = None
    pais: str | None = None
    sigla_do_pais: str | None = None
    cidade: str | None = None
    id_google_cidade: str | None = None
    quantidade_de_dias: int | None = None
    pontos: list[PontoDestinoSaida] = Field(
        default_factory=list,
        description="Seleções deste destino, na ordem gravada.",
    )
