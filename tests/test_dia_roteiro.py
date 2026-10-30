import uuid
from datetime import date

from sqlalchemy import CheckConstraint, Date, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.proposta import Proposta
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return DiaRoteiro.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert DiaRoteiro.__tablename__ == "dias_roteiro"
    assert list(DiaRoteiro.__table__.c.keys()) == [
        "id",
        "id_proposta",
        "numero_do_dia",
        "data_dia",
        "titulo_do_dia",
    ]


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(DiaRoteiro.__table__.primary_key.columns) == [coluna]
    assert DiaRoteiro.__table__.primary_key.name == "dias_roteiro_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_chave_estrangeira_da_proposta():
    restricoes = {
        restricao.name: restricao for restricao in DiaRoteiro.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {"dias_roteiro_id_proposta_fkey"}
    proposta = restricoes["dias_roteiro_id_proposta_fkey"]
    assert proposta.ondelete == "CASCADE"
    assert proposta.onupdate == "NO ACTION"
    assert list(proposta.elements)[0].target_fullname == "propostas.id"
    assert DiaRoteiro.__table__.indexes == set()


def test_numero_data_titulo_e_unicidade():
    assert isinstance(_coluna("id_proposta").type, UUID)
    assert _coluna("id_proposta").nullable is False
    assert _padrao("id_proposta") is None
    assert isinstance(_coluna("numero_do_dia").type, Integer)
    assert _coluna("numero_do_dia").nullable is False
    assert _padrao("numero_do_dia") is None
    assert isinstance(_coluna("data_dia").type, Date)
    assert _coluna("data_dia").type.python_type is date
    assert _coluna("data_dia").nullable is False
    assert _padrao("data_dia") is None
    assert isinstance(_coluna("titulo_do_dia").type, Text)
    assert _coluna("titulo_do_dia").nullable is True
    assert _padrao("titulo_do_dia") is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in DiaRoteiro.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks == {"dias_numero": "numero_do_dia > 0"}
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in DiaRoteiro.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {
        "indice_unico_numero_do_dia": ["id_proposta", "numero_do_dia"],
        "indice_unico_data_do_dia": ["id_proposta", "data_dia"],
    }


def test_relacionamento_com_a_proposta_e_uma_lista():
    registrar_modelos()

    assert set(DiaRoteiro.__mapper__.relationships.keys()) == {"proposta", "paradas"}
    ida = Proposta.__mapper__.relationships["dias"]
    volta = DiaRoteiro.__mapper__.relationships["proposta"]
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "proposta"
    assert ida.mapper.class_ is DiaRoteiro
    assert volta.uselist is False
    assert volta.back_populates == "dias"
    assert volta.mapper.class_ is Proposta
