"""Teste de integração do ORM. Precisa do PostgreSQL local e não grava registros."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.persistencia import criar_fabrica_de_sessoes, criar_motor


def test_select_1_pela_sessao_do_sqlalchemy():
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

    async def consultar() -> None:
        motor = criar_motor(configuracao)
        fabrica = criar_fabrica_de_sessoes(motor)
        try:
            async with fabrica() as sessao:
                resultado = await sessao.execute(text("SELECT 1"))
                assert resultado.scalar_one() == 1
        finally:
            await motor.dispose()

    asyncio.run(consultar())
