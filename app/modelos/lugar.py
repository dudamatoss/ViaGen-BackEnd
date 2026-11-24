"""Mapeamento da tabela `lugares`. Não cria a tabela."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.persistencia import Base


class Lugar(Base):
    """Lugar reconhecido pelo Google e gravado em `lugares`.

    `id` nasce com `gen_random_uuid()` no banco. `id_google` é único.
    Várias viagens, destinos e paradas podem apontar para o mesmo lugar.
    Apagar o lugar é `RESTRICT`: o banco recusa enquanto alguma dessas
    linhas o referencia. O ORM não apaga esses filhos.
    """

    __tablename__ = "lugares"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="lugares_pkey"),
        UniqueConstraint("id_google", name="indice_unico_id_google"),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="lugares_latitude",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="lugares_longitude",
        ),
        CheckConstraint(
            "tipo_busca IN ('busca_de_texto_no_google', 'geocodificacao')",
            name="lugares_tipo_busca",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    id_google: Mapped[str] = mapped_column(Text, nullable=False)
    nome_do_lugar: Mapped[str] = mapped_column(Text, nullable=False)
    endereco_completo: Mapped[str | None] = mapped_column(Text)
    cidade: Mapped[str | None] = mapped_column(Text)
    pais: Mapped[str | None] = mapped_column(Text)
    sigla_do_pais: Mapped[str | None] = mapped_column(CHAR(2))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    tipo_busca: Mapped[str] = mapped_column(Text, nullable=False)
    data_consulta: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    viagens: Mapped[list["Viagem"]] = relationship(
        "Viagem",
        foreign_keys="Viagem.id_lugar_partida",
        back_populates="lugar_partida",
        passive_deletes="all",
    )
    destinos: Mapped[list["Destino"]] = relationship(
        "Destino",
        back_populates="lugar",
        passive_deletes="all",
    )
    paradas: Mapped[list["Parada"]] = relationship(
        "Parada",
        back_populates="lugar",
        passive_deletes="all",
    )
