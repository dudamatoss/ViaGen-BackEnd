import uuid
from datetime import time

from sqlalchemy import CheckConstraint, Integer, Time, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.parada import Parada
from app.persistencia import registrar_modelos

HORARIOS = (
    "ainda_nao_verificado",
    "horario_desconhecido",
    "dentro_do_horario",
    "fora_do_horario",
)


def _coluna(nome: str):
    return Parada.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Parada.__tablename__ == "paradas"
    assert list(Parada.__table__.c.keys()) == [
        "id",
        "id_do_dia",
        "ordem_no_dia",
        "id_lugar",
        "nome_da_parada",
        "cidade",
        "pais",
        "hora_de_inicio",
        "hora_de_fim",
        "horario_visita",
        "comentario",
        "tipo_da_parada",
        "atividade_principal",
        "descricao",
        "destaques",
        "dicas",
        "origem_da_hospedagem",
    ]


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(Parada.__table__.primary_key.columns) == [coluna]
    assert Parada.__table__.primary_key.name == "paradas_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_chaves_estrangeiras_do_dia_e_do_lugar():
    restricoes = {
        restricao.name: restricao for restricao in Parada.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {"paradas_id_do_dia_fkey", "paradas_id_lugar_fkey"}
    dia = restricoes["paradas_id_do_dia_fkey"]
    assert dia.ondelete == "CASCADE"
    assert dia.onupdate == "NO ACTION"
    assert list(dia.elements)[0].target_fullname == "dias_roteiro.id"
    lugar = restricoes["paradas_id_lugar_fkey"]
    assert lugar.ondelete == "RESTRICT"
    assert lugar.onupdate == "NO ACTION"
    assert list(lugar.elements)[0].target_fullname == "lugares.id"


def test_campos_ordem_horarios_e_unicidade():
    assert isinstance(_coluna("id_do_dia").type, UUID)
    assert _coluna("id_do_dia").nullable is False
    assert isinstance(_coluna("ordem_no_dia").type, Integer)
    assert _coluna("ordem_no_dia").nullable is False
    assert _padrao("ordem_no_dia") is None
    assert isinstance(_coluna("id_lugar").type, UUID)
    assert _coluna("id_lugar").nullable is True
    for nome in ("nome_da_parada", "cidade", "pais"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is False
        assert _padrao(nome) is None
    for nome in ("hora_de_inicio", "hora_de_fim"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, Time)
        assert coluna.type.timezone is False
        assert coluna.type.python_type is time
        assert coluna.nullable is True
        assert _padrao(nome) is None
    assert isinstance(_coluna("horario_visita").type, Text)
    assert _coluna("horario_visita").nullable is False
    assert _padrao("horario_visita") == "'ainda_nao_verificado'"
    assert isinstance(_coluna("comentario").type, Text)
    assert _coluna("comentario").nullable is True

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Parada.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["paradas_ordem"] == "ordem_no_dia > 0"
    for codigo in HORARIOS:
        assert f"'{codigo}'" in checks["paradas_horario"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Parada.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unico_ordem_no_dia": ["id_do_dia", "ordem_no_dia"]}

    indices = {indice.name: indice for indice in Parada.__table__.indexes}
    assert set(indices) == {"indice_lugar_da_parada"}
    assert indices["indice_lugar_da_parada"].unique is False
    sql = str(CreateIndex(indices["indice_lugar_da_parada"]).compile(dialect=postgresql.dialect()))
    assert "id_lugar" in sql


def test_relacionamento_com_o_dia_e_uma_lista():
    registrar_modelos()

    assert set(Parada.__mapper__.relationships.keys()) == {
        "dia",
        "lugar",
        "trajeto_saida",
        "trajeto_chegada",
        "avisos",
    }
    ida = DiaRoteiro.__mapper__.relationships["paradas"]
    volta = Parada.__mapper__.relationships["dia"]
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "dia"
    assert ida.mapper.class_ is Parada
    assert volta.uselist is False
    assert volta.back_populates == "paradas"
    assert volta.mapper.class_ is DiaRoteiro
