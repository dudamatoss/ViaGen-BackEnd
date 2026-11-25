"""Mapeamento da tabela `paradas`. Não cria a tabela."""

import uuid
from datetime import time

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Parada(Base):
    """Atividade de um dia do roteiro.

    `id` nasce com `gen_random_uuid()` no banco. Excluir o dia apaga as
    paradas. `hora_de_inicio` e `hora_de_fim` são relógios sem fuso. O
    banco não compara um com o outro. `id_lugar` aponta para `lugares`
    e o banco impede apagar esse lugar enquanto a parada o referencia.
    Cada parada tem no máximo um trajeto de saída e um de chegada.
    """

    # Transitório (não é coluna, sem migration): nome do lugar no idioma local, sugerido pela IA junto com a parada.
    # Só vive entre a criação da parada e a identificação do lugar; ajuda a busca no Google (M2).
    nome_local = None
    # Transitório: resultado do Google já conhecido (lista de lugares reais da 2ª rodada), para ligar sem nova busca.
    resultado_candidato = None

    __tablename__ = "paradas"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="paradas_pkey"),
        ForeignKeyConstraint(
            ["id_do_dia"],
            ["dias_roteiro.id"],
            name="paradas_id_do_dia_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_lugar"],
            ["lugares.id"],
            name="paradas_id_lugar_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordem_no_dia > 0", name="paradas_ordem"),
        CheckConstraint(
            "horario_visita IN ("
            "'ainda_nao_verificado', 'horario_desconhecido', "
            "'dentro_do_horario', 'fora_do_horario')",
            name="paradas_horario",
        ),
        CheckConstraint(
            "tipo_da_parada IS NULL OR tipo_da_parada IN ("
            "'atracao', 'restaurante', 'hospedagem', 'deslocamento', 'chegada', 'livre')",
            name="paradas_tipo",
        ),
        CheckConstraint(
            "origem_da_hospedagem IS NULL OR origem_da_hospedagem IN ('sugerida', 'informada')",
            name="paradas_origem_da_hospedagem",
        ),
        CheckConstraint(
            "destaques IS NULL OR (jsonb_typeof(destaques) = 'array' "
            "AND jsonb_array_length(destaques) <= 8)",
            name="paradas_destaques",
        ),
        CheckConstraint(
            "dicas IS NULL OR (jsonb_typeof(dicas) = 'array' "
            "AND jsonb_array_length(dicas) <= 6)",
            name="paradas_dicas",
        ),
        UniqueConstraint("id_do_dia", "ordem_no_dia", name="indice_unico_ordem_no_dia"),
        Index("indice_lugar_da_parada", text("id_lugar")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_do_dia: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ordem_no_dia: Mapped[int] = mapped_column(Integer, nullable=False)
    id_lugar: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    nome_da_parada: Mapped[str] = mapped_column(Text, nullable=False)
    cidade: Mapped[str] = mapped_column(Text, nullable=False)
    pais: Mapped[str] = mapped_column(Text, nullable=False)
    hora_de_inicio: Mapped[time | None] = mapped_column(Time(timezone=False))
    hora_de_fim: Mapped[time | None] = mapped_column(Time(timezone=False))
    horario_visita: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'ainda_nao_verificado'"),
    )
    comentario: Mapped[str | None] = mapped_column(Text)
    # Tarefa 9 (migration 2026-11-18). Nulos nas paradas anteriores. Listas: atribuir a lista
    # inteira ao alterar, o ORM não acompanha mutação interna do JSON.
    tipo_da_parada: Mapped[str | None] = mapped_column(Text)
    atividade_principal: Mapped[str | None] = mapped_column(Text)
    descricao: Mapped[str | None] = mapped_column(Text)
    destaques: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    dicas: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True))
    # Tarefa 12 (migration 2026-11-23). Só em parada de hospedagem: 'sugerida' (ViaGen) ou 'informada' (a pessoa
    # pediu o hotel). Nulo = sugerida. O backend limpa o campo quando o tipo deixa de ser hospedagem.
    origem_da_hospedagem: Mapped[str | None] = mapped_column(Text)
    dia: Mapped["DiaRoteiro"] = relationship(back_populates="paradas")
    lugar: Mapped["Lugar | None"] = relationship(back_populates="paradas")
    trajeto_saida: Mapped["Trajeto | None"] = relationship(
        "Trajeto",
        foreign_keys="Trajeto.id_saida",
        back_populates="parada_saida",
        passive_deletes="all",
    )
    trajeto_chegada: Mapped["Trajeto | None"] = relationship(
        "Trajeto",
        foreign_keys="Trajeto.id_chegada",
        back_populates="parada_chegada",
        passive_deletes="all",
    )
    avisos: Mapped[list["AvisoRoteiro"]] = relationship(
        "AvisoRoteiro",
        back_populates="parada",
        passive_deletes="all",
    )


from app.modelos import aviso_roteiro as _aviso_roteiro
from app.modelos import lugar as _lugar
from app.modelos import trajeto as _trajeto

assert _aviso_roteiro.AvisoRoteiro.__tablename__ == "avisos_roteiro"
assert _lugar.Lugar.__tablename__ == "lugares"
assert _trajeto.Trajeto.__tablename__ == "trajetos"
