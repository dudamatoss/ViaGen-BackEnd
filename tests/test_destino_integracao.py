"""Compara o modelo Destino com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.destino import Destino
from app.persistencia import criar_fabrica_de_sessoes, criar_motor

CONSULTA_COLUNAS = text(
    """
    SELECT
        a.attname AS coluna,
        pg_catalog.format_type(a.atttypid, a.atttypmod) AS tipo,
        a.attnotnull AS obrigatorio,
        pg_get_expr(d.adbin, d.adrelid) AS padrao
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE n.nspname = 'public'
      AND c.relname = 'destinos'
      AND a.attnum > 0
      AND NOT a.attisdropped
    ORDER BY a.attnum
    """
)

CONSULTA_RESTRICOES = text(
    """
    SELECT con.conname, pg_get_constraintdef(con.oid) AS definicao
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'destinos'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'destinos'
    ORDER BY indexname
    """
)

CONSULTA_GATILHOS = text(
    """
    SELECT t.tgname
    FROM pg_trigger t
    JOIN pg_class c ON c.oid = t.tgrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'destinos'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_da_viagem": "uuid",
    "ordem_do_destino": "integer",
    "nome_destino": "text",
    "id_lugar": "uuid",
    "pais": "text",
    "sigla_do_pais": "character(2)",
    "cidade": "text",
    "id_google_cidade": "text",
    "quantidade_de_dias": "integer",
}


def test_mapeamento_confere_com_a_tabela_destinos():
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
                colunas = (await sessao.execute(CONSULTA_COLUNAS)).mappings().all()
                restricoes = (await sessao.execute(CONSULTA_RESTRICOES)).mappings().all()
                indices = (await sessao.execute(CONSULTA_INDICES)).mappings().all()
                gatilhos = (await sessao.execute(CONSULTA_GATILHOS)).all()
        finally:
            await motor.dispose()

        assert [linha["coluna"] for linha in colunas] == list(Destino.__table__.c.keys())
        for linha in colunas:
            coluna = Destino.__table__.c[linha["coluna"]]
            padrao = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == padrao

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "destinos_pkey",
            "destinos_id_da_viagem_fkey",
            "destinos_id_lugar_fkey",
            "destinos_ordem",
            "destinos_sigla",
            "destinos_dias",
            "indice_unico_destino_na_viagem",
        }
        assert por_nome["destinos_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["destinos_id_da_viagem_fkey"]
            == "FOREIGN KEY (id_da_viagem) REFERENCES viagens(id) ON DELETE CASCADE"
        )
        assert (
            por_nome["destinos_id_lugar_fkey"]
            == "FOREIGN KEY (id_lugar) REFERENCES lugares(id) ON DELETE RESTRICT"
        )
        assert "ordem_do_destino > 0" in por_nome["destinos_ordem"]
        assert "sigla_do_pais IS NULL" in por_nome["destinos_sigla"]
        assert "quantidade_de_dias IS NULL" in por_nome["destinos_dias"]
        assert "quantidade_de_dias > 0" in por_nome["destinos_dias"]
        assert por_nome["indice_unico_destino_na_viagem"] == "UNIQUE (id_da_viagem, ordem_do_destino)"

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "destinos_pkey",
            "indice_unico_destino_na_viagem",
            "indice_lugar_do_destino",
        }
        assert "(id_da_viagem, ordem_do_destino)" in definicoes["indice_unico_destino_na_viagem"]
        assert "(id_lugar)" in definicoes["indice_lugar_do_destino"]
        assert gatilhos == []

    asyncio.run(comparar())
