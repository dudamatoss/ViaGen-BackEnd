"""Mapeamento da tabela `destinos`. Não cria a tabela."""

import uuid

from sqlalchemy import (
    CHAR,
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
    esse lugar enquanto o destino o referencia. `id_google_cidade` é o
    Place ID da cidade e não aponta para `lugares`. País, cidade e a
    permanência podem ficar vazios nos registros anteriores.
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
        CheckConstraint(
            "sigla_do_pais IS NULL OR sigla_do_pais ~ '^[A-Z]{2}$'",
            name="destinos_sigla",
        ),
        CheckConstraint(
            "quantidade_de_dias IS NULL OR quantidade_de_dias > 0",
            name="destinos_dias",
        ),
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
    pais: Mapped[str | None] = mapped_column(Text)
    sigla_do_pais: Mapped[str | None] = mapped_column(CHAR(2))
    cidade: Mapped[str | None] = mapped_column(Text)
    id_google_cidade: Mapped[str | None] = mapped_column(Text)
    quantidade_de_dias: Mapped[int | None] = mapped_column(Integer)
    viagem: Mapped["Viagem"] = relationship(back_populates="destinos")
    lugar: Mapped["Lugar | None"] = relationship(back_populates="destinos")
    pontos: Mapped[list["PontoDestino"]] = relationship(
        back_populates="destino",
        passive_deletes="all",
    )


from app.modelos import lugar as _lugar
from app.modelos import ponto_destino as _ponto_destino

assert _ponto_destino.PontoDestino.__tablename__ == "pontos_destino"

assert _lugar.Lugar.__tablename__ == "lugares"
