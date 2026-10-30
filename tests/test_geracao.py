import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.modelos.proposta import Proposta
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos

ORIGENS = ("planejamento_inicial", "ajuste_do_assistente")
STATUS = ("pendente", "em_andamento", "concluida", "bloqueada", "falhou")


def _coluna(nome: str):
    return Geracao.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert Geracao.__tablename__ == "geracoes"
    assert list(Geracao.__table__.c.keys()) == [
        "id",
        "id_da_viagem",
        "origem",
        "id_mensagem",
        "status_geracao",
        "id_proposta_gerada",
        "codigo_erro",
        "data_pedido",
        "data_inicio",
        "data_fim",
    ]


def test_chave_primaria_e_as_tres_referencias():
    coluna = _coluna("id")

    assert list(Geracao.__table__.primary_key.columns) == [coluna]
    assert Geracao.__table__.primary_key.name == "geracoes_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    esperadas = {
        "geracoes_id_da_viagem_fkey": ("id_da_viagem", "viagens.id", "CASCADE", False),
        "geracoes_id_mensagem_fkey": ("id_mensagem", "mensagens.id", "SET NULL", True),
        "geracoes_id_proposta_gerada_fkey": (
            "id_proposta_gerada",
            "propostas.id",
            "SET NULL",
            True,
        ),
    }
    restricoes = {
        restricao.name: restricao
        for restricao in Geracao.__table__.foreign_key_constraints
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


def test_status_origem_datas_indices_e_proposta_unica():
    assert isinstance(_coluna("origem").type, Text)
    assert _coluna("origem").nullable is False
    assert _padrao("origem") is None
    assert isinstance(_coluna("status_geracao").type, Text)
    assert _coluna("status_geracao").nullable is False
    assert _padrao("status_geracao") == "'pendente'"
    assert isinstance(_coluna("codigo_erro").type, Text)
    assert _coluna("codigo_erro").nullable is True
    pedido = _coluna("data_pedido")
    assert isinstance(pedido.type, TIMESTAMP)
    assert pedido.type.timezone is True
    assert pedido.nullable is False
    assert pedido.onupdate is None
    assert _padrao("data_pedido") == "now()"
    for nome in ("data_inicio", "data_fim"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, TIMESTAMP)
        assert coluna.type.timezone is True
        assert coluna.type.python_type is datetime
        assert coluna.nullable is True
        assert coluna.onupdate is None
        assert _padrao(nome) is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in Geracao.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    for codigo in ORIGENS:
        assert f"'{codigo}'" in checks["geracoes_origem"]
    for codigo in STATUS:
        assert f"'{codigo}'" in checks["geracoes_status"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in Geracao.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unica_proposta_gerada": ["id_proposta_gerada"]}

    indices = {indice.name: indice for indice in Geracao.__table__.indexes}
    assert set(indices) == {
        "indice_geracoes_da_viagem_por_data",
        "indice_geracoes_em_aberto",
        "indice_mensagem_da_geracao",
    }
    por_data = str(
        CreateIndex(indices["indice_geracoes_da_viagem_por_data"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "id_da_viagem" in por_data
    assert "data_pedido DESC" in por_data
    assert indices["indice_geracoes_da_viagem_por_data"].unique is False
    aberto = str(
        CreateIndex(indices["indice_geracoes_em_aberto"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "status_geracao" in aberto
    assert "pendente" in aberto
    assert "em_andamento" in aberto
    assert indices["indice_geracoes_em_aberto"].unique is False
    mensagem = str(
        CreateIndex(indices["indice_mensagem_da_geracao"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "id_mensagem" in mensagem
    assert indices["indice_mensagem_da_geracao"].unique is False


def test_relacionamentos_respeitam_cascata_e_set_null():
    registrar_modelos()

    assert set(Geracao.__mapper__.relationships.keys()) == {
        "viagem",
        "mensagem",
        "proposta_gerada",
        "chamadas",
    }
    viagem = Geracao.__mapper__.relationships["viagem"]
    mensagem = Geracao.__mapper__.relationships["mensagem"]
    proposta = Geracao.__mapper__.relationships["proposta_gerada"]
    assert viagem.uselist is False
    assert viagem.mapper.class_ is Viagem
    assert mensagem.uselist is False
    assert mensagem.mapper.class_ is Mensagem
    assert proposta.uselist is False
    assert proposta.mapper.class_ is Proposta
    for relacao in (viagem, mensagem, proposta):
        assert "delete" not in relacao.cascade

    lista = Viagem.__mapper__.relationships["geracoes"]
    assert lista.uselist is True
    assert lista.passive_deletes == "all"
    assert lista.back_populates == "viagem"
    assert "delete" not in lista.cascade

    ajustes = Mensagem.__mapper__.relationships["geracoes"]
    assert ajustes.uselist is True
    assert ajustes.passive_deletes is True
    assert ajustes.back_populates == "mensagem"
    assert "delete" not in ajustes.cascade

    uma = Proposta.__mapper__.relationships["geracao"]
    assert uma.uselist is False
    assert uma.passive_deletes is True
    assert uma.back_populates == "proposta_gerada"
    assert "delete" not in uma.cascade
