"""Compara o modelo Proposta com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.proposta import Proposta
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
      AND c.relname = 'propostas'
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
      AND c.relname = 'propostas'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'propostas'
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
      AND c.relname = 'propostas'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_da_viagem": "uuid",
    "numero_da_proposta": "integer",
    "status_exibicao": "text",
    "atual": "boolean",
    "data_inicio": "date",
    "quantidade_de_dias": "integer",
    "data_criacao": "timestamp with time zone",
}

STATUS = ("rascunho", "aprovado", "aprovado_com_ressalvas", "bloqueado")


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Proposta.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome == "status_exibicao" and texto == "'rascunho'":
        return "'rascunho'::text"
    return texto


def test_mapeamento_confere_com_a_tabela_propostas():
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

        assert [linha["coluna"] for linha in colunas] == list(Proposta.__table__.c.keys())
        for linha in colunas:
            coluna = Proposta.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "propostas_pkey",
            "propostas_id_da_viagem_fkey",
            "propostas_numero",
            "propostas_status",
            "propostas_dias",
            "propostas_atual_so_se_aprovada",
            "indice_unico_numero_da_proposta",
        }
        assert por_nome["propostas_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["propostas_id_da_viagem_fkey"]
            == "FOREIGN KEY (id_da_viagem) REFERENCES viagens(id) ON DELETE CASCADE"
        )
        assert "numero_da_proposta > 0" in por_nome["propostas_numero"]
        assert "quantidade_de_dias > 0" in por_nome["propostas_dias"]
        for codigo in STATUS:
            assert f"'{codigo}'" in por_nome["propostas_status"]
        assert "aprovado_com_ressalvas" in por_nome["propostas_atual_so_se_aprovada"]
        assert "rascunho" not in por_nome["propostas_atual_so_se_aprovada"]
        assert (
            por_nome["indice_unico_numero_da_proposta"]
            == "UNIQUE (id_da_viagem, numero_da_proposta)"
        )

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "propostas_pkey",
            "indice_unico_numero_da_proposta",
            "indice_uma_proposta_atual_por_viagem",
        }
        parcial = definicoes["indice_uma_proposta_atual_por_viagem"]
        assert "UNIQUE" in parcial
        assert "(id_da_viagem)" in parcial
        assert "WHERE atual" in parcial
        assert gatilhos == []

    asyncio.run(comparar())
