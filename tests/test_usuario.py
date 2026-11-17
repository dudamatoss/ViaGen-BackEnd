import uuid
from datetime import datetime

from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Usuario.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Usuario.__tablename__ == "usuarios"
    assert list(Usuario.__table__.c.keys()) == [
        "id",
        "nome_completo",
        "email",
        "telefone",
        "pais_onde_mora",
        "caminho_da_foto",
        "senha_protegida",
        "data_aceite_termos",
        "data_criacao",
        "data_atualizacao",
        "versao_do_token",
        "versao_dos_termos",
    ]


def test_chave_primaria_e_uuid_gerado_no_banco():
    coluna = _coluna("id")

    assert list(Usuario.__table__.primary_key.columns) == [coluna]
    assert Usuario.__table__.primary_key.name == "usuarios_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_textos_obrigatorios_e_opcionais():
    obrigatorios = ("nome_completo", "email", "senha_protegida")
    opcionais = ("telefone", "pais_onde_mora", "caminho_da_foto")

    for nome in obrigatorios:
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is False
        assert _padrao(nome) is None
    for nome in opcionais:
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is True
        assert _padrao(nome) is None


def test_email_unico_e_o_indice_em_minusculas():
    assert _coluna("email").unique is not True
    indices = {indice.name: indice for indice in Usuario.__table__.indexes}

    assert set(indices) == {"indice_unico_email_do_usuario"}
    indice = indices["indice_unico_email_do_usuario"]
    assert indice.unique is True
    sql = str(CreateIndex(indice).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX indice_unico_email_do_usuario" in sql
    assert "lower(email)" in sql


def test_instantes_usam_timestamptz_e_so_dois_tem_padrao():
    for nome in ("data_aceite_termos", "data_criacao", "data_atualizacao"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, TIMESTAMP)
        assert coluna.type.timezone is True
        assert coluna.nullable is False
        assert coluna.type.python_type is datetime
        assert coluna.onupdate is None

    assert _padrao("data_aceite_termos") is None
    assert _padrao("data_criacao") == "now()"
    assert _padrao("data_atualizacao") == "now()"
