"""Compara o modelo Lugar com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.lugar import Lugar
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
      AND c.relname = 'lugares'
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
      AND c.relname = 'lugares'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'lugares'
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
      AND c.relname = 'lugares'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_google": "text",
    "nome_do_lugar": "text",
    "endereco_completo": "text",
    "cidade": "text",
    "pais": "text",
    "sigla_do_pais": "character(2)",
    "latitude": "numeric(9,6)",
    "longitude": "numeric(9,6)",
    "tipo_busca": "text",
    "data_consulta": "timestamp with time zone",
}


def test_mapeamento_confere_com_a_tabela_lugares():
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

        assert [linha["coluna"] for linha in colunas] == list(Lugar.__table__.c.keys())
        for linha in colunas:
            coluna = Lugar.__table__.c[linha["coluna"]]
            padrao = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == padrao

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "lugares_pkey",
            "indice_unico_id_google",
            "lugares_latitude",
            "lugares_longitude",
            "lugares_tipo_busca",
        }
        assert por_nome["lugares_pkey"] == "PRIMARY KEY (id)"
        assert por_nome["indice_unico_id_google"] == "UNIQUE (id_google)"
        assert "-90" in por_nome["lugares_latitude"]
        assert "90" in por_nome["lugares_latitude"]
        assert "-180" in por_nome["lugares_longitude"]
        assert "180" in por_nome["lugares_longitude"]
        assert "busca_de_texto_no_google" in por_nome["lugares_tipo_busca"]
        assert "geocodificacao" in por_nome["lugares_tipo_busca"]

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {"lugares_pkey", "indice_unico_id_google"}
        assert "(id_google)" in definicoes["indice_unico_id_google"]
        assert gatilhos == []

    asyncio.run(comparar())
