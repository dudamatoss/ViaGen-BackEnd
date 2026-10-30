import uuid
from datetime import datetime

from sqlalchemy import ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID

from app.modelos.conversa import Conversa
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos


def _coluna(nome: str):
    return Conversa.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Conversa.__tablename__ == "conversas"
    assert list(Conversa.__table__.c.keys()) == [
        "id",
        "id_da_viagem",
        "data_criacao",
        "data_atualizacao",
    ]
    assert Conversa.__table__.indexes == set()


def test_chave_primaria_e_a_viagem_unica():
    coluna = _coluna("id")

    assert list(Conversa.__table__.primary_key.columns) == [coluna]
    assert Conversa.__table__.primary_key.name == "conversas_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    assert isinstance(_coluna("id_da_viagem").type, UUID)
    assert _coluna("id_da_viagem").nullable is False
    assert _padrao("id_da_viagem") is None
    restricoes = {
        restricao.name: restricao
        for restricao in Conversa.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"conversas_id_da_viagem_fkey"}
    viagem = restricoes["conversas_id_da_viagem_fkey"]
    assert list(viagem.columns.keys()) == ["id_da_viagem"]
    assert viagem.elements[0].target_fullname == "viagens.id"
    assert viagem.ondelete == "CASCADE"
    assert viagem.onupdate == "NO ACTION"

    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Conversa.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unica_conversa_da_viagem": ["id_da_viagem"]}


def test_as_datas_nascem_no_banco_e_nao_se_atualizam_sozinhas():
    for nome in ("data_criacao", "data_atualizacao"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, TIMESTAMP)
        assert coluna.type.timezone is True
        assert coluna.type.python_type is datetime
        assert coluna.nullable is False
        assert coluna.onupdate is None
        assert _padrao(nome) == "now()"


def test_relacionamento_e_no_maximo_uma_conversa_por_viagem():
    registrar_modelos()

    assert set(Conversa.__mapper__.relationships.keys()) == {"viagem", "mensagens"}
    volta = Conversa.__mapper__.relationships["viagem"]
    ida = Viagem.__mapper__.relationships["conversa"]
    assert volta.uselist is False
    assert volta.back_populates == "conversa"
    assert volta.mapper.class_ is Viagem
    assert ida.uselist is False
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "viagem"
    assert ida.mapper.class_ is Conversa
    assert "delete" not in ida.cascade
