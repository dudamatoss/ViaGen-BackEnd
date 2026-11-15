import uuid

from sqlalchemy import CHAR, CheckConstraint, Integer, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.destino import Destino
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Destino.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Destino.__tablename__ == "destinos"
    assert list(Destino.__table__.c.keys()) == [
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


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(Destino.__table__.primary_key.columns) == [coluna]
    assert Destino.__table__.primary_key.name == "destinos_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_chaves_estrangeiras_da_viagem_e_do_lugar():
    restricoes = {
        restricao.name: restricao for restricao in Destino.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {"destinos_id_da_viagem_fkey", "destinos_id_lugar_fkey"}
    viagem = restricoes["destinos_id_da_viagem_fkey"]
    assert viagem.ondelete == "CASCADE"
    assert viagem.onupdate == "NO ACTION"
    assert list(viagem.elements)[0].target_fullname == "viagens.id"
    lugar = restricoes["destinos_id_lugar_fkey"]
    assert lugar.ondelete == "RESTRICT"
    assert lugar.onupdate == "NO ACTION"
    assert list(lugar.elements)[0].target_fullname == "lugares.id"


def test_ordem_nome_e_unicidade():
    assert isinstance(_coluna("id_da_viagem").type, UUID)
    assert _coluna("id_da_viagem").nullable is False
    assert _padrao("id_da_viagem") is None
    assert isinstance(_coluna("ordem_do_destino").type, Integer)
    assert _coluna("ordem_do_destino").nullable is False
    assert _padrao("ordem_do_destino") is None
    assert isinstance(_coluna("nome_destino").type, Text)
    assert _coluna("nome_destino").nullable is False
    assert isinstance(_coluna("id_lugar").type, UUID)
    assert _coluna("id_lugar").nullable is True
    assert _padrao("id_lugar") is None
    assert isinstance(_coluna("pais").type, Text)
    assert _coluna("pais").nullable is True
    assert isinstance(_coluna("sigla_do_pais").type, CHAR)
    assert _coluna("sigla_do_pais").type.length == 2
    assert _coluna("sigla_do_pais").nullable is True
    assert isinstance(_coluna("cidade").type, Text)
    assert _coluna("cidade").nullable is True
    assert isinstance(_coluna("id_google_cidade").type, Text)
    assert _coluna("id_google_cidade").nullable is True
    assert isinstance(_coluna("quantidade_de_dias").type, Integer)
    assert _coluna("quantidade_de_dias").nullable is True
    for nome in ("pais", "sigla_do_pais", "cidade", "id_google_cidade", "quantidade_de_dias"):
        assert _padrao(nome) is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Destino.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["destinos_ordem"] == "ordem_do_destino > 0"
    assert "sigla_do_pais IS NULL OR sigla_do_pais ~ '^[A-Z]{2}$'" in checks["destinos_sigla"]
    assert checks["destinos_dias"] == "quantidade_de_dias IS NULL OR quantidade_de_dias > 0"
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Destino.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unico_destino_na_viagem": ["id_da_viagem", "ordem_do_destino"]}

    indices = {indice.name: indice for indice in Destino.__table__.indexes}
    assert set(indices) == {"indice_lugar_do_destino"}
    assert indices["indice_lugar_do_destino"].unique is False
    sql = str(CreateIndex(indices["indice_lugar_do_destino"]).compile(dialect=postgresql.dialect()))
    assert "id_lugar" in sql


def test_relacionamento_com_a_viagem_e_uma_lista():
    registrar_modelos()

    assert set(Destino.__mapper__.relationships.keys()) == {"viagem", "lugar", "pontos"}
    ida = Viagem.__mapper__.relationships["destinos"]
    volta = Destino.__mapper__.relationships["viagem"]
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "viagem"
    assert ida.mapper.class_ is Destino
    assert volta.uselist is False
    assert volta.back_populates == "destinos"
    assert volta.mapper.class_ is Viagem
