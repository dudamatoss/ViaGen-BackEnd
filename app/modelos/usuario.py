"""Mapeamento da tabela `usuarios`. Não cria a tabela e não grava senha em claro."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Integer, PrimaryKeyConstraint, Text, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Usuario(Base):
    """Conta da tabela `usuarios`.

    `senha_protegida` é o hash. A unicidade do e-mail é o índice
    `indice_unico_email_do_usuario` sobre `lower(email)`, no PostgreSQL.
    """

    __tablename__ = "usuarios"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="usuarios_pkey"),
        Index("indice_unico_email_do_usuario", text("lower(email)"), unique=True),
        CheckConstraint("versao_do_token >= 0", name="usuarios_versao_do_token"),
        CheckConstraint(
            "versao_dos_termos ~ '^[0-9A-Za-z._-]{1,40}$'",
            name="usuarios_versao_dos_termos",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    nome_completo: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    telefone: Mapped[str | None] = mapped_column(Text)
    pais_onde_mora: Mapped[str | None] = mapped_column(Text)
    caminho_da_foto: Mapped[str | None] = mapped_column(Text)
    senha_protegida: Mapped[str] = mapped_column(Text, nullable=False)
    data_aceite_termos: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
    )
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
    versao_do_token: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    versao_dos_termos: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'legado'::text"),
    )
    preferencia: Mapped["Preferencia | None"] = relationship(
        "Preferencia",
        back_populates="usuario",
        uselist=False,
        passive_deletes="all",
    )
    viagens: Mapped[list["Viagem"]] = relationship(
        "Viagem",
        back_populates="usuario",
        passive_deletes="all",
    )
    notificacao: Mapped["Notificacao | None"] = relationship(
        "Notificacao",
        back_populates="usuario",
        uselist=False,
        passive_deletes="all",
    )
    configuracao: Mapped["Configuracao | None"] = relationship(
        "Configuracao",
        back_populates="usuario",
        uselist=False,
        passive_deletes="all",
    )


from app.modelos import configuracao as _configuracao
from app.modelos import notificacao as _notificacao
from app.modelos import preferencia as _preferencia
from app.modelos import viagem as _viagem

assert _configuracao.Configuracao.__tablename__ == "configuracoes"
assert _notificacao.Notificacao.__tablename__ == "notificacoes"
assert _preferencia.Preferencia.__tablename__ == "preferencias"
assert _viagem.Viagem.__tablename__ == "viagens"
