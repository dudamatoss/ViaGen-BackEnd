"""Compara o modelo Configuracao com a tabela existente. Só leitura."""

import asyncio
import os

from sqlalchemy import text

from app.configuracao import Configuracao as ConfiguracaoDeAmbiente
from app.modelos.configuracao import Configuracao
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
      AND c.relname = 'configuracoes'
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
      AND c.relname = 'configuracoes'
      AND contype IN ('p', 'f', 'c', 'u')
    ORDER BY con.conname
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'configuracoes'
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
      AND c.relname = 'configuracoes'
      AND NOT t.tgisinternal
    """
)

TIPOS = {
    "id_do_usuario": "uuid",
    "idioma": "text",
    "aparencia_da_tela": "text",
    "data_atualizacao": "timestamp with time zone",
    "tamanho_da_fonte": "text",
}

PADROES_DO_CATALOGO = {
    "idioma": "'pt-BR'::text",
    "aparencia_da_tela": "'sistema'::text",
    "tamanho_da_fonte": "'padrao'::text",
}


def _padrao_do_modelo(nome: str) -> str | None:
    clausula = Configuracao.__table__.c[nome].server_default
    if clausula is None:
        return None
    texto = str(clausula.arg)
    if nome in PADROES_DO_CATALOGO and texto == PADROES_DO_CATALOGO[nome].removesuffix("::text"):
        return PADROES_DO_CATALOGO[nome]
    return texto


def test_mapeamento_confere_com_a_tabela_configuracoes():
    usuario = os.environ.get("USER", "")
    configuracao = ConfiguracaoDeAmbiente(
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

        assert [linha["coluna"] for linha in colunas] == list(Configuracao.__table__.c.keys())
        for linha in colunas:
            coluna = Configuracao.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            assert linha["padrao"] == _padrao_do_modelo(linha["coluna"])

        por_nome = {linha["conname"]: linha["definicao"] for linha in restricoes}
        assert set(por_nome) == {
            "configuracoes_pkey",
            "configuracoes_id_do_usuario_fkey",
            "configuracoes_idioma",
            "configuracoes_aparencia",
            "configuracoes_tamanho_da_fonte",
        }
        assert por_nome["configuracoes_pkey"] == "PRIMARY KEY (id_do_usuario)"
        assert (
            por_nome["configuracoes_id_do_usuario_fkey"]
            == "FOREIGN KEY (id_do_usuario) REFERENCES usuarios(id) ON DELETE CASCADE"
        )
        assert "pt-BR" in por_nome["configuracoes_idioma"]
        for codigo in ("claro", "escuro", "sistema"):
            assert codigo in por_nome["configuracoes_aparencia"]
        for codigo in ("pequeno", "padrao", "grande", "muito_grande"):
            assert codigo in por_nome["configuracoes_tamanho_da_fonte"]

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {"configuracoes_pkey"}
        assert gatilhos == []

    asyncio.run(comparar())
