"""Mapeamento da tabela `mensagens`. Não cria a tabela."""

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
    conversa: Mapped["Conversa"] = relationship(back_populates="mensagens")
    geracoes: Mapped[list["Geracao"]] = relationship(
        "Geracao",
        back_populates="mensagem",
        passive_deletes=True,
    )


from app.modelos import geracao as _geracao

assert _geracao.Geracao.__tablename__ == "geracoes"
