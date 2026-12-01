"""Mapeamento da tabela `trechos_da_hospedagem`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.persistencia import Base


class TrechoDaHospedagem(Base):
    """Trecho que fecha o dia em torno da hospedagem ou do aeroporto (Tarefa 12).

    `chegada` (T17, dia 1) sai do aeroporto de chegada, `id_lugar`, até o hotel do dia, `id_parada`.
    `ida` sai de `id_lugar` (hospedagem ou aeroporto de chegada) até a primeira parada, `id_parada`.
    `retorno` sai da última parada, `id_parada`, até `id_lugar` (hospedagem ou aeroporto de saída).
    No máximo um de cada papel por dia. Não cabe em `trajetos`, que liga duas paradas e tem chaves
    únicas por parada. A polilinha não é gravada: volta só na resposta do cálculo do dia.
    """

    __tablename__ = "trechos_da_hospedagem"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="trechos_da_hospedagem_pkey"),
        ForeignKeyConstraint(
            ["id_do_dia"],
            ["dias_roteiro.id"],
            name="trechos_da_hospedagem_id_do_dia_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_parada"],
            ["paradas.id"],
            name="trechos_da_hospedagem_id_parada_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_lugar"],
            ["lugares.id"],
            name="trechos_da_hospedagem_id_lugar_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        CheckConstraint("papel IN ('chegada', 'ida', 'retorno')", name="trechos_da_hospedagem_papel"),
        CheckConstraint(
            "assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$'",
            name="trechos_da_hospedagem_assinatura",
        ),
        CheckConstraint(
            "tipo_do_ponto IN ('hospedagem', 'aeroporto_de_chegada', 'aeroporto_de_saida')",
            name="trechos_da_hospedagem_ponto",
        ),
        CheckConstraint(
            "distancia_em_metros IS NULL OR distancia_em_metros >= 0",
            name="trechos_da_hospedagem_distancia",
        ),
        CheckConstraint(
            "tempo_em_segundos IS NULL OR tempo_em_segundos >= 0",
            name="trechos_da_hospedagem_tempo",
        ),
        UniqueConstraint("id_do_dia", "papel", name="indice_unico_trecho_do_dia"),
        Index("indice_trecho_da_hospedagem_parada", text("id_parada")),
        Index("indice_trecho_da_hospedagem_lugar", text("id_lugar")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_do_dia: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    papel: Mapped[str] = mapped_column(Text, nullable=False)
    id_parada: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_lugar: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tipo_do_ponto: Mapped[str] = mapped_column(Text, nullable=False)
    transporte: Mapped[str | None] = mapped_column(Text)
    distancia_em_metros: Mapped[int | None] = mapped_column(Integer)
    tempo_em_segundos: Mapped[int | None] = mapped_column(Integer)
    servico: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'rotas_do_google'"),
    )
    data_calculo: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    # T17: impressão digital (16 hex) do trecho medido. Nula nas linhas anteriores: valem pelos ids do plano.
    assinatura: Mapped[str | None] = mapped_column(Text)
