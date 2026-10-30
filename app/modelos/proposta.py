"""Mapeamento da tabela `propostas`. Não cria a tabela."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Proposta(Base):
    """Versão de roteiro gravada em `propostas`.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a viagem apaga
    as propostas. `atual` marca a proposta que aparece na lista. O índice
    parcial `indice_uma_proposta_atual_por_viagem` permite no máximo uma
    linha com `atual` verdadeiro por viagem. Uma proposta aparece em no
    máximo uma geração. Apagar a proposta esvazia essa ligação.
    """

    __tablename__ = "propostas"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="propostas_pkey"),
        ForeignKeyConstraint(
            ["id_da_viagem"],
            ["viagens.id"],
            name="propostas_id_da_viagem_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("numero_da_proposta > 0", name="propostas_numero"),
        CheckConstraint(
            "status_exibicao IN ("
            "'rascunho', 'aprovado', 'aprovado_com_ressalvas', 'bloqueado')",
            name="propostas_status",
        ),
        CheckConstraint("quantidade_de_dias > 0", name="propostas_dias"),
        CheckConstraint(
            "atual = false OR status_exibicao IN ('aprovado', 'aprovado_com_ressalvas')",
            name="propostas_atual_so_se_aprovada",
        ),
        UniqueConstraint(
            "id_da_viagem",
            "numero_da_proposta",
            name="indice_unico_numero_da_proposta",
        ),
        Index(
            "indice_uma_proposta_atual_por_viagem",
            text("id_da_viagem"),
            unique=True,
            postgresql_where=text("atual"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_da_viagem: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    numero_da_proposta: Mapped[int] = mapped_column(Integer, nullable=False)
    status_exibicao: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'rascunho'"),
    )
    atual: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    data_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    quantidade_de_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    data_criacao: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    viagem: Mapped["Viagem"] = relationship(back_populates="propostas")
    dias: Mapped[list["DiaRoteiro"]] = relationship(
        "DiaRoteiro",
        back_populates="proposta",
        passive_deletes="all",
    )
    geracao: Mapped["Geracao | None"] = relationship(
        "Geracao",
        back_populates="proposta_gerada",
        uselist=False,
        passive_deletes=True,
    )
    avisos: Mapped[list["AvisoRoteiro"]] = relationship(
        "AvisoRoteiro",
        back_populates="proposta",
        passive_deletes="all",
    )


from app.modelos import aviso_roteiro as _aviso_roteiro
from app.modelos import dia_roteiro as _dia_roteiro
from app.modelos import geracao as _geracao

assert _aviso_roteiro.AvisoRoteiro.__tablename__ == "avisos_roteiro"
assert _dia_roteiro.DiaRoteiro.__tablename__ == "dias_roteiro"
assert _geracao.Geracao.__tablename__ == "geracoes"
