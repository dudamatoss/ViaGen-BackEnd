"""Contrato do preenchimento das hospedagens faltantes (Tarefa 20, D1)."""

from typing import Literal

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.tipos import Identificador

MotivoDaPendencia = Literal[
    "desligado", "destino_sem_localidade", "nenhum_hotel_confirmado", "cota_do_google", "google_indisponivel"
]


class HospedagemPreenchida(EsquemaSaida):
    ordem_do_destino: int
    cidade: str
    dias: list[int]
    id_da_parada: Identificador
    numero_do_dia: int
    nome: str


class HospedagemPendente(EsquemaSaida):
    ordem_do_destino: int
    cidade: str
    dias: list[int]
    motivo: MotivoDaPendencia


class PreenchimentoDeHospedagens(EsquemaSaida):
    preenchidas: list[HospedagemPreenchida] = Field(default_factory=list)
    pendentes: list[HospedagemPendente] = Field(default_factory=list)
    dias_desatualizados: list[Identificador] = Field(
        default_factory=list, description="Dias cuja rota mudou. O endpoint não chama o Routes."
    )
