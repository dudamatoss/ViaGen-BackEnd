import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.sql.sqltypes import Text

from app.modelos.preferencia import Preferencia
from app.modelos.usuario import Usuario
from app.persistencia import registrar_modelos

ESTILOS = (
    "relaxante",
    "equilibrado",
    "aventureiro",
    "cultural",
    "luxo",
    "economico",
)
ACOMODACOES = ("hotel", "hostel", "apartamento", "pousada", "resort")


def _coluna(nome: str):
    return Preferencia.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Preferencia.__tablename__ == "preferencias"
    assert list(Preferencia.__table__.c.keys()) == [
        "id_do_usuario",
        "estilo_de_viagem",
        "tipo_de_acomodacao",
        "interesses",
        "destinos_que_quer_evitar",
        "data_atualizacao",
    ]


def test_chave_e_o_uuid_do_usuario_sem_geracao_propria():
    coluna = _coluna("id_do_usuario")

    assert list(Preferencia.__table__.primary_key.columns) == [coluna]
    assert Preferencia.__table__.primary_key.name == "preferencias_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id_do_usuario") is None
    assert coluna.default is None


def test_chave_estrangeira_apaga_em_cascata():
    restricoes = {
        restricao.name: restricao for restricao in Preferencia.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {"preferencias_id_do_usuario_fkey"}
    restricao = restricoes["preferencias_id_do_usuario_fkey"]
    assert restricao.ondelete == "CASCADE"
    assert restricao.onupdate == "NO ACTION"
    assert list(restricao.column_keys) == ["id_do_usuario"]
    assert list(restricao.elements)[0].column.table.name == "usuarios"
    assert list(restricao.elements)[0].column.name == "id"
    assert Preferencia.__table__.indexes == set()


def test_textos_opcionais_e_codigos_do_check():
    for nome in ("estilo_de_viagem", "tipo_de_acomodacao", "interesses", "destinos_que_quer_evitar"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is True
        assert _padrao(nome) is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Preferencia.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert set(checks) == {"preferencias_estilo", "preferencias_acomodacao"}
    for codigo in ESTILOS:
        assert f"'{codigo}'" in checks["preferencias_estilo"]
    for codigo in ACOMODACOES:
        assert f"'{codigo}'" in checks["preferencias_acomodacao"]
    assert "Relaxante" not in checks["preferencias_estilo"]
    assert "Econômico" not in checks["preferencias_acomodacao"]


def test_data_atualizacao_so_tem_padrao_de_insercao():
    coluna = _coluna("data_atualizacao")

    assert isinstance(coluna.type, TIMESTAMP)
    assert coluna.type.timezone is True
    assert coluna.nullable is False
    assert coluna.type.python_type is datetime
    assert coluna.onupdate is None
    assert _padrao("data_atualizacao") == "now()"


def test_relacionamento_e_um_par_opcional():
    registrar_modelos()

    assert set(Usuario.__mapper__.relationships.keys()) == {
        "preferencia",
        "viagens",
        "notificacao",
        "configuracao",
    }
    assert set(Preferencia.__mapper__.relationships.keys()) == {"usuario"}
    ida = Usuario.__mapper__.relationships["preferencia"]
    volta = Preferencia.__mapper__.relationships["usuario"]
    assert ida.uselist is False
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "usuario"
    assert ida.mapper.class_ is Preferencia
    assert volta.uselist is False
    assert volta.back_populates == "preferencia"
    assert volta.mapper.class_ is Usuario
