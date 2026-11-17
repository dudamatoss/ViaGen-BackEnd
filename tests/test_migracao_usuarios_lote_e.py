"""Migrations do Lote E (`usuarios.versao_do_token` e `versao_dos_termos`) num banco temporário.

Não abre `viagen`, `viagen_auditoria` nem `viagen_validacao`. O banco criado aqui é apagado no fim.
Exige servidor Postgres local com CREATEDB; sem isso os testes são PULADOS com o motivo.
"""

import threading
import time
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

RAIZ = Path(__file__).resolve().parents[1]
BANCO = "viagen_migracao_usuarios_lote_e"
_PASTA = RAIZ / "db" / "migracoes"
_TOKEN = (_PASTA / "2026-11-17-usuarios-versao-do-token.sql").read_text()
_TOKEN_REV = (_PASTA / "2026-11-17-usuarios-versao-do-token-reverter.sql").read_text()
_TERMOS = (_PASTA / "2026-11-17-usuarios-versao-dos-termos.sql").read_text()
_TERMOS_REV = (_PASTA / "2026-11-17-usuarios-versao-dos-termos-reverter.sql").read_text()

_ANTIGO = """
CREATE TABLE usuarios (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nome_completo text NOT NULL,
    email text NOT NULL,
    senha_protegida text NOT NULL,
    data_aceite_termos timestamptz NOT NULL
);
"""
_INSERIR = (
    "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
    "VALUES ('A', %s, 'h', now())"
)


def _executar(script: str, banco: str = BANCO) -> None:
    with psycopg.connect(dbname=banco, autocommit=True) as conexao:
        with psycopg.ClientCursor(conexao) as cursor:
            cursor.execute(script)


def _apagar() -> None:
    with psycopg.connect(dbname="postgres", autocommit=True) as conexao:
        conexao.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
            (BANCO,),
        )
        if conexao.execute("SELECT 1 FROM pg_database WHERE datname = %s", (BANCO,)).fetchone():
            conexao.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(BANCO)))


@pytest.fixture
def banco_antigo():
    try:
        with psycopg.connect(dbname="postgres", autocommit=True, connect_timeout=3) as conexao:
            permitido = conexao.execute("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
    except psycopg.OperationalError as erro:
        pytest.skip(f"Servidor Postgres local inacessível: {type(erro).__name__}")
    if not permitido or not permitido[0]:
        pytest.skip("O papel do Postgres não tem CREATEDB para criar o banco temporário")
    _apagar()
    with psycopg.connect(dbname="postgres", autocommit=True) as conexao:
        conexao.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(BANCO)))
    _executar(_ANTIGO)
    yield
    _apagar()


