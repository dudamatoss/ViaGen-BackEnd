import warnings

from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers

from app.modelos.trajeto import Trajeto
from app.persistencia import Base, registrar_modelos

TABELAS = {
    "usuarios",
    "preferencias",
    "notificacoes",
    "configuracoes",
    "viagens",
    "destinos",
    "pontos_destino",
    "propostas",
    "dias_roteiro",
    "paradas",
    "lugares",
    "trajetos",
    "conversas",
    "mensagens",
    "geracoes",
    "chamadas_ia",
    "avisos_roteiro",
    "confirmacoes",
    "trechos_da_hospedagem",
}


def test_os_modelos_configuram_os_mapeadores():
    registrar_modelos()

    with warnings.catch_warnings(record=True) as avisos:
        warnings.simplefilter("always", SAWarning)
        configure_mappers()

    assert [aviso.category for aviso in avisos] == []
    assert set(Base.metadata.tables) == TABELAS
    assert len(Base.registry.mappers) == 19


def test_relacionamentos_formam_pares_sem_exclusao_no_orm():
    registrar_modelos()
    configure_mappers()

    for mapeador in Base.registry.mappers:
        for relacao in mapeador.relationships:
            assert relacao.back_populates
            volta = relacao.mapper.relationships[relacao.back_populates]
            assert volta.back_populates == relacao.key
            assert volta.mapper.class_ is mapeador.class_
            assert "delete" not in relacao.cascade
            assert "delete-orphan" not in relacao.cascade


def test_passive_deletes_acompanha_o_ondelete():
    registrar_modelos()
    configure_mappers()

    conferidos = 0
    for mapeador in Base.registry.mappers:
        for relacao in mapeador.relationships:
            if not relacao.passive_deletes:
                continue
            conferidos += 1
            regras = set()
            for local, remoto in relacao.local_remote_pairs:
                coluna = remoto if remoto.foreign_keys else local
                for chave in coluna.foreign_keys:
                    regras.add(chave.ondelete)
            assert len(regras) == 1
            regra = regras.pop()
            if regra in {"CASCADE", "RESTRICT"}:
                assert relacao.passive_deletes == "all"
            else:
                assert regra == "SET NULL"
                assert relacao.passive_deletes is True

    assert conferidos == 23


def test_trajeto_distingue_a_parada_de_saida_da_de_chegada():
    registrar_modelos()
    configure_mappers()

    saida = Trajeto.__mapper__.relationships["parada_saida"]
    chegada = Trajeto.__mapper__.relationships["parada_chegada"]
    assert {coluna.name for coluna in saida.local_columns} == {"id_saida"}
    assert {coluna.name for coluna in chegada.local_columns} == {"id_chegada"}
    assert saida.back_populates == "trajeto_saida"
    assert chegada.back_populates == "trajeto_chegada"
