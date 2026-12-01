"""Mapeamento da tabela `mensagens`. Não cria a tabela."""

import uuid
from datetime import date, datetime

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
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Mensagem(Base):
    """Fala gravada no chat, em `mensagens`.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a conversa apaga
    as falas. `quem_escreveu` é `usuario` ou `assistente`. A ordem é única
    dentro da conversa e começa em 1. O incremento fica na aplicação.
    `id_mensagem` em `geracoes` aponta para esta tabela. Apagar a mensagem
    esvazia essa coluna, sem apagar a tentativa.
    """

    __tablename__ = "mensagens"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="mensagens_pkey"),
        ForeignKeyConstraint(
            ["id_da_conversa"],
            ["conversas.id"],
            name="mensagens_id_da_conversa_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("ordem_da_mensagem > 0", name="mensagens_ordem"),
        CheckConstraint(
            "quem_escreveu IN ('usuario', 'assistente')",
            name="mensagens_quem",
        ),
        CheckConstraint(
            "(fontes IS NULL AND fontes_consultadas_em IS NULL) OR (fontes IS NOT NULL AND jsonb_typeof(fontes) = 'array' "
            "AND jsonb_array_length(fontes) BETWEEN 1 AND 3 AND quem_escreveu = 'assistente')",
            name="mensagens_fontes",
        ),
        UniqueConstraint(
            "id_da_conversa",
            "ordem_da_mensagem",
            name="indice_unico_ordem_da_mensagem",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_da_conversa: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordem_da_mensagem: Mapped[int] = mapped_column(Integer, nullable=False)
    quem_escreveu: Mapped[str] = mapped_column(Text, nullable=False)
    texto_da_mensagem: Mapped[str] = mapped_column(Text, nullable=False)
    data_envio: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    # T17: links que acompanham a fala do assistente ([{titulo, url, origem}], 1 a 3) e a data da consulta (do servidor).
    # none_as_null: sem fonte grava SQL NULL (e não o JSON `null`, que violaria o CHECK mensagens_fontes), como `paradas.destaques`.
    fontes: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True))
    fontes_consultadas_em: Mapped[date | None] = mapped_column(Date)
    conversa: Mapped["Conversa"] = relationship(back_populates="mensagens")
    geracoes: Mapped[list["Geracao"]] = relationship(
        "Geracao",
        back_populates="mensagem",
        passive_deletes=True,
    )


from app.modelos import geracao as _geracao

assert _geracao.Geracao.__tablename__ == "geracoes"
