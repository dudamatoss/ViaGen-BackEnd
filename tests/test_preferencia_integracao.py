"""Compara o modelo Preferencia com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.preferencia import Preferencia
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
      AND c.relname = 'preferencias'
      AND a.attnum > 0
      AND NOT a.attisdropped
    ORDER BY a.attnum
    """
)

CONSULTA_RESTRICOES = text(
    """
    SELECT con.conname, contype, pg_get_constraintdef(con.oid) AS definicao
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname = 'preferencias'
      AND contype IN ('p', 'f', 'c')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'preferencias'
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
      AND c.relname = 'preferencias'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id_do_usuario": "uuid",
    "estilo_de_viagem": "text",
    "tipo_de_acomodacao": "text",
    "interesses": "text",
    "destinos_que_quer_evitar": "text",
    "data_atualizacao": "timestamp with time zone",
}

ESTILOS = (
    "relaxante",
    "equilibrado",
    "aventureiro",
    "cultural",
    "luxo",
    "economico",
)
ACOMODACOES = ("hotel", "hostel", "apartamento", "pousada", "resort")


def test_mapeamento_confere_com_a_tabela_preferencias():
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

        assert [linha["coluna"] for linha in colunas] == list(Preferencia.__table__.c.keys())
        for linha in colunas:
            coluna = Preferencia.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            padrao_do_modelo = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert linha["padrao"] == padrao_do_modelo

        por_nome = {linha["conname"]: linha for linha in restricoes}
        assert set(por_nome) == {
            "preferencias_pkey",
            "preferencias_id_do_usuario_fkey",
            "preferencias_estilo",
            "preferencias_acomodacao",
        }
        assert por_nome["preferencias_pkey"]["definicao"] == "PRIMARY KEY (id_do_usuario)"
        chave = por_nome["preferencias_id_do_usuario_fkey"]["definicao"]
        assert chave == "FOREIGN KEY (id_do_usuario) REFERENCES usuarios(id) ON DELETE CASCADE"
        for codigo in ESTILOS:
            assert f"'{codigo}'" in por_nome["preferencias_estilo"]["definicao"]
        for codigo in ACOMODACOES:
            assert f"'{codigo}'" in por_nome["preferencias_acomodacao"]["definicao"]

        assert [linha["indexname"] for linha in indices] == ["preferencias_pkey"]
        assert "id_do_usuario" in indices[0]["indexdef"]
        assert gatilhos == []

    asyncio.run(comparar())
