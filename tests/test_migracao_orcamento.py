"""Aplica a migração de orçamento num banco temporário com uma linha antiga.

Não abre `viagen` nem `viagen_auditoria`. O banco criado aqui é apagado
no fim. A reversão também roda só nesse banco.
"""

from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

RAIZ = Path(__file__).resolve().parents[1]
BANCO = "viagen_migracao_orcamento"
_SUBIDA = RAIZ / "db" / "migracoes" / "2026-11-14-viagens-orcamento-por-pessoa.sql"
_DESCIDA = RAIZ / "db" / "migracoes" / "2026-11-14-viagens-orcamento-por-pessoa-reverter.sql"

_ANTIGO = """
CREATE TABLE viagens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    id_do_usuario uuid NOT NULL,
    local_de_partida text NOT NULL,
    quantidade_de_dias integer NOT NULL,
    quantidade_de_viajantes integer NOT NULL,
    data_de_inicio date NOT NULL,
    faixa_de_orcamento text NOT NULL,
    moeda char(3) NOT NULL DEFAULT 'BRL',
    CONSTRAINT viagens_faixa CHECK (
        faixa_de_orcamento IN (
            'nao_definido',
            'ate_3000',
            'de_3000_a_5000',
            'de_5000_a_8000',
            'de_8000_a_12000',
            'acima_12000'
        )
    )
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


@pytest.fixture
def banco_antigo():
    _recriar()
    yield
    _apagar()


def test_migracao_preserva_faixa_antiga_e_guarda_o_valor_exato(banco_antigo):
    del banco_antigo
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO viagens (
                    id_do_usuario, local_de_partida, quantidade_de_dias,
                    quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento
                ) VALUES (
                    gen_random_uuid(), 'Casa', 3, 2, '2026-12-01', 'ate_3000'
                ) RETURNING id
                """
            )
            antiga = cursor.fetchone()[0]
        conexao.commit()

    _executar(BANCO, _SUBIDA.read_text())
    _executar(BANCO, _SUBIDA.read_text())

    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT faixa_de_orcamento, orcamento_por_pessoa, moeda
                FROM viagens WHERE id = %s
                """,
                (antiga,),
            )
            assert cursor.fetchone() == ("ate_3000", None, "BRL")

            cursor.execute(
                """
                INSERT INTO viagens (
                    id_do_usuario, local_de_partida, quantidade_de_dias,
                    quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento,
                    orcamento_por_pessoa
                ) VALUES (
                    gen_random_uuid(), 'Casa', 3, 2, '2026-12-01',
                    'personalizado', 1999.99
                ) RETURNING orcamento_por_pessoa
                """
            )
            assert cursor.fetchone()[0] == Decimal("1999.99")
        conexao.commit()

        with conexao.cursor() as cursor:
            with pytest.raises(psycopg.errors.CheckViolation):
                cursor.execute(
                    """
                    INSERT INTO viagens (
                        id_do_usuario, local_de_partida, quantidade_de_dias,
                        quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento
                    ) VALUES (
                        gen_random_uuid(), 'Casa', 3, 2, '2026-12-01', 'personalizado'
                    )
                    """
                )
            conexao.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                cursor.execute(
                    """
                    INSERT INTO viagens (
                        id_do_usuario, local_de_partida, quantidade_de_dias,
                        quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento,
                        orcamento_por_pessoa
                    ) VALUES (
                        gen_random_uuid(), 'Casa', 3, 2, '2026-12-01',
                        'personalizado', 0
                    )
                    """
                )
            conexao.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                cursor.execute(
                    """
                    INSERT INTO viagens (
                        id_do_usuario, local_de_partida, quantidade_de_dias,
                        quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento,
                        orcamento_por_pessoa
                    ) VALUES (
                        gen_random_uuid(), 'Casa', 3, 2, '2026-12-01',
                        'personalizado', -10
                    )
                    """
                )
            conexao.rollback()

            with pytest.raises(psycopg.errors.CheckViolation):
                cursor.execute(
                    """
                    INSERT INTO viagens (
                        id_do_usuario, local_de_partida, quantidade_de_dias,
                        quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento,
                        orcamento_por_pessoa
                    ) VALUES (
                        gen_random_uuid(), 'Casa', 3, 2, '2026-12-01',
                        'ate_1000', 1000
                    )
                    """
                )
            conexao.rollback()

    with pytest.raises(psycopg.errors.RaiseException):
        _executar(BANCO, _DESCIDA.read_text())

    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM viagens
                WHERE faixa_de_orcamento <> 'ate_3000'
                   OR orcamento_por_pessoa IS NOT NULL
                """
            )
        conexao.commit()

    _executar(BANCO, _DESCIDA.read_text())

    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_name = 'viagens' AND column_name = 'orcamento_por_pessoa'
                """
            )
            assert cursor.fetchone() is None
            cursor.execute("SELECT faixa_de_orcamento FROM viagens")
            assert cursor.fetchall() == [("ate_3000",)]
