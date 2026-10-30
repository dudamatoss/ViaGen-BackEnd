import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID

from app.modelos.notificacao import Notificacao
from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Notificacao.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Notificacao.__tablename__ == "notificacoes"
    assert list(Notificacao.__table__.c.keys()) == [
        "id_do_usuario",
        "avisa_roteiro",
        "avisa_viagem",
        "avisa_novidades",
        "data_atualizacao",
    ]
    assert Notificacao.__table__.indexes == set()


def test_a_chave_e_o_id_da_conta():
    coluna = _coluna("id_do_usuario")

    assert list(Notificacao.__table__.primary_key.columns) == [coluna]
    assert Notificacao.__table__.primary_key.name == "notificacoes_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id_do_usuario") is None
    assert coluna.default is None

    restricoes = {
        restricao.name: restricao
        for restricao in Notificacao.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"notificacoes_id_do_usuario_fkey"}
    usuario = restricoes["notificacoes_id_do_usuario_fkey"]
    assert list(usuario.columns.keys()) == ["id_do_usuario"]
    assert usuario.elements[0].target_fullname == "usuarios.id"
    assert usuario.ondelete == "CASCADE"
    assert usuario.onupdate == "NO ACTION"


def test_avisos_e_data_tem_padrao_no_banco():
    for nome, padrao in (
        ("avisa_roteiro", "true"),
        ("avisa_viagem", "true"),
        ("avisa_novidades", "false"),
    ):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, Boolean)
        assert coluna.nullable is False
        assert coluna.default is None
        assert _padrao(nome) == padrao
    atualizacao = _coluna("data_atualizacao")
    assert isinstance(atualizacao.type, TIMESTAMP)
    assert atualizacao.type.timezone is True
    assert atualizacao.type.python_type is datetime
    assert atualizacao.nullable is False
    assert atualizacao.onupdate is None
    assert _padrao("data_atualizacao") == "now()"


def test_relacionamento_e_no_maximo_uma_linha_por_usuario():
    registrar_modelos()

    assert set(Notificacao.__mapper__.relationships.keys()) == {"usuario"}
    volta = Notificacao.__mapper__.relationships["usuario"]
    ida = Usuario.__mapper__.relationships["notificacao"]
    assert volta.uselist is False
    assert volta.back_populates == "notificacao"
    assert volta.mapper.class_ is Usuario
    assert ida.uselist is False
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "usuario"
    assert ida.mapper.class_ is Notificacao
    assert "delete" not in ida.cascade
