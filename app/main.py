"""Aplicação FastAPI. A conexão com o banco continua em app.banco."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.configuracao import Configuracao, carregar_configuracao
from app.erros import registrar_tratadores
from app.registro import configurar_registro
from app.rotas import roteador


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
    registrar_tratadores(aplicacao)
    return aplicacao
