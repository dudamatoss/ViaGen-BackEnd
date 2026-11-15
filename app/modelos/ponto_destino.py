"""Mapeamento da tabela `pontos_destino`. Não cria a tabela."""

import uuid

from sqlalchemy import (
    CheckConstraint,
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


class PontoDestino(Base):
    """Ponto turístico escolhido para um destino.

    `id` nasce com `gen_random_uuid()` no banco. Excluir o destino apaga
    as seleções. `id_google` é o Place ID do ponto e não aponta para
    `lugares`. O mesmo Place ID pode existir em destinos diferentes.
    """

    __tablename__ = "pontos_destino"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pontos_destino_pkey"),
        ForeignKeyConstraint(
            ["id_do_destino"],
            ["destinos.id"],
            name="pontos_destino_id_do_destino_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("ordem > 0", name="pontos_destino_ordem"),
        UniqueConstraint(
            "id_do_destino",
            "ordem",
            name="indice_unico_ordem_do_ponto",
        ),
        UniqueConstraint(
            "id_do_destino",
            "id_google",
            name="indice_unico_ponto_no_destino",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_do_destino: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordem: Mapped[int] = mapped_column(Integer, nullable=False)
    nome: Mapped[str] = mapped_column(Text, nullable=False)
    id_google: Mapped[str] = mapped_column(Text, nullable=False)
    texto: Mapped[str | None] = mapped_column(Text)
    local: Mapped[str | None] = mapped_column(Text)
    cidade: Mapped[str | None] = mapped_column(Text)
    pais: Mapped[str | None] = mapped_column(Text)
    destino: Mapped["Destino"] = relationship(back_populates="pontos")


from app.modelos import destino as _destino

assert _destino.Destino.__tablename__ == "destinos"
