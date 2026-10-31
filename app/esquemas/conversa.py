"""Contrato da conversa. A viagem chega pelo serviço, não por um corpo de cadastro."""

import uuid
from datetime import datetime

from app.validacao import ModeloApi


class ConversaSaida(ModeloApi):
    """Conversa devolvida. Não inclui as mensagens."""

    id: uuid.UUID
    id_da_viagem: uuid.UUID
    data_criacao: datetime
    data_atualizacao: datetime
