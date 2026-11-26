"""Os 3 índices de `confirmacoes` (migration 2026-11-25): o modelo, o esquema e a migration dizem a mesma coisa."""

from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from app.modelos.confirmacao import Confirmacao

_RAIZ = Path(__file__).resolve().parents[1]
_ESPERADOS = {
    "indice_confirmacoes_da_proposta": "(id_proposta)",
    "indice_confirmacoes_da_geracao": "(id_geracao)",
    "indice_confirmacoes_da_viagem_por_data": "(id_da_viagem, data_criacao DESC)",
}


def test_o_modelo_compila_os_tres_indices_como_a_migration():
    indices = {indice.name: indice for indice in Confirmacao.__table__.indexes}

    for nome, colunas in _ESPERADOS.items():
        sql = str(CreateIndex(indices[nome]).compile(dialect=postgresql.dialect()))
        assert f"CREATE INDEX {nome} ON confirmacoes {colunas}" in " ".join(sql.split()), sql
    assert "indice_confirmacoes_pendentes" in indices  # o parcial continua


def test_esquema_e_migration_declaram_os_mesmos_indices():
    esquema = (_RAIZ / "db/esquema.sql").read_text()
    migracao = (_RAIZ / "db/migracoes/2026-11-25-confirmacoes-indices.sql").read_text()
    reverter = (_RAIZ / "db/migracoes/2026-11-25-confirmacoes-indices-reverter.sql").read_text()

    for nome, colunas in _ESPERADOS.items():
        assert f"CREATE INDEX {nome}\n    ON confirmacoes {colunas}" in esquema
        assert f"CREATE INDEX IF NOT EXISTS {nome}\n    ON confirmacoes {colunas}" in migracao
        assert f"DROP INDEX IF EXISTS {nome};" in reverter
