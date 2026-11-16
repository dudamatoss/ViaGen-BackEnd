"""Aplica a migração de evitar pedágio num banco temporário com uma viagem antiga.

Não abre `viagen` nem `viagen_auditoria`. O banco criado aqui é apagado
no fim. A reversão também roda só nesse banco.

Exige um servidor Postgres local acessível e um papel com CREATEDB. Sem isso o
teste é PULADO com o motivo. Falha de SQL da migração continua sendo falha.
"""

from pathlib import Path

import psycopg
import pytest
from psycopg import sql

RAIZ = Path(__file__).resolve().parents[1]
BANCO = "viagen_migracao_evitar_pedagios"
_SUBIDA = RAIZ / "db" / "migracoes" / "2026-11-15-evitar-pedagios.sql"
_DESCIDA = RAIZ / "db" / "migracoes" / "2026-11-15-evitar-pedagios-reverter.sql"

_ANTIGO = """
CREATE TABLE viagens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_usuario uuid NOT NULL,
    local_de_partida text NOT NULL
);
"""


def _executar(banco: str, script: str) -> None:
    with psycopg.connect(dbname=banco, autocommit=True) as conexao:
        with psycopg.ClientCursor(conexao) as cursor:
            cursor.execute(script)


def _apagar() -> None:
    with psycopg.connect(dbname="postgres", autocommit=True) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = %s AND pid <> pg_backend_pid()
                """,
                (BANCO,),
            )
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BANCO,))
            if cursor.fetchone():
                conexao.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(BANCO)))


def _exigir_servidor_com_createdb() -> None:
    try:
        with psycopg.connect(dbname="postgres", autocommit=True, connect_timeout=3) as conexao:
            permitido = conexao.execute(
                "SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
    except psycopg.OperationalError as erro:
        pytest.skip(f"Servidor Postgres local inacessível: {type(erro).__name__}")
    if not permitido or not permitido[0]:
        pytest.skip("O papel do Postgres não tem CREATEDB para criar o banco temporário")


@pytest.fixture
def banco_antigo():
    _exigir_servidor_com_createdb()
    _apagar()
    with psycopg.connect(dbname="postgres", autocommit=True) as conexao:
        conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(BANCO)))
    _executar(BANCO, _ANTIGO)
    yield
    _apagar()


def _colunas() -> set[str]:
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'viagens'"
            )
            return {linha[0] for linha in cursor.fetchall()}


def test_migracao_marca_falso_na_viagem_antiga_e_e_idempotente(banco_antigo):
    del banco_antigo
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "INSERT INTO viagens (id_do_usuario, local_de_partida) "
                "VALUES (gen_random_uuid(), 'Casa') RETURNING id"
            )
            antiga = cursor.fetchone()[0]
        conexao.commit()

    _executar(BANCO, _SUBIDA.read_text())
    _executar(BANCO, _SUBIDA.read_text())

    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "SELECT evitar_pedagios, local_de_partida FROM viagens WHERE id = %s",
                (antiga,),
            )
            assert cursor.fetchone() == (False, "Casa")
            cursor.execute(
                "SELECT is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'viagens' AND column_name = 'evitar_pedagios'"
            )
            assert cursor.fetchone() == ("NO", "false")
            cursor.execute("SELECT count(*) FROM viagens")
            assert cursor.fetchone()[0] == 1


def test_reversao_remove_a_coluna_sem_apagar_a_viagem(banco_antigo):
    del banco_antigo
    _executar(BANCO, _SUBIDA.read_text())
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "INSERT INTO viagens (id_do_usuario, local_de_partida, evitar_pedagios) "
                "VALUES (gen_random_uuid(), 'Casa', true) RETURNING id"
            )
            viagem = cursor.fetchone()[0]
        conexao.commit()
    assert "evitar_pedagios" in _colunas()

    _executar(BANCO, _DESCIDA.read_text())
    _executar(BANCO, _DESCIDA.read_text())

    assert "evitar_pedagios" not in _colunas()
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute("SELECT local_de_partida FROM viagens WHERE id = %s", (viagem,))
            assert cursor.fetchone() == ("Casa",)
