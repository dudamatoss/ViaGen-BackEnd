"""Compara o conjunto dos modelos com o catálogo. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.persistencia import Base, criar_fabrica_de_sessoes, criar_motor, registrar_modelos

CONSULTA = text(
    """
    SELECT c.relname AS tabela, a.attname AS coluna
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relkind = 'r'
      AND a.attnum > 0
      AND NOT a.attisdropped
    ORDER BY c.relname, a.attnum
    """
)


def test_tabelas_e_colunas_conferem_com_o_catalogo():
    registrar_modelos()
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

    async def comparar() -> None:
        motor = criar_motor(configuracao)
        fabrica = criar_fabrica_de_sessoes(motor)
        try:
            async with fabrica() as sessao:
                linhas = (await sessao.execute(CONSULTA)).all()
        finally:
            await motor.dispose()

        banco: dict[str, list[str]] = {}
        for tabela, coluna in linhas:
            banco.setdefault(tabela, []).append(coluna)

        assert set(banco) == set(Base.metadata.tables)
        for nome, colunas in banco.items():
            assert colunas == list(Base.metadata.tables[nome].c.keys())

    asyncio.run(comparar())
