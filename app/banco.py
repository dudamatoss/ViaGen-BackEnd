"""Conexão assíncrona com o PostgreSQL, uma por uso, pelo psycopg 3."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg

from app.configuracao import Configuracao, carregar_configuracao

TEMPO_LIMITE_SEGUNDOS = 5
CONSULTA_DE_VERIFICACAO = "SELECT 1"


class ConexaoIndisponivel(Exception):
    """O banco não aceitou a conexão. A mensagem não leva senha nem usuário."""

    def __init__(self, nome_do_banco: str) -> None:
        super().__init__(
            f"Não foi possível conectar ao banco {nome_do_banco}. "
            "Confira se o PostgreSQL está no ar e se as variáveis VIAGEN_BANCO_* estão corretas."
        )


class VerificacaoInesperada(Exception):
    """A consulta de leitura não devolveu o valor esperado."""


def _parametros(configuracao: Configuracao) -> dict[str, object]:
    parametros: dict[str, object] = {
        "host": configuracao.viagen_banco_host,
        "port": configuracao.viagen_banco_porta,
        "dbname": configuracao.viagen_banco_nome,
        "user": configuracao.viagen_banco_usuario,
        "connect_timeout": TEMPO_LIMITE_SEGUNDOS,
    }
    if configuracao.viagen_banco_senha:
        parametros["password"] = configuracao.viagen_banco_senha
    return parametros


@asynccontextmanager
async def abrir_conexao(configuracao: Configuracao) -> AsyncIterator[psycopg.AsyncConnection]:
    """Abre uma conexão e a fecha ao sair do bloco, mesmo quando a consulta falha."""

    try:
        conexao = await psycopg.AsyncConnection.connect(**_parametros(configuracao))
    except psycopg.Error:
        raise ConexaoIndisponivel(configuracao.viagen_banco_nome) from None
    try:
        yield conexao
    finally:
        await conexao.close()


async def usar_conexao() -> AsyncIterator[psycopg.AsyncConnection]:
    """Dependência futura do FastAPI. Cada uso abre e fecha a própria conexão."""

    async with abrir_conexao(carregar_configuracao()) as conexao:
        yield conexao


async def verificar_conexao(configuracao: Configuracao) -> None:
    """Executa `SELECT 1` e confirma o resultado. Não grava nada."""

    async with abrir_conexao(configuracao) as conexao:
        async with conexao.cursor() as cursor:
            await cursor.execute(CONSULTA_DE_VERIFICACAO)
            linha = await cursor.fetchone()
    if linha is None or linha[0] != 1:
        raise VerificacaoInesperada("A consulta de verificação não retornou 1.")
