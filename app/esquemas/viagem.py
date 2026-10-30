"""Contratos da viagem. A faixa chega ao banco como código, não como rótulo."""

import uuid
from datetime import date, datetime

from pydantic import Field, field_validator

from app.validacao import ModeloApi

_FAIXAS = {
    "nao_definido": "nao_definido",
    "Ainda não defini": "nao_definido",
    "ate_3000": "ate_3000",
    "até 3.000": "ate_3000",
    "de_3000_a_5000": "de_3000_a_5000",
    "3.000 a 5.000": "de_3000_a_5000",
    "de_5000_a_8000": "de_5000_a_8000",
    "5.000 a 8.000": "de_5000_a_8000",
    "de_8000_a_12000": "de_8000_a_12000",
    "8.000 a 12.000": "de_8000_a_12000",
    "acima_12000": "acima_12000",
    "acima de 12.000": "acima_12000",
}


def _faixa(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    try:
        return _FAIXAS[valor.strip()]
    except KeyError:
        raise ValueError("valor não permitido") from None


def _moeda(valor: object) -> str:
    if valor == "BRL":
        return "BRL"
    raise ValueError("valor não permitido")


def _texto_opcional(valor: object) -> object:
    if valor == "":
        return None
    return valor


class _CamposDeViagem(ModeloApi):
    """Pedido do formulário. Destino, proposta e geração ficam fora deste contrato."""

    local_de_partida: str = Field(min_length=1)
    id_lugar_partida: uuid.UUID | None = None
    quantidade_de_dias: int = Field(gt=0)
    quantidade_de_viajantes: int = Field(gt=0)
    data_de_inicio: date
    faixa_de_orcamento: str
    moeda: str = "BRL"
    atracoes: str | None = None
    observacoes: str | None = None
    link_da_imagem_de_capa: str | None = None
    resumo_do_roteiro: str | None = None

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _normalizar_faixa(cls, valor: object) -> str:
        return _faixa(valor)

    @field_validator("moeda", mode="before")
    @classmethod
    def _restringir_moeda(cls, valor: object) -> str:
        return _moeda(valor)

    @field_validator(
        "atracoes",
        "observacoes",
        "link_da_imagem_de_capa",
        "resumo_do_roteiro",
        mode="before",
    )
    @classmethod
    def _vazio_fica_nulo(cls, valor: object) -> object:
        return _texto_opcional(valor)


class CadastroDeViagem(_CamposDeViagem):
    """Viagem que a pessoa abre. O dono vem do serviço, não deste corpo."""


class AtualizacaoDeViagem(_CamposDeViagem):
    """Conjunto do pedido que substitui a linha. Não transfere a viagem de conta."""


class ViagemSaida(ModeloApi):
    """Pedido devolvido com os códigos do banco. Não inclui destinos nem propostas."""

    id: uuid.UUID
    id_do_usuario: uuid.UUID
    local_de_partida: str
    id_lugar_partida: uuid.UUID | None
    quantidade_de_dias: int
    quantidade_de_viajantes: int
    data_de_inicio: date
    faixa_de_orcamento: str
    moeda: str
    atracoes: str | None
    observacoes: str | None
    link_da_imagem_de_capa: str | None
    resumo_do_roteiro: str | None
    data_criacao: datetime
    data_atualizacao: datetime
