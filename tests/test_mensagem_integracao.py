"""Compara o modelo Mensagem com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.mensagem import Mensagem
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
      AND c.relname = 'mensagens'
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
      AND c.relname = 'mensagens'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'mensagens'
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
      AND c.relname = 'mensagens'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_da_conversa": "uuid",
    "ordem_da_mensagem": "integer",
    "quem_escreveu": "text",
    "texto_da_mensagem": "text",
    "data_envio": "timestamp with time zone",
    "fontes": "jsonb",
    "fontes_consultadas_em": "date",
}


def test_mapeamento_confere_com_a_tabela_mensagens():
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

        assert [linha["coluna"] for linha in colunas] == list(Mensagem.__table__.c.keys())
        for linha in colunas:
            coluna = Mensagem.__table__.c[linha["coluna"]]
            padrao = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == padrao

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "mensagens_pkey",
            "mensagens_id_da_conversa_fkey",
            "mensagens_ordem",
            "mensagens_quem",
            "mensagens_fontes",  # Tarefa 17
            "indice_unico_ordem_da_mensagem",
        }
        assert por_nome["mensagens_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["mensagens_id_da_conversa_fkey"]
            == "FOREIGN KEY (id_da_conversa) REFERENCES conversas(id) ON DELETE CASCADE"
        )
        assert "ordem_da_mensagem > 0" in por_nome["mensagens_ordem"]
        assert "usuario" in por_nome["mensagens_quem"]
        assert "assistente" in por_nome["mensagens_quem"]
        assert "jsonb_array_length(fontes) >= 1" in por_nome["mensagens_fontes"] and "jsonb_array_length(fontes) <= 3" in por_nome["mensagens_fontes"]
        assert "quem_escreveu = 'assistente'" in por_nome["mensagens_fontes"] and "fontes_consultadas_em IS NULL" in por_nome["mensagens_fontes"]
        assert por_nome["indice_unico_ordem_da_mensagem"] == (
            "UNIQUE (id_da_conversa, ordem_da_mensagem)"
        )

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "mensagens_pkey",
            "indice_unico_ordem_da_mensagem",
        }
        assert gatilhos == []

    asyncio.run(comparar())
