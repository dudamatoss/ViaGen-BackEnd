"""Mapeamento da tabela `avisos_roteiro`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class AvisoRoteiro(Base):
    """Problema ou aviso gravado antes de mostrar o roteiro.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a proposta apaga
    o aviso. `id_chamada` é opcional: apagar a chamada esvazia a coluna.
    `id_parada` é opcional: apagar a parada apaga o aviso. A combinação
    com o status da proposta fica na aplicação.
    """

    __tablename__ = "avisos_roteiro"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="avisos_roteiro_pkey"),
        ForeignKeyConstraint(
            ["id_proposta"],
            ["propostas.id"],
            name="avisos_roteiro_id_proposta_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_chamada"],
            ["chamadas_ia.id"],
            name="avisos_roteiro_id_chamada_fkey",
            onupdate="NO ACTION",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["id_parada"],
            ["paradas.id"],
            name="avisos_roteiro_id_parada_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "conferencia IN ("
            "'formato', 'coerencia_com_o_pedido', 'lugar', 'horario', 'trajeto')",
            name="avisos_conferencia",
        ),
        CheckConstraint(
            "decisao IN ('nao_mostrar', 'mostrar_com_aviso')",
            name="avisos_decisao",
        ),
        Index("indice_avisos_da_proposta", text("id_proposta")),
        Index("indice_avisos_da_chamada", text("id_chamada")),
        Index("indice_avisos_da_parada", text("id_parada")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_proposta: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    id_chamada: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    id_parada: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    conferencia: Mapped[str] = mapped_column(Text, nullable=False)
    decisao: Mapped[str] = mapped_column(Text, nullable=False)
    problema: Mapped[str] = mapped_column(Text, nullable=False)
    mensagem: Mapped[str] = mapped_column(Text, nullable=False)
    data_criacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    proposta: Mapped["Proposta"] = relationship(back_populates="avisos")
    chamada: Mapped["ChamadaIA | None"] = relationship(back_populates="avisos")
    parada: Mapped["Parada | None"] = relationship(back_populates="avisos")
