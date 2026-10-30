"""Mapeamento da tabela `geracoes`. Não cria a tabela."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Geracao(Base):
    """Tentativa de gerar ou ajustar um roteiro, gravada em `geracoes`.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a viagem apaga a
    tentativa. `id_mensagem` e `id_proposta_gerada` são opcionais: apagar
    a mensagem ou a proposta esvazia a coluna, sem apagar a tentativa.
    Cada proposta aparece em no máximo uma geração. Não guarda o texto
    enviado à IA. Excluir a tentativa apaga as chamadas.
    """

    __tablename__ = "geracoes"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="geracoes_pkey"),
        ForeignKeyConstraint(
            ["id_da_viagem"],
            ["viagens.id"],
            name="geracoes_id_da_viagem_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_mensagem"],
            ["mensagens.id"],
            name="geracoes_id_mensagem_fkey",
            onupdate="NO ACTION",
            ondelete="SET NULL",
        ),
        ForeignKeyConstraint(
            ["id_proposta_gerada"],
            ["propostas.id"],
            name="geracoes_id_proposta_gerada_fkey",
            onupdate="NO ACTION",
            ondelete="SET NULL",
        ),
        CheckConstraint(
            "origem IN ('planejamento_inicial', 'ajuste_do_assistente')",
            name="geracoes_origem",
        ),
        CheckConstraint(
            "status_geracao IN ("
            "'pendente', 'em_andamento', 'concluida', 'bloqueada', 'falhou')",
            name="geracoes_status",
        ),
        UniqueConstraint("id_proposta_gerada", name="indice_unica_proposta_gerada"),
        Index(
            "indice_geracoes_da_viagem_por_data",
            text("id_da_viagem"),
            text("data_pedido DESC"),
        ),
        Index(
            "indice_geracoes_em_aberto",
            text("status_geracao"),
            postgresql_where=text("status_geracao IN ('pendente', 'em_andamento')"),
        ),
        Index("indice_mensagem_da_geracao", text("id_mensagem")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_da_viagem: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    origem: Mapped[str] = mapped_column(Text, nullable=False)
    id_mensagem: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status_geracao: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pendente'"),
    )
    id_proposta_gerada: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    codigo_erro: Mapped[str | None] = mapped_column(Text)
    data_pedido: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    data_inicio: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    data_fim: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    viagem: Mapped["Viagem"] = relationship(back_populates="geracoes")
    mensagem: Mapped["Mensagem | None"] = relationship(back_populates="geracoes")
    proposta_gerada: Mapped["Proposta | None"] = relationship(back_populates="geracao")
    chamadas: Mapped[list["ChamadaIA"]] = relationship(
        "ChamadaIA",
        back_populates="geracao",
        passive_deletes="all",
    )


from app.modelos import chamada_ia as _chamada_ia

assert _chamada_ia.ChamadaIA.__tablename__ == "chamadas_ia"
