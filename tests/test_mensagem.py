import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.conversa import Conversa
from app.modelos.mensagem import Mensagem
from app.persistencia import registrar_modelos

QUEM = ("usuario", "assistente")


def _coluna(nome: str):
    return Mensagem.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Mensagem.__tablename__ == "mensagens"
    assert list(Mensagem.__table__.c.keys()) == [
        "id",
        "id_da_conversa",
        "ordem_da_mensagem",
        "quem_escreveu",
        "texto_da_mensagem",
        "data_envio",
        "fontes",  # Tarefa 17
        "fontes_consultadas_em",
    ]
    assert Mensagem.__table__.indexes == set()


def test_chave_primaria_e_a_conversa():
    coluna = _coluna("id")

    assert list(Mensagem.__table__.primary_key.columns) == [coluna]
    assert Mensagem.__table__.primary_key.name == "mensagens_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    assert isinstance(_coluna("id_da_conversa").type, UUID)
    assert _coluna("id_da_conversa").nullable is False
    assert _padrao("id_da_conversa") is None
    restricoes = {
        restricao.name: restricao
        for restricao in Mensagem.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"mensagens_id_da_conversa_fkey"}
    conversa = restricoes["mensagens_id_da_conversa_fkey"]
    assert list(conversa.columns.keys()) == ["id_da_conversa"]
    assert conversa.elements[0].target_fullname == "conversas.id"
    assert conversa.ondelete == "CASCADE"
    assert conversa.onupdate == "NO ACTION"


def test_ordem_remetente_texto_e_data():
    ordem = _coluna("ordem_da_mensagem")
    assert isinstance(ordem.type, Integer)
    assert ordem.nullable is False
    assert _padrao("ordem_da_mensagem") is None
    for nome in ("quem_escreveu", "texto_da_mensagem"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is False
        assert _padrao(nome) is None
    envio = _coluna("data_envio")
    assert isinstance(envio.type, TIMESTAMP)
    assert envio.type.timezone is True
    assert envio.type.python_type is datetime
    assert envio.nullable is False
    assert envio.onupdate is None
    assert _padrao("data_envio") == "now()"

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Mensagem.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["mensagens_ordem"] == "ordem_da_mensagem > 0"
    for codigo in QUEM:
        assert f"'{codigo}'" in checks["mensagens_quem"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Mensagem.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {
        "indice_unico_ordem_da_mensagem": ["id_da_conversa", "ordem_da_mensagem"]
    }


def test_relacionamento_com_a_conversa_e_uma_lista():
    registrar_modelos()

    assert set(Mensagem.__mapper__.relationships.keys()) == {"conversa", "geracoes"}
    volta = Mensagem.__mapper__.relationships["conversa"]
    ida = Conversa.__mapper__.relationships["mensagens"]
    assert volta.uselist is False
    assert volta.back_populates == "mensagens"
    assert volta.mapper.class_ is Conversa
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "conversa"
    assert ida.mapper.class_ is Mensagem
    assert "delete" not in ida.cascade
