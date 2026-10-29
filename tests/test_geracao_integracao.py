"""Compara o modelo Geracao com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.geracao import Geracao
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
      AND c.relname = 'geracoes'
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
      AND c.relname = 'geracoes'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'geracoes'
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
      AND c.relname = 'geracoes'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_da_viagem": "uuid",
    "origem": "text",
    "id_mensagem": "uuid",
    "status_geracao": "text",
    "id_proposta_gerada": "uuid",
    "codigo_erro": "text",
    "data_pedido": "timestamp with time zone",
    "data_inicio": "timestamp with time zone",
    "data_fim": "timestamp with time zone",
}


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Geracao.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome == "status_geracao" and texto == "'pendente'":
        return "'pendente'::text"
    return texto


def test_mapeamento_confere_com_a_tabela_geracoes():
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

        assert [linha["coluna"] for linha in colunas] == list(Geracao.__table__.c.keys())
        for linha in colunas:
            coluna = Geracao.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "geracoes_pkey",
            "geracoes_id_da_viagem_fkey",
            "geracoes_id_mensagem_fkey",
            "geracoes_id_proposta_gerada_fkey",
            "geracoes_origem",
            "geracoes_status",
            "indice_unica_proposta_gerada",
        }
        assert por_nome["geracoes_pkey"] == "PRIMARY KEY (id)"
        assert "REFERENCES viagens(id) ON DELETE CASCADE" in por_nome["geracoes_id_da_viagem_fkey"]
        assert "REFERENCES mensagens(id) ON DELETE SET NULL" in por_nome["geracoes_id_mensagem_fkey"]
        assert (
            "REFERENCES propostas(id) ON DELETE SET NULL"
            in por_nome["geracoes_id_proposta_gerada_fkey"]
        )
        assert "planejamento_inicial" in por_nome["geracoes_origem"]
        assert "ajuste_do_assistente" in por_nome["geracoes_origem"]
        for codigo in ("pendente", "em_andamento", "concluida", "bloqueada", "falhou"):
            assert codigo in por_nome["geracoes_status"]
        assert por_nome["indice_unica_proposta_gerada"] == "UNIQUE (id_proposta_gerada)"

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "geracoes_pkey",
            "indice_unica_proposta_gerada",
            "indice_geracoes_da_viagem_por_data",
            "indice_geracoes_em_aberto",
            "indice_mensagem_da_geracao",
        }
        assert "data_pedido DESC" in definicoes["indice_geracoes_da_viagem_por_data"]
        assert "pendente" in definicoes["indice_geracoes_em_aberto"]
        assert "em_andamento" in definicoes["indice_geracoes_em_aberto"]
        assert "(id_mensagem)" in definicoes["indice_mensagem_da_geracao"]
        assert gatilhos == []

    asyncio.run(comparar())
