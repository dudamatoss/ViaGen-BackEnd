"""Aplicação FastAPI. A conexão com o banco continua em app.banco e app.persistencia."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.configuracao import Configuracao, carregar_configuracao
from app.erros import registrar_tratadores
from app.limitador import Limitador
from app.limite_de_corpo import LimiteDeCorpoMiddleware
from app.mapas.cliente import encerrar_cliente
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.registro import configurar_registro
from app.rotas import incluir_rotas
from app.senhas import encerrar_executor_de_senhas

_METODOS_PUBLICADOS = ["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"]
_CABECALHOS_ACEITOS = ["Authorization", "Content-Type", "Accept"]
_DESCRICAO = (
    "Planejamento de viagens da conta autenticada. "
    "O acesso usa JWT Bearer e o token não é renovado. "
    "A geração de rascunho consulta o Google Places para identificar os lugares das paradas, dentro de um teto de tempo. "
    "O assistente propõe alterações que só são gravadas depois da confirmação da pessoa, e as leituras que ele pede "
    "(pesquisa de lugares, deslocamento) não gravam a sugestão. As chamadas ao Google e à OpenAI têm cota diária por conta."
)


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
        encerrar_executor_de_senhas()


def criar_aplicacao(configuracao: Configuracao | None = None) -> FastAPI:
    if configuracao is None:
        configuracao = carregar_configuracao()
    documentacao_ligada = configuracao.viagen_ambiente == "local"
    aplicacao = FastAPI(
        title="ViaGen",
        description=_DESCRICAO,
        lifespan=ciclo_de_vida,
        docs_url="/docs" if documentacao_ligada else None,
        redoc_url="/redoc" if documentacao_ligada else None,
        openapi_url="/openapi.json" if documentacao_ligada else None,
    )
    aplicacao.state.configuracao = configuracao
    aplicacao.state.limitador = Limitador(configuracao)
    aplicacao.add_middleware(
        LimiteDeCorpoMiddleware,
        limite_em_bytes=configuracao.viagen_limite_corpo_bytes,
    )
    if configuracao.viagen_cors_origens:
        aplicacao.add_middleware(
            CORSMiddleware,
            allow_origins=configuracao.viagen_cors_origens,
            allow_credentials=False,
            allow_methods=_METODOS_PUBLICADOS,
            allow_headers=_CABECALHOS_ACEITOS,
        )
    incluir_rotas(aplicacao)
    registrar_tratadores(aplicacao)
    return aplicacao
