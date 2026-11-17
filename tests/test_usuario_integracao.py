"""Compara o modelo Usuario com a tabela existente. Só leitura."""

import asyncio
import os
import uuid

from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.usuario import Usuario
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
      AND c.relname = 'usuarios'
      AND a.attnum > 0
      AND NOT a.attisdropped
    ORDER BY a.attnum
    """
)

CONSULTA_INDICES = text(
    """
    SELECT indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = 'usuarios'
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
      AND c.relname = 'usuarios'
      AND NOT t.tgisinternal
    """
)

TIPOS_DO_MODELO = {
    "id": "uuid",
    "nome_completo": "text",
    "email": "text",
    "telefone": "text",
    "pais_onde_mora": "text",
    "caminho_da_foto": "text",
    "senha_protegida": "text",
    "data_aceite_termos": "timestamp with time zone",
    "data_criacao": "timestamp with time zone",
    "data_atualizacao": "timestamp with time zone",
    "versao_do_token": "integer",
    "versao_dos_termos": "text",
}


def test_mapeamento_confere_com_a_tabela_usuarios():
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
                indices = (await sessao.execute(CONSULTA_INDICES)).mappings().all()
                gatilhos = (await sessao.execute(CONSULTA_GATILHOS)).all()
                valor = (
                    await sessao.execute(text("SELECT CAST('00000000-0000-0000-0000-000000000000' AS uuid)"))
                ).scalar_one()
        finally:
            await motor.dispose()

        assert [linha["coluna"] for linha in colunas] == list(Usuario.__table__.c.keys())
        for linha in colunas:
            coluna = Usuario.__table__.c[linha["coluna"]]
            assert linha["tipo"] == TIPOS_DO_MODELO[linha["coluna"]]
            assert linha["obrigatorio"] is (not coluna.nullable)
            padrao_do_banco = linha["padrao"]
            padrao_do_modelo = None if coluna.server_default is None else str(coluna.server_default.arg)
            assert padrao_do_banco == padrao_do_modelo

        definicoes = {linha["indexname"]: linha["indexdef"] for linha in indices}
        assert set(definicoes) == {"usuarios_pkey", "indice_unico_email_do_usuario"}
        assert "UNIQUE" in definicoes["indice_unico_email_do_usuario"]
        assert "lower(email)" in definicoes["indice_unico_email_do_usuario"]
        assert "(id)" in definicoes["usuarios_pkey"]
        assert gatilhos == []
        assert isinstance(valor, uuid.UUID)

    asyncio.run(comparar())
