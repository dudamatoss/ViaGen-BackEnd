import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CHAR, CheckConstraint, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Lugar.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Lugar.__tablename__ == "lugares"
    assert list(Lugar.__table__.c.keys()) == [
        "id",
        "id_google",
        "nome_do_lugar",
        "endereco_completo",
        "cidade",
        "pais",
        "sigla_do_pais",
        "latitude",
        "longitude",
        "tipo_busca",
        "data_consulta",
    ]


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(Lugar.__table__.primary_key.columns) == [coluna]
    assert Lugar.__table__.primary_key.name == "lugares_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None
    assert Lugar.__table__.foreign_key_constraints == set()
    assert Lugar.__table__.indexes == set()


def test_id_google_e_unico_e_os_checks_limitam_coordenadas():
    assert isinstance(_coluna("id_google").type, Text)
    assert _coluna("id_google").nullable is False
    assert _coluna("id_google").unique is not True
    assert isinstance(_coluna("nome_do_lugar").type, Text)
    assert _coluna("nome_do_lugar").nullable is False
    for nome in ("endereco_completo", "cidade", "pais"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is True
        assert _padrao(nome) is None
    assert isinstance(_coluna("sigla_do_pais").type, CHAR)
    assert _coluna("sigla_do_pais").type.length == 2
    assert _coluna("sigla_do_pais").nullable is True
    for nome in ("latitude", "longitude"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, Numeric)
        assert coluna.type.precision == 9
        assert coluna.type.scale == 6
        assert coluna.type.python_type is Decimal
        assert coluna.nullable is True
    assert isinstance(_coluna("tipo_busca").type, Text)
    assert _coluna("tipo_busca").nullable is False
    assert _padrao("tipo_busca") is None
    consulta = _coluna("data_consulta")
    assert isinstance(consulta.type, TIMESTAMP)
    assert consulta.type.timezone is True
    assert consulta.type.python_type is datetime
    assert consulta.onupdate is None
    assert _padrao("data_consulta") == "now()"

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Lugar.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert "latitude >= -90" in checks["lugares_latitude"]
    assert "latitude <= 90" in checks["lugares_latitude"]
    assert "longitude >= -180" in checks["lugares_longitude"]
    assert "longitude <= 180" in checks["lugares_longitude"]
    assert "'busca_de_texto_no_google'" in checks["lugares_tipo_busca"]
    assert "'geocodificacao'" in checks["lugares_tipo_busca"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Lugar.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unico_id_google": ["id_google"]}


def test_relacionamentos_respeitam_o_restrict():
    registrar_modelos()

    assert set(Lugar.__mapper__.relationships.keys()) == {"viagens", "destinos", "paradas"}
    for nome, classe in (
        ("viagens", Viagem),
        ("destinos", Destino),
        ("paradas", Parada),
    ):
        relacao = Lugar.__mapper__.relationships[nome]
        assert relacao.uselist is True
        assert relacao.passive_deletes == "all"
        assert "delete" not in relacao.cascade
        assert relacao.mapper.class_ is classe

    partida = Viagem.__mapper__.relationships["lugar_partida"]
    destino = Destino.__mapper__.relationships["lugar"]
    parada = Parada.__mapper__.relationships["lugar"]
    assert partida.uselist is False
    assert partida.back_populates == "viagens"
    assert destino.uselist is False
    assert destino.back_populates == "destinos"
    assert parada.uselist is False
    assert parada.back_populates == "paradas"
    assert "delete" not in partida.cascade
