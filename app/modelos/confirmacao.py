"""Mapeamento da tabela `confirmacoes`. Não cria a tabela."""

import uuid
from datetime import datetime, time
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    Time,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.persistencia import Base


class Confirmacao(Base):
    """Plano validado que só pode ser executado uma vez.

    `id` nasce com `gen_random_uuid()` no banco. O cliente devolve esse
    identificador e o servidor lê a operação da própria linha. Não há
    JSON do roteiro. Dia e parada ficam em colunas, sem chave estrangeira:
    se o roteiro mudar, a execução recusa a linha em vez de segui-la.
    """

    __tablename__ = "confirmacoes"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="confirmacoes_pkey"),
        ForeignKeyConstraint(
            ["id_do_usuario"],
            ["usuarios.id"],
            name="confirmacoes_id_do_usuario_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_da_viagem"],
            ["viagens.id"],
            name="confirmacoes_id_da_viagem_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_proposta"],
            ["propostas.id"],
            name="confirmacoes_id_proposta_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_geracao"],
            ["geracoes.id"],
            name="confirmacoes_id_geracao_fkey",
            onupdate="NO ACTION",
            ondelete="SET NULL",
        ),
        CheckConstraint(
            "situacao IN ('pendente', 'executada', 'cancelada')",
            name="confirmacoes_situacao",
        ),
        CheckConstraint(
            "tipo IN ("
            "'adicionar_parada', 'remover_atividade', 'substituir_lugar', "
            "'alterar_horarios', 'reorganizar_sequencia', 'transferir_entre_dias', "
            "'plano_composto', 'ajustar_chegada', 'deslocar_a_partir_de', 'ajustar_ritmo')",
            name="confirmacoes_tipo",
        ),
        CheckConstraint(
            "(operacoes IS NULL AND tipo IN ("
            "'adicionar_parada', 'remover_atividade', 'substituir_lugar', "
            "'alterar_horarios', 'reorganizar_sequencia', 'transferir_entre_dias')) "
            "OR (operacoes IS NOT NULL AND jsonb_typeof(operacoes) = 'array' "
            "AND jsonb_array_length(operacoes) BETWEEN 1 AND 8 "
            "AND tipo IN ('plano_composto', 'ajustar_chegada', 'deslocar_a_partir_de', 'ajustar_ritmo'))",
            name="confirmacoes_operacoes",
        ),
        CheckConstraint("entidade IN ('parada', 'dia')", name="confirmacoes_entidade"),
        CheckConstraint(
            "(ordem_no_dia IS NULL OR ordem_no_dia > 0) "
            "AND (ordem_no_dia_destino IS NULL OR ordem_no_dia_destino > 0) "
            "AND (numero_do_dia IS NULL OR numero_do_dia > 0) "
            "AND (numero_do_dia_destino IS NULL OR numero_do_dia_destino > 0)",
            name="confirmacoes_ordem",
        ),
        CheckConstraint(
            "duracao_em_minutos IS NULL OR duracao_em_minutos >= 0",
            name="confirmacoes_duracao",
        ),
        CheckConstraint(
            "nova_ordem IS NULL OR nova_ordem ~ '^[1-9][0-9]*(,[1-9][0-9]*)*$'",
            name="confirmacoes_nova_ordem",
        ),
        CheckConstraint(
            "("
            "situacao = 'pendente' AND data_execucao IS NULL AND data_cancelamento IS NULL"
            ") OR ("
            "situacao = 'executada' AND data_execucao IS NOT NULL "
            "AND data_cancelamento IS NULL"
            ") OR ("
            "situacao = 'cancelada' AND data_cancelamento IS NOT NULL "
            "AND data_execucao IS NULL"
            ")",
            name="confirmacoes_datas",
        ),
        Index(
            "indice_confirmacoes_pendentes",
            "id_da_viagem",
            "data_criacao",
            postgresql_where=text("situacao = 'pendente'"),
        ),
        Index("indice_confirmacoes_da_proposta", "id_proposta"),
        Index("indice_confirmacoes_da_geracao", "id_geracao"),
        Index("indice_confirmacoes_da_viagem_por_data", "id_da_viagem", text("data_criacao DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_do_usuario: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_da_viagem: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_proposta: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_geracao: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    situacao: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pendente'"),
    )
    tipo: Mapped[str] = mapped_column(Text, nullable=False)
    entidade: Mapped[str] = mapped_column(Text, nullable=False)
    referencia: Mapped[str] = mapped_column(Text, nullable=False)
    id_do_dia: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    id_da_parada: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    id_do_lugar: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    numero_do_dia: Mapped[int | None] = mapped_column(Integer)
    numero_do_dia_destino: Mapped[int | None] = mapped_column(Integer)
    ordem_no_dia: Mapped[int | None] = mapped_column(Integer)
    ordem_no_dia_destino: Mapped[int | None] = mapped_column(Integer)
    nome_da_parada: Mapped[str | None] = mapped_column(Text)
    nome_novo: Mapped[str | None] = mapped_column(Text)
    cidade: Mapped[str | None] = mapped_column(Text)
    pais: Mapped[str | None] = mapped_column(Text)
    hora_de_inicio: Mapped[time | None] = mapped_column(Time(timezone=False))
    hora_de_fim: Mapped[time | None] = mapped_column(Time(timezone=False))
    duracao_em_minutos: Mapped[int | None] = mapped_column(Integer)
    nova_ordem: Mapped[str | None] = mapped_column(Text)
    explicacao: Mapped[str] = mapped_column(Text, nullable=False)
    justificativa: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
    )
    estado: Mapped[str] = mapped_column(Text, nullable=False)
    data_criacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    data_execucao: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    data_cancelamento: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    # B3: plano composto. Nulo = confirmação de uma operação, nas colunas acima (linhas antigas). Com valor =
    # array de 1 a 8 operações já resolvidas (mesmas chaves de `OperacaoPlanejada`), executadas em ordem e
    # em uma só transação.
    operacoes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
