"""Contratos do destino. A ordem fica com o serviço, não com um campo novo."""

import uuid

from pydantic import Field

from app.validacao import ModeloApi


class CadastroDeDestino(ModeloApi):
    """Um nome informado para a viagem. O texto não é dividido em outros destinos."""

    nome_destino: str = Field(min_length=1)
    id_lugar: uuid.UUID | None = None


class AtualizacaoDeDestino(ModeloApi):
    """Nome e lugar que substituem o destino. A posição continua na viagem."""

    nome_destino: str = Field(min_length=1)
    id_lugar: uuid.UUID | None = None


class ReordenacaoDeDestinos(ModeloApi):
    """Identificadores da viagem, na ordem em que devem ficar. 1 é o primeiro."""

    ids: list[uuid.UUID]


class DestinoSaida(ModeloApi):
    """Destino devolvido. Não inclui a viagem nem o lugar aninhados."""

    id: uuid.UUID
    id_da_viagem: uuid.UUID
    ordem_do_destino: int
    nome_destino: str
    id_lugar: uuid.UUID | None
