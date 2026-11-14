"""Aplica a migração de destinos num banco temporário com uma linha antiga.

Não abre `viagen` nem `viagen_auditoria`. O banco criado aqui é apagado
no fim. A reversão também roda só nesse banco.
"""

from pathlib import Path

import psycopg
import pytest
from psycopg import sql

RAIZ = Path(__file__).resolve().parents[1]
BANCO = "viagen_migracao_destinos"
_SUBIDA = RAIZ / "db" / "migracoes" / "2026-11-13-destinos-pais-cidade-permanencia.sql"
_DESCIDA = RAIZ / "db" / "migracoes" / "2026-11-13-destinos-pais-cidade-permanencia-reverter.sql"

_ANTIGO = """
CREATE TABLE usuarios (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nome_completo text NOT NULL,
    email text NOT NULL,
    senha_protegida text NOT NULL,
    data_aceite_termos timestamptz NOT NULL
);
CREATE TABLE lugares (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_google text NOT NULL UNIQUE,
    nome_do_lugar text NOT NULL,
    tipo_busca text NOT NULL
);
CREATE TABLE viagens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_usuario uuid NOT NULL REFERENCES usuarios (id),
    local_de_partida text NOT NULL,
    quantidade_de_dias integer NOT NULL,
    quantidade_de_viajantes integer NOT NULL,
    data_de_inicio date NOT NULL,
    faixa_de_orcamento text NOT NULL
);
CREATE TABLE destinos (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_da_viagem uuid NOT NULL REFERENCES viagens (id) ON DELETE CASCADE,
    ordem_do_destino integer NOT NULL,
    nome_destino text NOT NULL,
    id_lugar uuid REFERENCES lugares (id) ON DELETE RESTRICT,
    CONSTRAINT destinos_ordem CHECK (ordem_do_destino > 0),
    CONSTRAINT indice_unico_destino_na_viagem UNIQUE (id_da_viagem, ordem_do_destino)
);
"""


def _executar(banco: str, script: str) -> None:
    with psycopg.connect(dbname=banco, autocommit=True) as conexao:
        with psycopg.ClientCursor(conexao) as cursor:
            cursor.execute(script)


def _recriar() -> None:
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
            conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(BANCO)))
    _executar(BANCO, _ANTIGO)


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


def _colunas() -> list[str]:
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'destinos'
                ORDER BY ordinal_position
                """
            )
            return [linha[0] for linha in cursor.fetchall()]


def test_migracao_preserva_o_destino_antigo():
    assert BANCO not in {"viagen", "viagen_auditoria"}
    _recriar()
    try:
        with psycopg.connect(dbname=BANCO) as conexao:
            with conexao.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO usuarios (
                        nome_completo, email, senha_protegida, data_aceite_termos
                    ) VALUES ('Pessoa', 'migracao@exemplo.com', 'hash', now())
                    RETURNING id
                    """
                )
                usuario = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO lugares (id_google, nome_do_lugar, tipo_busca)
                    VALUES ('google-migracao', 'Recife', 'geocodificacao')
                    RETURNING id
                    """
                )
                lugar = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO viagens (
                        id_do_usuario, local_de_partida, quantidade_de_dias,
                        quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento
                    ) VALUES (%s, 'Recife', 4, 2, '2026-12-01', 'ate_3000')
                    RETURNING id
                    """,
                    (usuario,),
                )
                viagem = cursor.fetchone()[0]
                cursor.execute(
                    """
                    INSERT INTO destinos (
                        id_da_viagem, ordem_do_destino, nome_destino, id_lugar
                    ) VALUES (%s, 1, 'Recife', %s)
                    RETURNING id
                    """,
                    (viagem, lugar),
                )
                destino = cursor.fetchone()[0]
            conexao.commit()

        _executar(BANCO, _SUBIDA.read_text())
        _executar(BANCO, _SUBIDA.read_text())
        assert _colunas() == [
            "id",
            "id_da_viagem",
            "ordem_do_destino",
            "nome_destino",
            "id_lugar",
            "pais",
            "sigla_do_pais",
            "cidade",
            "id_google_cidade",
            "quantidade_de_dias",
        ]

        with psycopg.connect(dbname=BANCO) as conexao:
            with conexao.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT nome_destino, ordem_do_destino, id_lugar, pais,
                           sigla_do_pais, cidade, id_google_cidade,
                           quantidade_de_dias,
                           pg_typeof(id_google_cidade)::text,
                           pg_typeof(id_lugar)::text
                    FROM destinos
                    WHERE id = %s
                    """,
                    (destino,),
                )
                linha = cursor.fetchone()
                assert linha[:8] == ("Recife", 1, lugar, None, None, None, None, None)
                assert linha[8] == "text"
                assert linha[9] == "uuid"
                cursor.execute(
                    """
                    UPDATE destinos
                    SET pais = 'Itália', sigla_do_pais = 'IT', cidade = 'Roma',
                        id_google_cidade = 'ChIJpermanencia', quantidade_de_dias = 5
                    WHERE id = %s
                    RETURNING id_google_cidade, quantidade_de_dias
                    """,
                    (destino,),
                )
                assert cursor.fetchone() == ("ChIJpermanencia", 5)
            conexao.commit()
        with psycopg.connect(dbname=BANCO) as conexao:
            with conexao.cursor() as cursor:
                with pytest.raises(psycopg.errors.CheckViolation):
                    cursor.execute(
                        "UPDATE destinos SET quantidade_de_dias = 0 WHERE id = %s",
                        (destino,),
                    )
            conexao.rollback()
            with conexao.cursor() as cursor:
                with pytest.raises(psycopg.errors.CheckViolation):
                    cursor.execute(
                        "UPDATE destinos SET sigla_do_pais = 'it' WHERE id = %s",
                        (destino,),
                    )
            conexao.rollback()

        _executar(BANCO, _DESCIDA.read_text())
        assert _colunas() == [
            "id",
            "id_da_viagem",
            "ordem_do_destino",
            "nome_destino",
            "id_lugar",
        ]
        with psycopg.connect(dbname=BANCO) as conexao:
            with conexao.cursor() as cursor:
                cursor.execute(
                    "SELECT nome_destino, ordem_do_destino, id_lugar FROM destinos WHERE id = %s",
                    (destino,),
                )
                assert cursor.fetchone() == ("Recife", 1, lugar)
    finally:
        _apagar()
