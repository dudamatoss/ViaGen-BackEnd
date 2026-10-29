"""Mapeamento da tabela `chamadas_ia`. Não cria a tabela."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class ChamadaIA(Base):
    """Chamada a um modelo durante uma geração, gravada em `chamadas_ia`.

    `id` nasce com `gen_random_uuid()` no banco. Excluir a geração apaga
    as chamadas. As contagens e o custo são números, não o texto enviado
    nem a resposta. `id_chamada` em `avisos_roteiro` aponta para esta
    tabela. Apagar a chamada esvazia essa coluna, sem apagar o aviso.
    """

    __tablename__ = "chamadas_ia"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="chamadas_ia_pkey"),
        ForeignKeyConstraint(
            ["id_geracao"],
            ["geracoes.id"],
            name="chamadas_ia_id_geracao_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        CheckConstraint("ordem_da_chamada > 0", name="chamadas_ordem"),
        CheckConstraint(
            "motivo IN ('extrair_dados', 'gerar_roteiro', 'corrigir_roteiro')",
            name="chamadas_motivo",
        ),
        CheckConstraint(
            "resultado IN ('concluida', 'falhou', 'recusada')",
            name="chamadas_resultado",
        ),
        CheckConstraint(
            "texto_enviado_para_ia IS NULL OR texto_enviado_para_ia >= 0",
            name="chamadas_texto_enviado_para_ia",
        ),
        CheckConstraint(
            "texto_reusado IS NULL OR texto_reusado >= 0",
            name="chamadas_texto_reusado",
        ),
        CheckConstraint(
            "texto_resposta IS NULL OR texto_resposta >= 0",
            name="chamadas_texto_resposta",
        ),
        CheckConstraint(
            "custo_dolar IS NULL OR custo_dolar >= 0",
            name="chamadas_custo",
        ),
        UniqueConstraint(
            "id_geracao",
            "ordem_da_chamada",
            name="indice_unico_ordem_da_chamada",
        ),
        Index("indice_chamadas_por_data_inicio", text("data_inicio")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_geracao: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordem_da_chamada: Mapped[int] = mapped_column(Integer, nullable=False)
    fornecedor: Mapped[str] = mapped_column(Text, nullable=False)
    modelo: Mapped[str] = mapped_column(Text, nullable=False)
    esforco: Mapped[str | None] = mapped_column(Text)
    modo_de_raciocinio: Mapped[str | None] = mapped_column(Text)
    motivo: Mapped[str] = mapped_column(Text, nullable=False)
    resultado: Mapped[str] = mapped_column(Text, nullable=False)
    texto_enviado_para_ia: Mapped[int | None] = mapped_column(Integer)
    texto_reusado: Mapped[int | None] = mapped_column(Integer)
    texto_resposta: Mapped[int | None] = mapped_column(Integer)
    custo_dolar: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    codigo_erro: Mapped[str | None] = mapped_column(Text)
    data_inicio: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    data_fim: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    geracao: Mapped["Geracao"] = relationship(back_populates="chamadas")
    avisos: Mapped[list["AvisoRoteiro"]] = relationship(
        "AvisoRoteiro",
        back_populates="chamada",
        passive_deletes=True,
    )


from app.modelos import aviso_roteiro as _aviso_roteiro

assert _aviso_roteiro.AvisoRoteiro.__tablename__ == "avisos_roteiro"
