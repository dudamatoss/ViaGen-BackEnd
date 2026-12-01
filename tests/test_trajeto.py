import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Trajeto.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Trajeto.__tablename__ == "trajetos"
    assert list(Trajeto.__table__.c.keys()) == [
        "id",
        "id_saida",
        "id_chegada",
        "transporte",
        "distancia_em_metros",
        "tempo_em_segundos",
        "servico",
        "data_calculo",
        "assinatura",  # Tarefa 17
    ]
    assert Trajeto.__table__.indexes == set()


def test_chave_primaria_e_as_duas_paradas():
    coluna = _coluna("id")

    assert list(Trajeto.__table__.primary_key.columns) == [coluna]
    assert Trajeto.__table__.primary_key.name == "trajetos_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    restricoes = {
        restricao.name: restricao
        for restricao in Trajeto.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"trajetos_id_saida_fkey", "trajetos_id_chegada_fkey"}
    for nome, coluna_local in (
        ("trajetos_id_saida_fkey", "id_saida"),
        ("trajetos_id_chegada_fkey", "id_chegada"),
    ):
        restricao = restricoes[nome]
        assert list(restricao.columns.keys()) == [coluna_local]
        assert restricao.elements[0].target_fullname == "paradas.id"
        assert restricao.ondelete == "CASCADE"
        assert restricao.onupdate == "NO ACTION"
        assert isinstance(_coluna(coluna_local).type, UUID)
        assert _coluna(coluna_local).nullable is False
        assert _padrao(coluna_local) is None


def test_unicidade_distancia_tempo_e_servico():
    assert isinstance(_coluna("transporte").type, Text)
    assert _coluna("transporte").nullable is True
    assert _padrao("transporte") is None
    for nome in ("distancia_em_metros", "tempo_em_segundos"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, Integer)
        assert coluna.nullable is True
        assert _padrao(nome) is None
    assert isinstance(_coluna("servico").type, Text)
    assert _coluna("servico").nullable is False
    assert _padrao("servico") == "'rotas_do_google'"
    calculo = _coluna("data_calculo")
    assert isinstance(calculo.type, TIMESTAMP)
    assert calculo.type.timezone is True
    assert calculo.type.python_type is datetime
    assert calculo.nullable is True
    assert calculo.onupdate is None
    assert _padrao("data_calculo") is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Trajeto.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["trajetos_pontas_diferentes"] == "id_saida <> id_chegada"
    assert "distancia_em_metros >= 0" in checks["trajetos_distancia"]
    assert "tempo_em_segundos >= 0" in checks["trajetos_tempo"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Trajeto.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {
        "indice_unico_saida_do_trajeto": ["id_saida"],
        "indice_unico_chegada_do_trajeto": ["id_chegada"],
    }


def test_os_dois_papeis_da_parada_ficam_distintos():
    registrar_modelos()

    assert set(Trajeto.__mapper__.relationships.keys()) == {
        "parada_saida",
        "parada_chegada",
    }
    saida = Trajeto.__mapper__.relationships["parada_saida"]
    chegada = Trajeto.__mapper__.relationships["parada_chegada"]
    assert saida.uselist is False
    assert chegada.uselist is False
    assert saida.mapper.class_ is Parada
    assert chegada.mapper.class_ is Parada
    assert {coluna.name for coluna in saida.local_columns} == {"id_saida"}
    assert {coluna.name for coluna in chegada.local_columns} == {"id_chegada"}
    assert "delete" not in saida.cascade
    assert "delete" not in chegada.cascade

    ida = Parada.__mapper__.relationships["trajeto_saida"]
    volta = Parada.__mapper__.relationships["trajeto_chegada"]
    assert ida.uselist is False
    assert volta.uselist is False
    assert ida.passive_deletes == "all"
    assert volta.passive_deletes == "all"
    assert ida.back_populates == "parada_saida"
    assert volta.back_populates == "parada_chegada"
    assert ida.mapper.class_ is Trajeto
    assert volta.mapper.class_ is Trajeto
    assert "delete" not in ida.cascade
    assert "delete" not in volta.cascade
