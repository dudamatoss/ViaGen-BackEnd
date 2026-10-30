"""Mapeamento da tabela `notificacoes`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKeyConstraint, PrimaryKeyConstraint, text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Notificacao(Base):
    """Avisos que a pessoa quer receber, gravados em `notificacoes`.

    A linha é opcional: zero ou uma por usuário. `id_do_usuario` é a chave
    primária e a chave estrangeira, o mesmo UUID de `usuarios.id`. O banco
    não gera outro UUID aqui. Excluir a conta apaga esta linha. O cadastro
    que cria a linha fica na aplicação.
    """

    __tablename__ = "notificacoes"
    __table_args__ = (
        PrimaryKeyConstraint("id_do_usuario", name="notificacoes_pkey"),
        ForeignKeyConstraint(
            ["id_do_usuario"],
            ["usuarios.id"],
            name="notificacoes_id_do_usuario_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
    )

    id_do_usuario: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    avisa_roteiro: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    avisa_viagem: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    avisa_novidades: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    data_atualizacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    usuario: Mapped["Usuario"] = relationship(back_populates="notificacao")
