"""Mapeamento da tabela `conversas`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Conversa(Base):
    """Conversa do assistente exclusiva de uma viagem.

    `id` nasce com `gen_random_uuid()` no banco. `id_da_viagem` é único,
    então cada viagem tem no máximo uma conversa. Excluir a viagem apaga
    a conversa. Excluir a conversa apaga as mensagens.
    """

    __tablename__ = "conversas"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="conversas_pkey"),
        ForeignKeyConstraint(
            ["id_da_viagem"],
            ["viagens.id"],
            name="conversas_id_da_viagem_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        UniqueConstraint("id_da_viagem", name="indice_unica_conversa_da_viagem"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_da_viagem: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    data_criacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    data_atualizacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    viagem: Mapped["Viagem"] = relationship(back_populates="conversa")
    mensagens: Mapped[list["Mensagem"]] = relationship(
        "Mensagem",
        back_populates="conversa",
        passive_deletes="all",
    )


from app.modelos import mensagem as _mensagem

assert _mensagem.Mensagem.__tablename__ == "mensagens"
