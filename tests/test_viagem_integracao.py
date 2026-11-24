"""Compara o modelo Viagem com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.viagem import Viagem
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
      AND c.relname = 'viagens'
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
      AND c.relname = 'viagens'
      AND contype IN ('p', 'f', 'c')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'viagens'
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
      AND c.relname = 'viagens'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_do_usuario": "uuid",
    "local_de_partida": "text",
    "id_lugar_partida": "uuid",
    "quantidade_de_dias": "integer",
    "quantidade_de_viajantes": "integer",
    "data_de_inicio": "date",
    "faixa_de_orcamento": "text",
    "moeda": "character(3)",
    "atracoes": "text",
    "observacoes": "text",
    "link_da_imagem_de_capa": "text",
    "resumo_do_roteiro": "text",
    "data_criacao": "timestamp with time zone",
    "data_atualizacao": "timestamp with time zone",
    "orcamento_por_pessoa": "numeric(12,2)",
    "meio_de_locomocao": "text",
    "evitar_pedagios": "boolean",
    "id_lugar_aeroporto_chegada": "uuid",
    "hora_de_chegada": "time without time zone",
    "id_lugar_aeroporto_saida": "uuid",
    "hora_de_saida": "time without time zone",
    "antecedencia_da_saida_em_minutos": "integer",
}

FAIXAS = (
    "nao_definido",
    "ate_3000",
    "de_3000_a_5000",
    "de_5000_a_8000",
    "de_8000_a_12000",
    "acima_12000",
    "ate_1000",
    "de_1000_a_2500",
    "de_2500_a_5000",
    "de_5000_a_10000",
    "acima_10000",
    "personalizado",
)


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Viagem.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome == "moeda" and texto == "'BRL'":
        return "'BRL'::bpchar"
    return texto


def test_mapeamento_confere_com_a_tabela_viagens():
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

        assert [linha["coluna"] for linha in colunas] == list(Viagem.__table__.c.keys())
        for linha in colunas:
            coluna = Viagem.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "viagens_pkey",
            "viagens_id_do_usuario_fkey",
            "viagens_id_lugar_partida_fkey",
            "viagens_id_lugar_aeroporto_chegada_fkey",
            "viagens_id_lugar_aeroporto_saida_fkey",
            "viagens_antecedencia_da_saida",
            "viagens_dias",
            "viagens_viajantes",
            "viagens_faixa",
            "viagens_orcamento",
            "viagens_meio",
        }
        assert por_nome["viagens_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["viagens_id_do_usuario_fkey"]
            == "FOREIGN KEY (id_do_usuario) REFERENCES usuarios(id) ON DELETE CASCADE"
        )
        assert (
            por_nome["viagens_id_lugar_partida_fkey"]
            == "FOREIGN KEY (id_lugar_partida) REFERENCES lugares(id) ON DELETE RESTRICT"
        )
        assert "quantidade_de_dias > 0" in por_nome["viagens_dias"]
        assert "quantidade_de_viajantes > 0" in por_nome["viagens_viajantes"]
        for codigo in FAIXAS:
            assert f"'{codigo}'" in por_nome["viagens_faixa"]
        assert "orcamento_por_pessoa" in por_nome["viagens_orcamento"]
        assert "meio_de_locomocao IS NULL" in por_nome["viagens_meio"]
        assert "'transporte_publico'" in por_nome["viagens_meio"]

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "viagens_pkey",
            "indice_viagens_do_usuario_por_data",
            "indice_lugar_de_partida",
            "indice_aeroporto_de_chegada",
            "indice_aeroporto_de_saida",
        }
        assert "(id_do_usuario, data_criacao DESC)" in definicoes["indice_viagens_do_usuario_por_data"]
        assert "(id_lugar_partida)" in definicoes["indice_lugar_de_partida"]
        assert gatilhos == []

    asyncio.run(comparar())
