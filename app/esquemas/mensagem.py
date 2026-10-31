"""Contratos da mensagem. O remetente gravado é o código do banco."""

import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_QUEM = {
    "usuario": "usuario",
    "assistente": "assistente",
}


def _quem(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return _QUEM[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


class _Texto(ModeloApi):
    """Fala exibida no chat. A ordem fica com o serviço."""

    quem_escreveu: str
    texto_da_mensagem: str = Field(min_length=1)

    @field_validator("quem_escreveu", mode="before")
    @classmethod
    def _normalizar_quem(cls, valor: object) -> str:
        return _quem(valor)


class CadastroDeMensagem(_Texto):
    """Mensagem nova. A geração, se vier, é a tentativa já gravada na mesma viagem."""

    id_da_geracao: uuid.UUID | None = None


class AtualizacaoDeMensagem(_Texto):
    """Substitui o remetente e o texto. A ordem e o horário de envio permanecem."""


class MensagemSaida(ModeloApi):
    """Mensagem devolvida. Não inclui a conversa nem a geração."""

    id: uuid.UUID
    id_da_conversa: uuid.UUID
    ordem_da_mensagem: int
    quem_escreveu: str
    texto_da_mensagem: str
    data_envio: datetime
