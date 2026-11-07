"""Aplicação FastAPI. A conexão com o banco continua em app.banco e app.persistencia."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.configuracao import Configuracao, carregar_configuracao
from app.erros import registrar_tratadores
from app.mapas.cliente import encerrar_cliente
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.registro import configurar_registro
from app.rotas import incluir_rotas


@asynccontextmanager
async def ciclo_de_vida(aplicacao: FastAPI) -> AsyncIterator[None]:
    """Prepara o log e o motor do ORM. A criação do motor não abre conexão."""

    configurar_registro()
    registrar_modelos()
    motor = criar_motor(aplicacao.state.configuracao)
    aplicacao.state.motor = motor
    aplicacao.state.fabrica_de_sessoes = criar_fabrica_de_sessoes(motor)
    try:
        yield
    finally:
        await motor.dispose()
        await encerrar_cliente()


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
    aplicacao.state.configuracao = configuracao
    incluir_rotas(aplicacao)
    registrar_tratadores(aplicacao)
    return aplicacao
