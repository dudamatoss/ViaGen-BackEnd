"""Mapeamento da tabela `viagens`. Não cria a tabela."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    Time,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Viagem(Base):
    """Pedido de planejamento gravado em `viagens`.

    `id` nasce com `gen_random_uuid()` no banco. `id_do_usuario` aponta
    para o dono; excluir a conta apaga a viagem. `id_lugar_partida` aponta
    para `lugares` e o banco impede apagar esse lugar enquanto a viagem
    o referencia.
    """

    __tablename__ = "viagens"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="viagens_pkey"),
        ForeignKeyConstraint(
            ["id_do_usuario"],
            ["usuarios.id"],
            name="viagens_id_do_usuario_fkey",
            onupdate="NO ACTION",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["id_lugar_partida"],
            ["lugares.id"],
            name="viagens_id_lugar_partida_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        CheckConstraint("quantidade_de_dias > 0", name="viagens_dias"),
        CheckConstraint("quantidade_de_viajantes > 0", name="viagens_viajantes"),
        CheckConstraint(
            "faixa_de_orcamento IN ("
            "'nao_definido', 'ate_3000', 'de_3000_a_5000', "
            "'de_5000_a_8000', 'de_8000_a_12000', 'acima_12000', "
            "'ate_1000', 'de_1000_a_2500', 'de_2500_a_5000', "
            "'de_5000_a_10000', 'acima_10000', 'personalizado')",
            name="viagens_faixa",
        ),
        CheckConstraint(
            "(faixa_de_orcamento = 'personalizado' "
            "AND orcamento_por_pessoa IS NOT NULL "
            "AND orcamento_por_pessoa > 0) "
            "OR (faixa_de_orcamento <> 'personalizado' "
            "AND orcamento_por_pessoa IS NULL)",
            name="viagens_orcamento",
        ),
        CheckConstraint(
            "meio_de_locomocao IS NULL OR meio_de_locomocao IN ("
            "'carro', 'a_pe', 'bicicleta', 'transporte_publico', "
            "'aplicativo_ou_taxi', 'moto', 'indeciso')",
            name="viagens_meio",
        ),
        Index(
            "indice_viagens_do_usuario_por_data",
            text("id_do_usuario"),
            text("data_criacao DESC"),
        ),
        Index("indice_lugar_de_partida", text("id_lugar_partida")),
        ForeignKeyConstraint(
            ["id_lugar_aeroporto_chegada"],
            ["lugares.id"],
            name="viagens_id_lugar_aeroporto_chegada_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["id_lugar_aeroporto_saida"],
            ["lugares.id"],
            name="viagens_id_lugar_aeroporto_saida_fkey",
            onupdate="NO ACTION",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "antecedencia_da_saida_em_minutos IS NULL OR "
            "(antecedencia_da_saida_em_minutos >= 0 AND antecedencia_da_saida_em_minutos <= 1440)",
            name="viagens_antecedencia_da_saida",
        ),
        Index("indice_aeroporto_de_chegada", text("id_lugar_aeroporto_chegada")),
        Index("indice_aeroporto_de_saida", text("id_lugar_aeroporto_saida")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_do_usuario: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    local_de_partida: Mapped[str] = mapped_column(Text, nullable=False)
    id_lugar_partida: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    quantidade_de_dias: Mapped[int] = mapped_column(Integer, nullable=False)
    quantidade_de_viajantes: Mapped[int] = mapped_column(Integer, nullable=False)
    data_de_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    faixa_de_orcamento: Mapped[str] = mapped_column(Text, nullable=False)
    moeda: Mapped[str] = mapped_column(CHAR(3), nullable=False, server_default=text("'BRL'"))
    atracoes: Mapped[str | None] = mapped_column(Text)
    observacoes: Mapped[str | None] = mapped_column(Text)
    link_da_imagem_de_capa: Mapped[str | None] = mapped_column(Text)
    resumo_do_roteiro: Mapped[str | None] = mapped_column(Text)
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
    orcamento_por_pessoa: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # Obsoletas desde a Tarefa 9: continuam no banco, sem uso. O deslocamento é sempre de carro.
    meio_de_locomocao: Mapped[str | None] = mapped_column(Text)
    evitar_pedagios: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
        default=False,
    )
    # Tarefa 12 (migration 2026-11-23). Nulos nas viagens anteriores. O aeroporto só entra por operação do
    # assistente; o banco não guarda data de voo (dia 1 = data_de_inicio, último dia = último dia do roteiro).
    id_lugar_aeroporto_chegada: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    hora_de_chegada: Mapped[time | None] = mapped_column(Time(timezone=False))
    id_lugar_aeroporto_saida: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    hora_de_saida: Mapped[time | None] = mapped_column(Time(timezone=False))
    antecedencia_da_saida_em_minutos: Mapped[int | None] = mapped_column(Integer)
    usuario: Mapped["Usuario"] = relationship(back_populates="viagens")
    lugar_partida: Mapped["Lugar | None"] = relationship(
        "Lugar",
        foreign_keys="Viagem.id_lugar_partida",
        back_populates="viagens",
    )
    destinos: Mapped[list["Destino"]] = relationship(
        "Destino",
        back_populates="viagem",
        passive_deletes="all",
    )
    propostas: Mapped[list["Proposta"]] = relationship(
        "Proposta",
        back_populates="viagem",
        passive_deletes="all",
    )
    conversa: Mapped["Conversa | None"] = relationship(
        "Conversa",
        back_populates="viagem",
        uselist=False,
        passive_deletes="all",
    )
    geracoes: Mapped[list["Geracao"]] = relationship(
        "Geracao",
        back_populates="viagem",
        passive_deletes="all",
    )


from app.modelos import conversa as _conversa
from app.modelos import destino as _destino
from app.modelos import geracao as _geracao
from app.modelos import lugar as _lugar
from app.modelos import proposta as _proposta

assert _conversa.Conversa.__tablename__ == "conversas"
assert _destino.Destino.__tablename__ == "destinos"
assert _geracao.Geracao.__tablename__ == "geracoes"
assert _lugar.Lugar.__tablename__ == "lugares"
assert _proposta.Proposta.__tablename__ == "propostas"
