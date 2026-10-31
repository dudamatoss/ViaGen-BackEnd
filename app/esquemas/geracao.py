"""Contratos da geração. Os códigos gravados são os do banco."""

import re
import uuid
from datetime import datetime

from pydantic import field_validator

from app.validacao import ModeloApi

_ORIGEM = {
    "planejamento_inicial": "planejamento_inicial",
    "ajuste_do_assistente": "ajuste_do_assistente",
}
_STATUS = {
    "pendente": "pendente",
    "em_andamento": "em_andamento",
    "concluida": "concluida",
    "bloqueada": "bloqueada",
    "falhou": "falhou",
}
_CODIGO = re.compile(r"^[a-z0-9_]{1,64}$")


def _codigo_de(tabela: dict[str, str], valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return tabela[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _codigo_erro(valor: object) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str) or _CODIGO.fullmatch(valor.strip()) is None:
        raise ValueError("valor não permitido")
    return valor.strip()


class CadastroDeGeracao(ModeloApi):
    """Tentativa nova. O status nasce `pendente` e as datas ficam com o banco."""

    origem: str
    id_mensagem: uuid.UUID | None = None
    id_proposta_gerada: uuid.UUID | None = None

    @field_validator("origem", mode="before")
    @classmethod
    def _normalizar_origem(cls, valor: object) -> str:
        return _codigo_de(_ORIGEM, valor)


class AtualizacaoDeGeracao(ModeloApi):
    """Substitui o estado e o resultado. Origem, viagem e data do pedido permanecem."""

    status_geracao: str
    id_mensagem: uuid.UUID | None = None
    id_proposta_gerada: uuid.UUID | None = None
    codigo_erro: str | None = None
    data_inicio: datetime | None = None
    data_fim: datetime | None = None

    @field_validator("status_geracao", mode="before")
    @classmethod
    def _normalizar_status(cls, valor: object) -> str:
        return _codigo_de(_STATUS, valor)

    @field_validator("codigo_erro", mode="before")
    @classmethod
    def _normalizar_codigo_erro(cls, valor: object) -> str | None:
        return _codigo_erro(valor)


class GeracaoSaida(ModeloApi):
    """Geração devolvida. Não inclui chamadas, proposta nem mensagem."""

    id: uuid.UUID
    id_da_viagem: uuid.UUID
    origem: str
    id_mensagem: uuid.UUID | None
    status_geracao: str
    id_proposta_gerada: uuid.UUID | None
    codigo_erro: str | None
    data_pedido: datetime
    data_inicio: datetime | None
    data_fim: datetime | None
