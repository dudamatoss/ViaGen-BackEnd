"""Verificação da aplicação. Não abre sessão e não consulta o banco."""

from fastapi import APIRouter

roteador = APIRouter()


@roteador.get("/health")
async def saude() -> dict[str, str]:
    return {"status": "ok"}
