"""Composição das rotas. Nesta etapa só existe a verificação da aplicação."""

from fastapi import APIRouter

roteador = APIRouter()


@roteador.get("/health")
async def saude() -> dict[str, str]:
    return {"status": "ok"}
