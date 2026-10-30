import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Integer, Numeric, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.schema import CreateIndex
from sqlalchemy.sql.sqltypes import Text

from app.modelos.chamada_ia import ChamadaIA
from app.modelos.geracao import Geracao
from app.persistencia import registrar_modelos

MOTIVOS = ("extrair_dados", "gerar_roteiro", "corrigir_roteiro")
RESULTADOS = ("concluida", "falhou", "recusada")


def _coluna(nome: str):
    return ChamadaIA.__table__.c[nome]


def _padrao(nome: str) -> str | None:
    clausula = _coluna(nome).server_default
    if clausula is None:
        return None
    return str(clausula.arg)


def test_tabela_e_colunas_seguem_o_esquema():
    registrar_modelos()

    assert ChamadaIA.__tablename__ == "chamadas_ia"
    assert list(ChamadaIA.__table__.c.keys()) == [
        "id",
        "id_geracao",
        "ordem_da_chamada",
        "fornecedor",
        "modelo",
        "esforco",
        "modo_de_raciocinio",
        "motivo",
        "resultado",
        "texto_enviado_para_ia",
        "texto_reusado",
        "texto_resposta",
        "custo_dolar",
        "codigo_erro",
        "data_inicio",
        "data_fim",
    ]


def test_chave_primaria_e_a_geracao():
    coluna = _coluna("id")

    assert list(ChamadaIA.__table__.primary_key.columns) == [coluna]
    assert ChamadaIA.__table__.primary_key.name == "chamadas_ia_pkey"
    assert isinstance(coluna.type, UUID)
    assert coluna.type.as_uuid is True
    assert coluna.type.python_type is uuid.UUID
    assert coluna.nullable is False
    assert _padrao("id") == "gen_random_uuid()"
    assert coluna.default is None

    assert isinstance(_coluna("id_geracao").type, UUID)
    assert _coluna("id_geracao").nullable is False
    assert _padrao("id_geracao") is None
    restricoes = {
        restricao.name: restricao
        for restricao in ChamadaIA.__table__.foreign_key_constraints
        if isinstance(restricao, ForeignKeyConstraint)
    }
    assert set(restricoes) == {"chamadas_ia_id_geracao_fkey"}
    geracao = restricoes["chamadas_ia_id_geracao_fkey"]
    assert list(geracao.columns.keys()) == ["id_geracao"]
    assert geracao.elements[0].target_fullname == "geracoes.id"
    assert geracao.ondelete == "CASCADE"
    assert geracao.onupdate == "NO ACTION"


def test_metadados_contagens_custo_e_indice():
    ordem = _coluna("ordem_da_chamada")
    assert isinstance(ordem.type, Integer)
    assert ordem.nullable is False
    assert _padrao("ordem_da_chamada") is None
    for nome, anulavel in (
        ("fornecedor", False),
        ("modelo", False),
        ("esforco", True),
        ("modo_de_raciocinio", True),
        ("motivo", False),
        ("resultado", False),
        ("codigo_erro", True),
    ):
        assert isinstance(_coluna(nome).type, Text)
        assert _coluna(nome).nullable is anulavel
        assert _padrao(nome) is None
    for nome in ("texto_enviado_para_ia", "texto_reusado", "texto_resposta"):
        coluna = _coluna(nome)
        assert isinstance(coluna.type, Integer)
        assert coluna.nullable is True
        assert _padrao(nome) is None
    custo = _coluna("custo_dolar")
    assert isinstance(custo.type, Numeric)
    assert custo.type.precision == 12
    assert custo.type.scale == 6
    assert custo.type.python_type is Decimal
    assert custo.nullable is True
    inicio = _coluna("data_inicio")
    assert isinstance(inicio.type, TIMESTAMP)
    assert inicio.type.timezone is True
    assert inicio.type.python_type is datetime
    assert inicio.nullable is False
    assert inicio.onupdate is None
    assert _padrao("data_inicio") is None
    fim = _coluna("data_fim")
    assert isinstance(fim.type, TIMESTAMP)
    assert fim.nullable is True
    assert _padrao("data_fim") is None

    checks = {
        restricao.name: str(restricao.sqltext)
        for restricao in ChamadaIA.__table__.constraints
        if isinstance(restricao, CheckConstraint)
    }
    assert checks["chamadas_ordem"] == "ordem_da_chamada > 0"
    for codigo in MOTIVOS:
        assert f"'{codigo}'" in checks["chamadas_motivo"]
    for codigo in RESULTADOS:
        assert f"'{codigo}'" in checks["chamadas_resultado"]
    assert "texto_enviado_para_ia >= 0" in checks["chamadas_texto_enviado_para_ia"]
    assert "texto_reusado >= 0" in checks["chamadas_texto_reusado"]
    assert "texto_resposta >= 0" in checks["chamadas_texto_resposta"]
    assert "custo_dolar >= 0" in checks["chamadas_custo"]
    unicos = {
        restricao.name: list(restricao.columns.keys())
        for restricao in ChamadaIA.__table__.constraints
        if isinstance(restricao, UniqueConstraint)
    }
    assert unicos == {"indice_unico_ordem_da_chamada": ["id_geracao", "ordem_da_chamada"]}

    indices = {indice.name: indice for indice in ChamadaIA.__table__.indexes}
    assert set(indices) == {"indice_chamadas_por_data_inicio"}
    sql = str(
        CreateIndex(indices["indice_chamadas_por_data_inicio"]).compile(
            dialect=postgresql.dialect()
        )
    )
    assert "data_inicio" in sql
    assert indices["indice_chamadas_por_data_inicio"].unique is False


def test_relacionamento_com_a_geracao_e_uma_lista():
    registrar_modelos()

    assert set(ChamadaIA.__mapper__.relationships.keys()) == {"geracao", "avisos"}
    volta = ChamadaIA.__mapper__.relationships["geracao"]
    ida = Geracao.__mapper__.relationships["chamadas"]
    assert volta.uselist is False
    assert volta.back_populates == "chamadas"
    assert volta.mapper.class_ is Geracao
    assert ida.uselist is True
    assert ida.passive_deletes == "all"
    assert ida.back_populates == "geracao"
    assert ida.mapper.class_ is ChamadaIA
    assert "delete" not in ida.cascade
