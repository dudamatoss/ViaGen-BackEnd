"""Compara o modelo Trajeto com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.trajeto import Trajeto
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
      AND c.relname = 'trajetos'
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
      AND c.relname = 'trajetos'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'trajetos'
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
      AND c.relname = 'trajetos'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_saida": "uuid",
    "id_chegada": "uuid",
    "transporte": "text",
    "distancia_em_metros": "integer",
    "tempo_em_segundos": "integer",
    "servico": "text",
    "data_calculo": "timestamp with time zone",
    "assinatura": "text",  # Tarefa 17
}


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Trajeto.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome == "servico" and texto == "'rotas_do_google'":
        return "'rotas_do_google'::text"
    return texto


def test_mapeamento_confere_com_a_tabela_trajetos():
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

        assert [linha["coluna"] for linha in colunas] == list(Trajeto.__table__.c.keys())
        for linha in colunas:
            coluna = Trajeto.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "trajetos_pkey",
            "trajetos_id_saida_fkey",
            "trajetos_id_chegada_fkey",
            "indice_unico_saida_do_trajeto",
            "indice_unico_chegada_do_trajeto",
            "trajetos_pontas_diferentes",
            "trajetos_distancia",
            "trajetos_tempo",
            "trajetos_assinatura",  # Tarefa 17
        }
        assert por_nome["trajetos_pkey"] == "PRIMARY KEY (id)"
        assert "REFERENCES paradas(id) ON DELETE CASCADE" in por_nome["trajetos_id_saida_fkey"]
        assert "id_saida" in por_nome["trajetos_id_saida_fkey"]
        assert "REFERENCES paradas(id) ON DELETE CASCADE" in por_nome["trajetos_id_chegada_fkey"]
        assert "id_chegada" in por_nome["trajetos_id_chegada_fkey"]
        assert por_nome["indice_unico_saida_do_trajeto"] == "UNIQUE (id_saida)"
        assert por_nome["indice_unico_chegada_do_trajeto"] == "UNIQUE (id_chegada)"
        assert "id_saida <> id_chegada" in por_nome["trajetos_pontas_diferentes"]
        assert "distancia_em_metros >= 0" in por_nome["trajetos_distancia"]
        assert "tempo_em_segundos >= 0" in por_nome["trajetos_tempo"]
        assert "assinatura IS NULL" in por_nome["trajetos_assinatura"] and "[0-9a-f]{16}" in por_nome["trajetos_assinatura"]

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "trajetos_pkey",
            "indice_unico_saida_do_trajeto",
            "indice_unico_chegada_do_trajeto",
        }
        assert gatilhos == []

    asyncio.run(comparar())
