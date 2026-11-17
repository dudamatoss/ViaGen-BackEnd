"""Teste de integração. Precisa do PostgreSQL local e não grava registros."""

import asyncio
import os

from app.banco import verificar_conexao
from app.configuracao import Configuracao


def test_select_1_no_banco_viagen():
    usuario = os.environ.get("USER", "")
    configuracao = Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario=usuario,
        viagen_banco_senha="",
    )

    asyncio.run(verificar_conexao(configuracao))
