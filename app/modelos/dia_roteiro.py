"""Mapeamento da tabela `dias_roteiro`. Não cria a tabela."""

import uuid
from datetime import date

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class DiaRoteiro(Base):
    """Dia do calendário de uma proposta.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a proposta apaga
    os dias. O dia é identificado pelo número e pela data, ambos únicos
    dentro da proposta. Os trajetos entre paradas ainda não têm modelo.
    """

    __tablename__ = "dias_roteiro"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="dias_roteiro_pkey"),
        ForeignKeyConstraint(
            ["id_proposta"],
            ["propostas.id"],
            name="dias_roteiro_id_proposta_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("numero_do_dia > 0", name="dias_numero"),
        UniqueConstraint("id_proposta", "numero_do_dia", name="indice_unico_numero_do_dia"),
        UniqueConstraint("id_proposta", "data_dia", name="indice_unico_data_do_dia"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_proposta: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    numero_do_dia: Mapped[int] = mapped_column(Integer, nullable=False)
    data_dia: Mapped[date] = mapped_column(Date, nullable=False)
    titulo_do_dia: Mapped[str | None] = mapped_column(Text)
    proposta: Mapped["Proposta"] = relationship(back_populates="dias")
    paradas: Mapped[list["Parada"]] = relationship(
        "Parada",
        back_populates="dia",
        passive_deletes=True,
    )


from app.modelos import parada as _parada

assert _parada.Parada.__tablename__ == "paradas"
