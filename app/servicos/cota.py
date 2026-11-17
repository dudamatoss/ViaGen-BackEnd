"""Contagem durável de turnos e gerações de IA do usuário nas últimas 24 horas (AUD-02).

Usa as tabelas `geracoes` e `viagens`, sem tabela nova. Só o servidor grava em
`geracoes` (não há rota pública de escrita, AUD-16), então a contagem não é
forjável. Apagar a viagem apaga as gerações dela; por isso o `Limitador`
também conta em memória e vale o maior dos dois (ver `app/limitador.py`).
"""

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modelos.geracao import Geracao
from app.modelos.viagem import Viagem

ORIGEM_DO_ASSISTENTE = "ajuste_do_assistente"
ORIGEM_DO_ROTEIRO = "planejamento_inicial"


@dataclass(frozen=True)
class UsoRecente:
    """Gerações na janela e quantos segundos faltam para a mais antiga sair dela."""

    total: int
    espera: int | None


async def contar_geracoes_recentes(
    fabrica: async_sessionmaker[AsyncSession],
    id_do_usuario: uuid.UUID,
    origem: str,
    *,
    horas: int = 24,
) -> UsoRecente:
    agora = datetime.now(timezone.utc)
    desde = agora - timedelta(hours=horas)
    consulta = (
        select(func.count(Geracao.id), func.min(Geracao.data_pedido))
        .join(Viagem, Viagem.id == Geracao.id_da_viagem)
        .where(
            Viagem.id_do_usuario == id_do_usuario,
            Geracao.origem == origem,
            Geracao.data_pedido >= desde,
        )
    )
    async with fabrica() as sessao:
        total, mais_antiga = (await sessao.execute(consulta)).one()
    if not total or mais_antiga is None:
        return UsoRecente(int(total or 0), None)
    espera = math.ceil((mais_antiga + timedelta(hours=horas) - agora).total_seconds())
    return UsoRecente(int(total), max(1, espera))
