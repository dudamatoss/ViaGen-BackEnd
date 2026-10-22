"""Aplicação FastAPI. A conexão com o banco continua em app.banco."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.configuracao import Configuracao, carregar_configuracao
from app.registro import configurar_registro
from app.rotas import roteador

MENSAGEM_ERRO_INTERNO = "Erro interno."


@asynccontextmanager
async def ciclo_de_vida(_aplicacao: FastAPI) -> AsyncIterator[None]:
    """Prepara o log e encerra o ciclo. Não abre conexão aqui: cada uso abre a sua."""

    configurar_registro()
    yield


def criar_aplicacao(configuracao: Configuracao | None = None) -> FastAPI:
    if configuracao is None:
        configuracao = carregar_configuracao()
    documentacao_ligada = configuracao.viagen_ambiente == "local"
    aplicacao = FastAPI(
        title="ViaGen",
        lifespan=ciclo_de_vida,
        docs_url="/docs" if documentacao_ligada else None,
        redoc_url="/redoc" if documentacao_ligada else None,
        openapi_url="/openapi.json" if documentacao_ligada else None,
    )
    aplicacao.include_router(roteador)

    @aplicacao.exception_handler(Exception)
    async def erro_interno(_pedido: Request, _erro: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": MENSAGEM_ERRO_INTERNO})

    return aplicacao
