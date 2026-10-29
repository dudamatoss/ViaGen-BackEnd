"""Compara o modelo ChamadaIA com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.chamada_ia import ChamadaIA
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
      AND c.relname = 'chamadas_ia'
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
      AND c.relname = 'chamadas_ia'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'chamadas_ia'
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
      AND c.relname = 'chamadas_ia'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_geracao": "uuid",
    "ordem_da_chamada": "integer",
    "fornecedor": "text",
    "modelo": "text",
    "esforco": "text",
    "modo_de_raciocinio": "text",
    "motivo": "text",
    "resultado": "text",
    "texto_enviado_para_ia": "integer",
    "texto_reusado": "integer",
    "texto_resposta": "integer",
    "custo_dolar": "numeric(12,6)",
    "codigo_erro": "text",
    "data_inicio": "timestamp with time zone",
    "data_fim": "timestamp with time zone",
}


def test_mapeamento_confere_com_a_tabela_chamadas_ia():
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

        assert [linha["coluna"] for linha in colunas] == list(ChamadaIA.__table__.c.keys())
        for linha in colunas:
            coluna = ChamadaIA.__table__.c[linha["coluna"]]
            padrao = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == padrao

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "chamadas_ia_pkey",
            "chamadas_ia_id_geracao_fkey",
            "chamadas_ordem",
            "chamadas_motivo",
            "chamadas_resultado",
            "chamadas_texto_enviado_para_ia",
            "chamadas_texto_reusado",
            "chamadas_texto_resposta",
            "chamadas_custo",
            "indice_unico_ordem_da_chamada",
        }
        assert por_nome["chamadas_ia_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["chamadas_ia_id_geracao_fkey"]
            == "FOREIGN KEY (id_geracao) REFERENCES geracoes(id) ON DELETE CASCADE"
        )
        assert "ordem_da_chamada > 0" in por_nome["chamadas_ordem"]
        for codigo in ("extrair_dados", "gerar_roteiro", "corrigir_roteiro"):
            assert codigo in por_nome["chamadas_motivo"]
        for codigo in ("concluida", "falhou", "recusada"):
            assert codigo in por_nome["chamadas_resultado"]
        assert "texto_enviado_para_ia >= 0" in por_nome["chamadas_texto_enviado_para_ia"]
        assert "texto_reusado >= 0" in por_nome["chamadas_texto_reusado"]
        assert "texto_resposta >= 0" in por_nome["chamadas_texto_resposta"]
        assert "custo_dolar IS NULL" in por_nome["chamadas_custo"]
        assert "custo_dolar >=" in por_nome["chamadas_custo"]
        assert por_nome["indice_unico_ordem_da_chamada"] == (
            "UNIQUE (id_geracao, ordem_da_chamada)"
        )

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "chamadas_ia_pkey",
            "indice_unico_ordem_da_chamada",
            "indice_chamadas_por_data_inicio",
        }
        assert "(data_inicio)" in definicoes["indice_chamadas_por_data_inicio"]
        assert gatilhos == []

    asyncio.run(comparar())
