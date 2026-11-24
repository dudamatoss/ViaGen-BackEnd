"""Compara o modelo Parada com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.parada import Parada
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
      AND c.relname = 'paradas'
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
      AND c.relname = 'paradas'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'paradas'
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
      AND c.relname = 'paradas'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id": "uuid",
    "id_do_dia": "uuid",
    "ordem_no_dia": "integer",
    "id_lugar": "uuid",
    "nome_da_parada": "text",
    "cidade": "text",
    "pais": "text",
    "hora_de_inicio": "time without time zone",
    "hora_de_fim": "time without time zone",
    "horario_visita": "text",
    "comentario": "text",
    "tipo_da_parada": "text",
    "atividade_principal": "text",
    "descricao": "text",
    "destaques": "jsonb",
    "dicas": "jsonb",
    "origem_da_hospedagem": "text",
}

TIPOS_DA_PARADA = ("atracao", "restaurante", "hospedagem", "deslocamento", "chegada", "livre")
HORARIOS = (
    "ainda_nao_verificado",
    "horario_desconhecido",
    "dentro_do_horario",
    "fora_do_horario",
)


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Parada.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome == "horario_visita" and texto == "'ainda_nao_verificado'":
        return "'ainda_nao_verificado'::text"
    return texto


def test_mapeamento_confere_com_a_tabela_paradas():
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

        assert [linha["coluna"] for linha in colunas] == list(Parada.__table__.c.keys())
        for linha in colunas:
            coluna = Parada.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "paradas_pkey",
            "paradas_id_do_dia_fkey",
            "paradas_id_lugar_fkey",
            "paradas_ordem",
            "paradas_horario",
            "paradas_tipo",
            "paradas_destaques",
            "paradas_dicas",
            "paradas_origem_da_hospedagem",
            "indice_unico_ordem_no_dia",
        }
        assert por_nome["paradas_pkey"] == "PRIMARY KEY (id)"
        assert (
            por_nome["paradas_id_do_dia_fkey"]
            == "FOREIGN KEY (id_do_dia) REFERENCES dias_roteiro(id) ON DELETE CASCADE"
        )
        assert (
            por_nome["paradas_id_lugar_fkey"]
            == "FOREIGN KEY (id_lugar) REFERENCES lugares(id) ON DELETE RESTRICT"
        )
        assert "ordem_no_dia > 0" in por_nome["paradas_ordem"]
        for codigo in HORARIOS:
            assert f"'{codigo}'" in por_nome["paradas_horario"]
        assert por_nome["indice_unico_ordem_no_dia"] == "UNIQUE (id_do_dia, ordem_no_dia)"
        # Migration de 18/11/2026 (tipo e conteúdo da parada): os 6 valores do tipo e os limites das listas.
        for codigo in TIPOS_DA_PARADA:
            assert f"'{codigo}'" in por_nome["paradas_tipo"]
        assert por_nome["paradas_tipo"].count("'") == 2 * len(TIPOS_DA_PARADA)  # nenhum valor a mais
        assert "tipo_da_parada IS NULL" in por_nome["paradas_tipo"]
        assert "jsonb_typeof(destaques) = 'array'" in por_nome["paradas_destaques"]
        assert "jsonb_array_length(destaques) <= 8" in por_nome["paradas_destaques"]
        assert "jsonb_typeof(dicas) = 'array'" in por_nome["paradas_dicas"]
        assert "jsonb_array_length(dicas) <= 6" in por_nome["paradas_dicas"]

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {
            "paradas_pkey",
            "indice_unico_ordem_no_dia",
            "indice_lugar_da_parada",
        }
        assert "(id_lugar)" in definicoes["indice_lugar_da_parada"]
        assert gatilhos == []

    asyncio.run(comparar())
