"""Mapeamento da tabela `trajetos`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Trajeto(Base):
    """Deslocamento entre duas paradas, gravado em `trajetos`.

    `id` nasce com `gen_random_uuid()` no banco. `id_saida` e `id_chegada`
    apontam para paradas diferentes. Cada uma é única: uma parada tem no
    máximo um trajeto de saída e um de chegada. Excluir a parada apaga o
    trajeto que a usa. Não há coluna de custo nem desenho da rota.
    """

    __tablename__ = "trajetos"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="trajetos_pkey"),
        ForeignKeyConstraint(
            ["id_saida"],
            ["paradas.id"],
            name="trajetos_id_saida_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_chegada"],
            ["paradas.id"],
            name="trajetos_id_chegada_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("id_saida <> id_chegada", name="trajetos_pontas_diferentes"),
        CheckConstraint(
            "distancia_em_metros IS NULL OR distancia_em_metros >= 0",
            name="trajetos_distancia",
        ),
        CheckConstraint(
            "tempo_em_segundos IS NULL OR tempo_em_segundos >= 0",
            name="trajetos_tempo",
        ),
        CheckConstraint("assinatura IS NULL OR assinatura ~ '^[0-9a-f]{16}$'", name="trajetos_assinatura"),
        UniqueConstraint("id_saida", name="indice_unico_saida_do_trajeto"),
        UniqueConstraint("id_chegada", name="indice_unico_chegada_do_trajeto"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_saida: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_chegada: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    transporte: Mapped[str | None] = mapped_column(Text)
    distancia_em_metros: Mapped[int | None] = mapped_column(Integer)
    tempo_em_segundos: Mapped[int | None] = mapped_column(Integer)
    servico: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'rotas_do_google'"),
    )
    data_calculo: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    # T17: impressão digital (16 hex) do trecho medido. Nula nas linhas anteriores: valem pelos ids consecutivos.
    assinatura: Mapped[str | None] = mapped_column(Text)
    parada_saida: Mapped["Parada"] = relationship(
        "Parada",
        foreign_keys="Trajeto.id_saida",
        back_populates="trajeto_saida",
    )
    parada_chegada: Mapped["Parada"] = relationship(
        "Parada",
        foreign_keys="Trajeto.id_chegada",
        back_populates="trajeto_chegada",
    )
