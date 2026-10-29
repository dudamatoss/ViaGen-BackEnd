"""Mapeamento da tabela `preferencias`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, PrimaryKeyConstraint, Text, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Preferencia(Base):
    """Preferências de viagem de uma conta.

    A linha é opcional: zero ou uma por usuário. `id_do_usuario` é a chave
    primária e a chave estrangeira, o mesmo UUID de `usuarios.id`. O banco
    não gera outro UUID aqui. Excluir a conta apaga esta linha.

    `estilo_de_viagem` e `tipo_de_acomodacao` só aceitam os códigos do
    `CHECK`, em minúsculas e sem acento. Nulo é permitido. A tela usa
    outros rótulos; este modelo não os traduz.
    """

    __tablename__ = "preferencias"
    __table_args__ = (
        PrimaryKeyConstraint("id_do_usuario", name="preferencias_pkey"),
        ForeignKeyConstraint(
            ["id_do_usuario"],
            ["usuarios.id"],
            name="preferencias_id_do_usuario_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "estilo_de_viagem IS NULL OR estilo_de_viagem IN "
            "('relaxante', 'equilibrado', 'aventureiro', 'cultural', 'luxo', 'economico')",
            name="preferencias_estilo",
        ),
        CheckConstraint(
            "tipo_de_acomodacao IS NULL OR tipo_de_acomodacao IN "
            "('hotel', 'hostel', 'apartamento', 'pousada', 'resort')",
            name="preferencias_acomodacao",
        ),
    )

    id_do_usuario: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    estilo_de_viagem: Mapped[str | None] = mapped_column(Text)
    tipo_de_acomodacao: Mapped[str | None] = mapped_column(Text)
    interesses: Mapped[str | None] = mapped_column(Text)
    destinos_que_quer_evitar: Mapped[str | None] = mapped_column(Text)
    data_atualizacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    usuario: Mapped["Usuario"] = relationship(back_populates="preferencia")
