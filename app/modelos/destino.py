"""Mapeamento da tabela `destinos`. Não cria a tabela."""

import uuid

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
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Destino(Base):
    """Destino informado para uma viagem.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a viagem apaga
    os destinos. `id_lugar` aponta para `lugares` e o banco impede apagar
    esse lugar enquanto o destino o referencia.
    """

    __tablename__ = "destinos"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="destinos_pkey"),
        ForeignKeyConstraint(
            ["id_da_viagem"],
            ["viagens.id"],
            name="destinos_id_da_viagem_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_lugar"],
            ["lugares.id"],
            name="destinos_id_lugar_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordem_do_destino > 0", name="destinos_ordem"),
        UniqueConstraint(
            "id_da_viagem",
            "ordem_do_destino",
            name="indice_unico_destino_na_viagem",
        ),
        Index("indice_lugar_do_destino", text("id_lugar")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_da_viagem: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordem_do_destino: Mapped[int] = mapped_column(Integer, nullable=False)
    nome_destino: Mapped[str] = mapped_column(Text, nullable=False)
    id_lugar: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    viagem: Mapped["Viagem"] = relationship(back_populates="destinos")
    lugar: Mapped["Lugar | None"] = relationship(back_populates="destinos")


from app.modelos import lugar as _lugar

assert _lugar.Lugar.__tablename__ == "lugares"
