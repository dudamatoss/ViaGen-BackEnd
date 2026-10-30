import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, CheckConstraint, Date, Integer, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.proposta import Proposta
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos

STATUS = ("rascunho", "aprovado", "aprovado_com_ressalvas", "bloqueado")
STATUS_QUE_PODE_SER_ATUAL = ("aprovado", "aprovado_com_ressalvas")


def _coluna(nome: str):
    return Proposta.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Proposta.__tablename__ == "propostas"
    assert list(Proposta.__table__.c.keys()) == [
        "id",
        "id_da_viagem",
        "numero_da_proposta",
        "status_exibicao",
        "atual",
        "data_inicio",
        "quantidade_de_dias",
        "data_criacao",
    ]


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(Proposta.__table__.primary_key.columns) == [coluna]
    assert Proposta.__table__.primary_key.name == "propostas_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_chave_estrangeira_da_viagem():
    restricoes = {
        restricao.name: restricao for restricao in Proposta.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {"propostas_id_da_viagem_fkey"}
    viagem = restricoes["propostas_id_da_viagem_fkey"]
    assert viagem.ondelete == "CASCADE"
    assert viagem.onupdate == "NO ACTION"
    assert list(viagem.elements)[0].target_fullname == "viagens.id"


def test_campos_padroes_e_checks():
    assert isinstance(_coluna("id_da_viagem").type, UUID)
    assert _coluna("id_da_viagem").nullable is False
    assert isinstance(_coluna("numero_da_proposta").type, Integer)
    assert _coluna("numero_da_proposta").nullable is False
    assert _padrao("numero_da_proposta") is None
    assert isinstance(_coluna("status_exibicao").type, Text)
    assert _coluna("status_exibicao").nullable is False
    assert _padrao("status_exibicao") == "'rascunho'"
    assert isinstance(_coluna("atual").type, Boolean)
    assert _coluna("atual").nullable is False
    assert _padrao("atual") == "false"
    assert isinstance(_coluna("data_inicio").type, Date)
    assert _coluna("data_inicio").type.python_type is date
    assert _coluna("data_inicio").nullable is False
    assert _padrao("data_inicio") is None
    assert isinstance(_coluna("quantidade_de_dias").type, Integer)
    assert _coluna("quantidade_de_dias").nullable is False
    coluna_criacao = _coluna("data_criacao")
    assert isinstance(coluna_criacao.type, TIMESTAMP)
    assert coluna_criacao.type.timezone is True
    assert coluna_criacao.type.python_type is datetime
    assert coluna_criacao.onupdate is None
    assert _padrao("data_criacao") == "now()"

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Proposta.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["propostas_numero"] == "numero_da_proposta > 0"
    assert checks["propostas_dias"] == "quantidade_de_dias > 0"
    for codigo in STATUS:
        assert f"'{codigo}'" in checks["propostas_status"]
    assert "atual = false" in checks["propostas_atual_so_se_aprovada"]
    for codigo in STATUS_QUE_PODE_SER_ATUAL:
        assert f"'{codigo}'" in checks["propostas_atual_so_se_aprovada"]
    assert "'rascunho'" not in checks["propostas_atual_so_se_aprovada"]
    assert "'bloqueado'" not in checks["propostas_atual_so_se_aprovada"]

    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Proposta.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unico_numero_da_proposta": ["id_da_viagem", "numero_da_proposta"]}


def test_indice_parcial_permite_uma_proposta_atual_por_viagem():
    indices = {indice.name: indice for indice in Proposta.__table__.indexes}

    assert set(indices) == {"indice_uma_proposta_atual_por_viagem"}
    indice = indices["indice_uma_proposta_atual_por_viagem"]
    assert indice.unique is True
    sql = str(CreateIndex(indice).compile(dialect=postgresql.dialect()))
    assert "CREATE UNIQUE INDEX indice_uma_proposta_atual_por_viagem" in sql
    assert "id_da_viagem" in sql
    assert "WHERE atual" in sql


def test_relacionamento_com_a_viagem_e_uma_lista():
    registrar_modelos()

    assert set(Proposta.__mapper__.relationships.keys()) == {
        "viagem",
        "dias",
        "geracao",
        "avisos",
    }
    ida = Viagem.__mapper__.relationships["propostas"]
    volta = Proposta.__mapper__.relationships["viagem"]
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "viagem"
    assert ida.mapper.class_ is Proposta
    assert volta.uselist is False
    assert volta.back_populates == "propostas"
    assert volta.mapper.class_ is Viagem
