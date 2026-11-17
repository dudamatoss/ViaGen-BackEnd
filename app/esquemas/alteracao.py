"""Plano de alteração devolvido ao cliente.

Os campos saem do backend depois da leitura da resposta. A interpretação
não grava parada. `executada` só fica verdadeiro no endpoint de confirmação.
"""

import uuid
from datetime import datetime, time
from typing import Literal

from pydantic import Field

from app.esquemas.base import EsquemaSaida

TipoDeOperacao = Literal[
    "adicionar_parada",
    "remover_atividade",
    "substituir_lugar",
    "alterar_horarios",
    "reorganizar_sequencia",
    "transferir_entre_dias",
    "adaptar_preferencias",
]


class OperacaoPlanejada(EsquemaSaida):
    """Uma operação já resolvida contra a proposta vigente.

    Os identificadores, quando existem, foram encontrados pelo backend no
    contexto autorizado. O texto do modelo não escolhe esses valores.
    """

    referencia: str
    tipo: TipoDeOperacao
    entidade: Literal["parada", "dia", "roteiro"]
    id_do_dia: uuid.UUID | None = None
    id_da_parada: uuid.UUID | None = None
    id_do_lugar: uuid.UUID | None = None
    numero_do_dia: int | None = None
    numero_do_dia_destino: int | None = None
    ordem_no_dia: int | None = None
    ordem_no_dia_destino: int | None = None
    nome_da_parada: str | None = None
    nome_novo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    hora_de_inicio: time | None = None
    hora_de_fim: time | None = None
    duracao_em_minutos: int | None = None
    nova_ordem: list[int] = Field(default_factory=list)
    explicacao: str
    justificativa: str = ""
    valida: bool
    codigo: str | None = None


class PlanoDeAlteracao(EsquemaSaida):
    """Leitura do turno. A lista pode reunir operações relacionadas.

    A interpretação preenche no máximo uma operação. `pode_executar`
    só fica verdadeiro depois que a confirmação pendente foi gravada.
    """

    classificacao: Literal["pergunta", "sugestao", "alteracao", "esclarecimento"]
    situacao: Literal["ausente", "interpretada", "validada"]
    executada: bool = False
    pode_executar: bool = False
    exige_confirmacao: bool
    id_da_confirmacao: uuid.UUID | None = None
    referencia_de_confirmacao: str | None = None
    resumo: str
    codigo: str | None = None
    operacoes: list[OperacaoPlanejada] = Field(default_factory=list)
    informacoes_ausentes: list[str] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    impactos: list[str] = Field(default_factory=list)
    expira_em: datetime | None = Field(
        default=None,
        description="Instante em que a confirmação pendente deixa de valer. Só vem com `pode_executar`.",
    )
    pergunta_de_confirmacao: str | None = Field(
        default=None,
        description="Texto fixo do componente de confirmação. Só vem com `pode_executar`.",
    )
