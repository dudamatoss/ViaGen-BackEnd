import uuid
from datetime import date, datetime

from sqlalchemy import CHAR, CheckConstraint, Date, Integer, Numeric
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos

FAIXAS = (
    "nao_definido",
    "ate_3000",
    "de_3000_a_5000",
    "de_5000_a_8000",
    "de_8000_a_12000",
    "acima_12000",
    "ate_1000",
    "de_1000_a_2500",
    "de_2500_a_5000",
    "de_5000_a_10000",
    "acima_10000",
    "personalizado",
)


def _coluna(nome: str):
    return Viagem.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Viagem.__tablename__ == "viagens"
    assert list(Viagem.__table__.c.keys()) == [
        "id",
        "id_do_usuario",
        "local_de_partida",
        "id_lugar_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
        "moeda",
        "atracoes",
        "observacoes",
        "link_da_imagem_de_capa",
        "resumo_do_roteiro",
        "data_criacao",
        "data_atualizacao",
        "orcamento_por_pessoa",
        "meio_de_locomocao",
        "evitar_pedagios",
        "id_lugar_aeroporto_chegada",
        "hora_de_chegada",
        "id_lugar_aeroporto_saida",
        "hora_de_saida",
        "antecedencia_da_saida_em_minutos",
    ]


def test_chave_primaria_usa_uuid_do_banco():
    coluna = _coluna("id")

    assert list(Viagem.__table__.primary_key.columns) == [coluna]
    assert Viagem.__table__.primary_key.name == "viagens_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None


def test_chaves_estrangeiras_do_dono_e_do_lugar():
    restricoes = {
        restricao.name: restricao for restricao in Viagem.__table__.foreign_key_constraints
    }

    assert set(restricoes) == {
        "viagens_id_do_usuario_fkey",
        "viagens_id_lugar_partida_fkey",
        "viagens_id_lugar_aeroporto_chegada_fkey",
        "viagens_id_lugar_aeroporto_saida_fkey",
    }
    dono = restricoes["viagens_id_do_usuario_fkey"]
    assert dono.ondelete == "CASCADE"
    assert dono.onupdate == "NO ACTION"
    assert list(dono.elements)[0].target_fullname == "usuarios.id"
    lugar = restricoes["viagens_id_lugar_partida_fkey"]
    assert lugar.ondelete == "RESTRICT"
    assert lugar.onupdate == "NO ACTION"
    assert list(lugar.elements)[0].target_fullname == "lugares.id"


def test_campos_obrigatorios_opcionais_e_padroes():
    assert isinstance(_coluna("id_do_usuario").type, UUID)
    assert _coluna("id_do_usuario").nullable is False
    assert _padrao("id_do_usuario") is None
    assert isinstance(_coluna("local_de_partida").type, Text)
    assert _coluna("local_de_partida").nullable is False
    assert isinstance(_coluna("id_lugar_partida").type, UUID)
    assert _coluna("id_lugar_partida").nullable is True
    assert isinstance(_coluna("quantidade_de_dias").type, Integer)
    assert _coluna("quantidade_de_dias").nullable is False
    assert isinstance(_coluna("quantidade_de_viajantes").type, Integer)
    assert _coluna("quantidade_de_viajantes").nullable is False
    assert isinstance(_coluna("data_de_inicio").type, Date)
    assert _coluna("data_de_inicio").type.python_type is date
    assert _coluna("data_de_inicio").nullable is False
    assert isinstance(_coluna("faixa_de_orcamento").type, Text)
    assert _coluna("faixa_de_orcamento").nullable is False
    assert isinstance(_coluna("moeda").type, CHAR)
    assert _coluna("moeda").type.length == 3
    assert _coluna("moeda").nullable is False
    assert _padrao("moeda") == "'BRL'"
    assert isinstance(_coluna("orcamento_por_pessoa").type, Numeric)
    assert _coluna("orcamento_por_pessoa").type.precision == 12
    assert _coluna("orcamento_por_pessoa").type.scale == 2
    assert _coluna("orcamento_por_pessoa").nullable is True
    assert _padrao("orcamento_por_pessoa") is None
    assert isinstance(_coluna("meio_de_locomocao").type, Text)
    assert _coluna("meio_de_locomocao").nullable is True
    assert _padrao("meio_de_locomocao") is None
    assert _coluna("evitar_pedagios").nullable is False
    assert _padrao("evitar_pedagios") == "false"
    for nome in ("atracoes", "observacoes", "link_da_imagem_de_capa", "resumo_do_roteiro"):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is True
        assert _padrao(nome) is None


def test_checks_e_indices():
    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Viagem.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["viagens_dias"] == "quantidade_de_dias > 0"
    assert checks["viagens_viajantes"] == "quantidade_de_viajantes > 0"
    for codigo in FAIXAS:
        assert f"'{codigo}'" in checks["viagens_faixa"]
    assert "orcamento_por_pessoa IS NOT NULL" in checks["viagens_orcamento"]
    assert "orcamento_por_pessoa IS NULL" in checks["viagens_orcamento"]
    assert "orcamento_por_pessoa > 0" in checks["viagens_orcamento"]
    assert "meio_de_locomocao IS NULL" in checks["viagens_meio"]
    for codigo in (
        "carro",
        "a_pe",
        "bicicleta",
        "transporte_publico",
        "aplicativo_ou_taxi",
        "moto",
        "indeciso",
    ):
        assert f"'{codigo}'" in checks["viagens_meio"]

    indices = {indice.name: indice for indice in Viagem.__table__.indexes}
    assert set(indices) == {
        "indice_viagens_do_usuario_por_data",
        "indice_lugar_de_partida",
        "indice_aeroporto_de_chegada",
        "indice_aeroporto_de_saida",
    }
    assert indices["indice_viagens_do_usuario_por_data"].unique is False
    assert indices["indice_lugar_de_partida"].unique is False
    dialeto = postgresql.dialect()
    lista = str(CreateIndex(indices["indice_viagens_do_usuario_por_data"]).compile(dialect=dialeto))
    partida = str(CreateIndex(indices["indice_lugar_de_partida"]).compile(dialect=dialeto))
    assert "id_do_usuario" in lista
    assert "data_criacao DESC" in lista
    assert "id_lugar_partida" in partida


def test_instantes_nao_se_atualizam_sozinhos():
    for nome in ("data_criacao", "data_atualizacao"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, TIMESTAMP)
        assert coluna.type.timezone is True
        assert coluna.nullable is False
        assert coluna.type.python_type is datetime
        assert coluna.onupdate is None
        assert _padrao(nome) == "now()"


def test_relacionamento_com_o_usuario_e_uma_lista():
    registrar_modelos()

    assert "viagens" in Usuario.__mapper__.relationships
    ida = Usuario.__mapper__.relationships["viagens"]
    volta = Viagem.__mapper__.relationships["usuario"]
    assert set(Viagem.__mapper__.relationships.keys()) == {
        "usuario",
        "destinos",
        "propostas",
        "lugar_partida",
        "conversa",
        "geracoes",
    }
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "usuario"
    assert ida.mapper.class_ is Viagem
    assert volta.uselist is False
    assert volta.back_populates == "viagens"
    assert volta.mapper.class_ is Usuario
