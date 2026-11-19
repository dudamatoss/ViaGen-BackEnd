"""Mapeamento da tabela `configuracoes`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Configuracao(Base):
    """Idioma e aparência da conta, gravados em `configuracoes`.

    A linha é opcional: zero ou uma por usuário. `id_do_usuario` é a chave
    primária e a chave estrangeira, o mesmo UUID de `usuarios.id`. O banco
    não gera outro UUID aqui. Excluir a conta apaga esta linha. `idioma`
    só aceita `pt-BR`. `aparencia_da_tela` só aceita `claro`, `escuro` e
    `sistema`. `tamanho_da_fonte` só aceita `pequeno`, `padrao`, `grande` e
    `muito_grande` (Tarefa 10). Estes são os códigos do banco, não os rótulos da tela.
    """

    __tablename__ = "configuracoes"
    __table_args__ = (
        PrimaryKeyConstraint("id_do_usuario", name="configuracoes_pkey"),
        ForeignKeyConstraint(
            ["id_do_usuario"],
            ["usuarios.id"],
            name="configuracoes_id_do_usuario_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("idioma = 'pt-BR'", name="configuracoes_idioma"),
        CheckConstraint(
            "aparencia_da_tela IN ('claro', 'escuro', 'sistema')",
            name="configuracoes_aparencia",
        ),
        CheckConstraint(
            "tamanho_da_fonte IN ('pequeno', 'padrao', 'grande', 'muito_grande')",
            name="configuracoes_tamanho_da_fonte",
        ),
    )

    id_do_usuario: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    idioma: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pt-BR'"),
    )
    aparencia_da_tela: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'sistema'"),
    )
    data_atualizacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    # Última coluna: a migration só acrescenta no fim da tabela, e o esquema.sql segue a mesma ordem.
    tamanho_da_fonte: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'padrao'"),
    )
    usuario: Mapped["Usuario"] = relationship(back_populates="configuracao")