def _colunas() -> set[str]:
    with psycopg.connect(dbname=BANCO) as conexao:
        return {l[0] for l in conexao.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'usuarios'")}


def _contas() -> list[tuple]:
    with psycopg.connect(dbname=BANCO) as conexao:
        return conexao.execute("SELECT email, versao_do_token, versao_dos_termos FROM usuarios ORDER BY email").fetchall()


def test_contas_antigas_recebem_zero_e_legado_e_os_scripts_sao_idempotentes(banco_antigo):
    del banco_antigo
    _executar(_INSERIR.replace("%s", "'a@x.com'") + "; " + _INSERIR.replace("%s", "'b@x.com'"))

    for _ in range(2):
        _executar(_TOKEN)
        _executar(_TERMOS)

    assert _contas() == [("a@x.com", 0, "legado"), ("b@x.com", 0, "legado")]
    with psycopg.connect(dbname=BANCO) as conexao:
        tipos = conexao.execute(
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'usuarios' AND column_name LIKE 'versao%' ORDER BY column_name"
        ).fetchall()
    assert tipos == [
        ("versao_do_token", "integer", "NO", "0"),
        ("versao_dos_termos", "text", "NO", "'legado'::text"),
    ]


def test_codigo_antigo_continua_gravando_depois_da_migracao(banco_antigo):
    del banco_antigo
    _executar(_TOKEN)
    _executar(_TERMOS)
    _executar(_INSERIR.replace("%s", "'velho@x.com'"))  # sem as colunas novas: usa os padrões

    assert _contas() == [("velho@x.com", 0, "legado")]


@pytest.mark.parametrize(
    "valor",
    ["legado", "2026-11-17", "a", "A.b_c-1", "x" * 40],
)
def test_versao_dos_termos_aceita(banco_antigo, valor):
    del banco_antigo
    _executar(_TERMOS)
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        conexao.execute(
            "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos, versao_dos_termos) "
            "VALUES ('A', 'a@x.com', 'h', now(), %s)",
            (valor,),
        )


@pytest.mark.parametrize(
    "valor",
    [" 2026", "2026 ", "a b", "2026\n11", "2026-11\n", "", "   ", "x" * 41, "çã", "a/b"],
)
def test_versao_dos_termos_recusa(banco_antigo, valor):
    del banco_antigo
    _executar(_TERMOS)
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        with pytest.raises(psycopg.errors.CheckViolation):
            conexao.execute(
                "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos, versao_dos_termos) "
                "VALUES ('A', 'a@x.com', 'h', now(), %s)",
                (valor,),
            )


def test_versao_do_token_negativa_e_recusada(banco_antigo):
    del banco_antigo
    _executar(_TOKEN)
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        with pytest.raises(psycopg.errors.CheckViolation):
            conexao.execute(
                "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos, versao_do_token) "
                "VALUES ('A', 'a@x.com', 'h', now(), -1)"
            )


def test_reversoes_removem_as_colunas_sem_apagar_conta_e_valem_duas_vezes(banco_antigo):
    del banco_antigo
    _executar(_INSERIR.replace("%s", "'a@x.com'"))
    _executar(_TOKEN)
    _executar(_TERMOS)

    for _ in range(2):
        _executar(_TERMOS_REV)
        _executar(_TOKEN_REV)

    assert _colunas() == {"id", "nome_completo", "email", "senha_protegida", "data_aceite_termos"}
    with psycopg.connect(dbname=BANCO) as conexao:
        assert conexao.execute("SELECT count(*) FROM usuarios").fetchone()[0] == 1


def test_reversao_dos_termos_recusa_quando_ha_versao_real(banco_antigo):
    del banco_antigo
    _executar(_TOKEN)
    _executar(_TERMOS)
    _executar("INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos, versao_dos_termos) "
              "VALUES ('A', 'a@x.com', 'h', now(), '2026-11-17')")

    with pytest.raises(psycopg.errors.RaiseException):
        _executar(_TERMOS_REV)

    assert "versao_dos_termos" in _colunas()
    assert _contas() == [("a@x.com", 0, "2026-11-17")]


def test_reversao_dos_termos_nao_apaga_versao_gravada_por_cadastro_concorrente(banco_antigo):
    """A conferência roda sob o lock exclusivo: um cadastro em curso não escapa dela (R1)."""

    del banco_antigo
    _executar(_TOKEN)
    _executar(_TERMOS)
    concorrente = psycopg.connect(dbname=BANCO)
    concorrente.execute(
        "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos, versao_dos_termos) "
        "VALUES ('B', 'b@x.com', 'h', now(), '2026-11-17')"
    )
    resultado: dict[str, object] = {}

    def reverter() -> None:
        try:
            _executar(_TERMOS_REV)
        except psycopg.Error as erro:
            resultado["erro"] = erro

    fio = threading.Thread(target=reverter)
    fio.start()
    time.sleep(1.0)  # a reversão fica esperando o lock
    concorrente.commit()
    fio.join(timeout=15)
    concorrente.close()

    assert isinstance(resultado.get("erro"), psycopg.errors.RaiseException)
    assert "versao_dos_termos" in _colunas()
    assert _contas() == [("b@x.com", 0, "2026-11-17")]
