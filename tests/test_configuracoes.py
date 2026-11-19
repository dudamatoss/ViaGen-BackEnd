import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.configuracao import Configuracao
from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos

APARENCIAS = ("claro", "escuro", "sistema")


def _coluna(nome: str):
    return Configuracao.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Configuracao.__tablename__ == "configuracoes"
    assert list(Configuracao.__table__.c.keys()) == [
        "id_do_usuario",
        "idioma",
        "aparencia_da_tela",
        "data_atualizacao",
        "tamanho_da_fonte",
    ]
    assert Configuracao.__table__.indexes == set()


def test_a_chave_e_o_id_da_conta():
    coluna = _coluna("id_do_usuario")

    assert list(Configuracao.__table__.primary_key.columns) == [coluna]
    assert Configuracao.__table__.primary_key.name == "configuracoes_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id_do_usuario") is None
    assert coluna.default is None

    restricoes = {
        restricao.name: restricao
        for restricao in Configuracao.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"configuracoes_id_do_usuario_fkey"}
    usuario = restricoes["configuracoes_id_do_usuario_fkey"]
    assert list(usuario.columns.keys()) == ["id_do_usuario"]
    assert usuario.elements[0].target_fullname == "usuarios.id"
    assert usuario.ondelete == "CASCADE"
    assert usuario.onupdate == "NO ACTION"


def test_idioma_aparencia_e_data_seguem_o_banco():
    idioma = _coluna("idioma")
    assert isinstance(idioma.type, Text)
    assert idioma.nullable is False
    assert idioma.default is None
    assert _padrao("idioma") == "'pt-BR'"
    aparencia = _coluna("aparencia_da_tela")
    assert isinstance(aparencia.type, Text)
    assert aparencia.nullable is False
    assert _padrao("aparencia_da_tela") == "'sistema'"
    tamanho = _coluna("tamanho_da_fonte")
    assert isinstance(tamanho.type, Text)
    assert tamanho.nullable is False
    assert _padrao("tamanho_da_fonte") == "'padrao'"
    atualizacao = _coluna("data_atualizacao")
    assert isinstance(atualizacao.type, TIMESTAMP)
    assert atualizacao.type.timezone is True
    assert atualizacao.type.python_type is datetime
    assert atualizacao.nullable is False
    assert atualizacao.onupdate is None
    assert _padrao("data_atualizacao") == "now()"

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Configuracao.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["configuracoes_idioma"] == "idioma = 'pt-BR'"
    for codigo in APARENCIAS:
        assert f"'{codigo}'" in checks["configuracoes_aparencia"]


def test_relacionamento_e_no_maximo_uma_linha_por_usuario():
    registrar_modelos()

    assert set(Configuracao.__mapper__.relationships.keys()) == {"usuario"}
    volta = Configuracao.__mapper__.relationships["usuario"]
    ida = Usuario.__mapper__.relationships["configuracao"]
    assert volta.uselist is False
    assert volta.back_populates == "configuracao"
    assert volta.mapper.class_ is Usuario
    assert ida.uselist is False
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "usuario"
    assert ida.mapper.class_ is Configuracao
    assert "delete" not in ida.cascade
