"""Contratos dos interruptores de aviso.

A conta chega pelo serviço. Cada campo é sim ou não, com o padrão da
coluna. Não há título, texto, categoria nem canal. A segunda linha e a
posse ficam no serviço.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Booleano, Identificador, Instante


def _recusar_nulo(valor: object) -> object:
    if valor is None:
        raise PydanticCustomError("bool_type", "tipo inválido")
    return valor


class CadastroDeNotificacao(EsquemaCadastro):
    """Primeira linha da conta. Campo omitido fica com o padrão do banco."""

    avisa_roteiro: Booleano = Field(
        default=True,
        description="Aviso de roteiro. Ausente fica ligado.",
        examples=[True],
    )
    avisa_viagem: Booleano = Field(
        default=True,
        description="Aviso de viagem. Ausente fica ligado.",
        examples=[True],
    )
    avisa_novidades: Booleano = Field(
        default=False,
        description="Aviso de novidades. Ausente fica desligado.",
        examples=[False],
    )


class AtualizacaoDeNotificacao(EsquemaAtualizacao):
    """Interruptores editáveis. A conta e a data ficam de fora."""

    avisa_roteiro: Booleano | None = Field(
        default=None,
        description="Aviso de roteiro. Ausente conserva; nulo é recusado.",
        examples=[True],
    )
    avisa_viagem: Booleano | None = Field(
        default=None,
        description="Aviso de viagem. Ausente conserva; nulo é recusado.",
        examples=[False],
    )
    avisa_novidades: Booleano | None = Field(
        default=None,
        description="Aviso de novidades. Ausente conserva; nulo é recusado.",
        examples=[False],
    )

    @field_validator("avisa_roteiro", "avisa_viagem", "avisa_novidades", mode="before")
    @classmethod
    def _interruptor_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor)


class NotificacaoSaida(EsquemaSaida):
    """Interruptores devolvidos. A chave é a da conta. Não inclui o usuário."""

    id_do_usuario: Identificador = Field(description="Conta dona da linha.")
    avisa_roteiro: Booleano
    avisa_viagem: Booleano
    avisa_novidades: Booleano
    data_atualizacao: Instante = Field(description="Momento da última alteração dos interruptores.")
