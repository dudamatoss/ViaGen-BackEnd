import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.aviso_roteiro import AvisoRoteiro
from app.modelos.chamada_ia import ChamadaIA
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.persistencia import registrar_modelos

CONFERENCIAS = ("formato", "coerencia_com_o_pedido", "lugar", "horario", "trajeto")
DECISOES = ("nao_mostrar", "mostrar_com_aviso")


def _coluna(nome: str):
    return AvisoRoteiro.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert AvisoRoteiro.__tablename__ == "avisos_roteiro"
    assert list(AvisoRoteiro.__table__.c.keys()) == [
        "id",
        "id_proposta",
        "id_chamada",
        "id_parada",
        "conferencia",
        "decisao",
        "problema",
        "mensagem",
        "data_criacao",
    ]


def test_chave_primaria_e_as_tres_referencias():
    coluna = _coluna("id")

    assert list(AvisoRoteiro.__table__.primary_key.columns) == [coluna]
    assert AvisoRoteiro.__table__.primary_key.name == "avisos_roteiro_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    esperadas = {
        "avisos_roteiro_id_proposta_fkey": ("id_proposta", "propostas.id", "CASCADE", False),
        "avisos_roteiro_id_chamada_fkey": ("id_chamada", "chamadas_ia.id", "SET NULL", True),
        "avisos_roteiro_id_parada_fkey": ("id_parada", "paradas.id", "CASCADE", True),
    }
    restricoes = {
        restricao.name: restricao
        for restricao in AvisoRoteiro.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == set(esperadas)
    for nome, (coluna_local, alvo, ao_apagar, anulavel) in esperadas.items():
        restricao = restricoes[nome]
        assert list(restricao.columns.keys()) == [coluna_local]
        assert restricao.elements[0].target_fullname == alvo
        assert restricao.ondelete == ao_apagar
        assert restricao.onupdate == "NO ACTION"
        assert isinstance(_coluna(coluna_local).type, UUID)
        assert _coluna(coluna_local).nullable is anulavel
        assert _padrao(coluna_local) is None


def test_textos_data_e_indices():
    for nome in ("conferencia", "decisao", "problema", "mensagem"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is False
        assert _padrao(nome) is None
    criacao = _coluna("data_criacao")
    assert isinstance(criacao.type, TIMESTAMP)
    assert criacao.type.timezone is True
    assert criacao.type.python_type is datetime
    assert criacao.nullable is False
    assert criacao.onupdate is None
    assert _padrao("data_criacao") == "now()"

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in AvisoRoteiro.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    for codigo in CONFERENCIAS:
        assert f"'{codigo}'" in checks["avisos_conferencia"]
    for codigo in DECISOES:
        assert f"'{codigo}'" in checks["avisos_decisao"]

    indices = {indice.name: indice for indice in AvisoRoteiro.__table__.indexes}
    assert set(indices) == {
        "indice_avisos_da_proposta",
        "indice_avisos_da_chamada",
        "indice_avisos_da_parada",
    }
    for nome, coluna in (
        ("indice_avisos_da_proposta", "id_proposta"),
        ("indice_avisos_da_chamada", "id_chamada"),
        ("indice_avisos_da_parada", "id_parada"),
    ):
        sql = str(CreateIndex(indices[nome]).compile(dialect=postgresql.dialect()))
        assert coluna in sql
        assert indices[nome].unique is False


def test_relacionamentos_respeitam_cascata_e_set_null():
    registrar_modelos()

    assert set(AvisoRoteiro.__mapper__.relationships.keys()) == {
        "proposta",
        "chamada",
        "parada",
    }
    proposta = AvisoRoteiro.__mapper__.relationships["proposta"]
    chamada = AvisoRoteiro.__mapper__.relationships["chamada"]
    parada = AvisoRoteiro.__mapper__.relationships["parada"]
    assert proposta.uselist is False
    assert proposta.mapper.class_ is Proposta
    assert chamada.uselist is False
    assert chamada.mapper.class_ is ChamadaIA
    assert parada.uselist is False
    assert parada.mapper.class_ is Parada
    for relacao in (proposta, chamada, parada):
        assert "delete" not in relacao.cascade

    da_proposta = Proposta.__mapper__.relationships["avisos"]
    assert da_proposta.uselist is True
    assert da_proposta.passive_deletes == "all"
    assert da_proposta.back_populates == "proposta"
    assert "delete" not in da_proposta.cascade

    da_chamada = ChamadaIA.__mapper__.relationships["avisos"]
    assert da_chamada.uselist is True
    assert da_chamada.passive_deletes is True
    assert da_chamada.back_populates == "chamada"
    assert "delete" not in da_chamada.cascade

    da_parada = Parada.__mapper__.relationships["avisos"]
    assert da_parada.uselist is True
    assert da_parada.passive_deletes == "all"
    assert da_parada.back_populates == "parada"
    assert "delete" not in da_parada.cascade
