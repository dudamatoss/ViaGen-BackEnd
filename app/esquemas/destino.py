"""Contratos do destino.

A viagem chega pelo serviço. A ordem também: o cadastro não escolhe a
posição e a atualização não a troca. O lugar, quando vem, é só o
identificador. A existência dele fica no serviço.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador


def _recusar_nulo(valor: object) -> object:
    if valor is None:
        raise PydanticCustomError("string_type", "tipo inválido")
    return valor


class CadastroDeDestino(EsquemaCadastro):
    """Um nome informado para a viagem. O texto não é dividido em outros destinos."""

    nome_destino: str = Field(
        min_length=1,
        description="Nome escrito pela pessoa. Não fica em branco.",
        examples=["Paris"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar já cadastrado. A existência fica no serviço.",
    )


class AtualizacaoDeDestino(EsquemaAtualizacao):
    """Nome e lugar editáveis. A viagem e a posição ficam de fora."""

    nome_destino: str | None = Field(
        default=None,
        min_length=1,
        description="Nome do destino. Nulo não substitui o gravado.",
        examples=["Paris"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar do destino. Ausente conserva; nulo apaga.",
    )

    @field_validator("nome_destino", mode="before")
    @classmethod
    def _nome_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor)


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
    id_lugar: Identificador | None
