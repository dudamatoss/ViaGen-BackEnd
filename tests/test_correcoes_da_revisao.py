"""Correções da revisão da Tarefa 9 (A1, A2, M2-M7). Só fakes: sem rede e sem banco."""

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from app.ia.contexto import LugarDoContexto
from app.ia.validacao import lugar_da_parada
from app.mapas.erros import CotaDoGoogleExcedida, GoogleMapsIndisponivel
from app.modelos.lugar import Lugar
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao
from app.servicos.identificacao_de_parada import ResultadoDaAssociacao
from tests.test_geracao_locais import _gerar, _identificar, _substitutas
from tests.test_identificacao_de_parada import _VIAGEM, _destino, _identificacao, _lugar, _parada as _parada_orm
from tests.test_ia_geracao_roteiro import (
    _Memoria,
    _configuracao,
    _contexto,
    _parada,
    _saida,
    _segunda,
)

# --- A1: chegada / hotel com nome da cidade --------------------------------------------------------


def _cidade(nome="Lisboa") -> LugarDoContexto:
    return LugarDoContexto(
        id=uuid.uuid4(),
        nome_do_lugar=nome,
        endereco_completo=None,
        cidade=nome,
        pais="Portugal",
        sigla_do_pais="PT",
        latitude=None,
        longitude=None,
    )


def _contexto_de_lisboa():
    contexto = _contexto("Lisboa")
    cidade = _cidade()
    contexto.destinos[0].lugar = cidade
    contexto.viagem.lugar_de_partida = cidade
    return contexto, cidade


@pytest.mark.parametrize(
    ("nome", "tipo"),
    [
        ("Chegada a Lisboa", "chegada"),
        ("Hotel Lisboa Plaza", "hospedagem"),
        ("Jantar no Restaurante Lisboa", "restaurante"),
        ("Deslocamento por Lisboa", "deslocamento"),
        ("Tempo livre em Lisboa", "livre"),
    ],
)
def test_parada_com_nome_da_cidade_nao_e_ligada_ao_lugar_da_cidade(nome, tipo):
    contexto, _cidade_lisboa = _contexto_de_lisboa()
    parada = _saida(
        [_parada(nome_da_parada=nome, cidade="Lisboa", pais="Portugal", tipo_da_parada=tipo), _segunda()]
    ).candidato.dias[0].paradas[0]

    assert lugar_da_parada(contexto, parada) is None


def test_candidato_legado_sem_tipo_tambem_nao_liga_ao_lugar_da_cidade():
    contexto, _cidade_lisboa = _contexto_de_lisboa()
    parada = _saida(
        [_parada(nome_da_parada="Chegada a Lisboa", cidade="Lisboa", pais="Portugal", tipo_da_parada=None), _segunda()]
    ).candidato.dias[0].paradas[0]

    assert lugar_da_parada(contexto, parada) is None


def test_geracao_grava_chegada_e_hotel_sem_id_lugar_da_cidade(monkeypatch):
    memoria = _Memoria()
    contexto, cidade = _contexto_de_lisboa()
    _identificar(monkeypatch, set())
    saida = _saida(
        [
            _parada(nome_da_parada="Chegada a Lisboa", cidade="Lisboa", pais="Portugal", tipo_da_parada="chegada"),
            _segunda(nome_da_parada="Hotel Lisboa Plaza", cidade="Lisboa", pais="Portugal", tipo_da_parada="hospedagem"),
        ]
    )
    substituir = _substitutas()

    # contexto de Lisboa: o harness usa _contexto() por padrão; troca pelo de Lisboa
    from tests.test_ia_geracao_roteiro import _ligar
    from app.ia.orquestrador import GeracaoDeRoteiroServico
    from tests.test_ia_geracao_roteiro import _CONTA, _VIAGEM as _V, _fabrica, _uso

    _p, _c, _pedir = _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(saida)

    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=substituir
    )
    resultado = asyncio.run(servico.gerar(_CONTA, _V))

    assert [p.id_lugar for p in resultado.dias[0].paradas] == [None, None]
    assert [p.id_lugar for p in memoria.paradas] == [None, None]
    assert cidade.id not in [p.id_lugar for p in memoria.paradas]


def test_associar_descarta_id_lugar_de_chegada_deslocamento_e_livre(monkeypatch):
    servico, _sessao, lugares, paradas = _identificacao(_destino())
    lugar = _lugar(codigo="ChIJ-lisboa", latitude="38.72", longitude="-9.14", cidade="Lisboa")
    lugares.buscar_por_ids.return_value = [lugar]
    chegada = _parada_orm("Chegada a Lisboa", "Lisboa", lugar=lugar.id)
    chegada.tipo_da_parada = "chegada"
    livre = _parada_orm("Tempo livre", "Lisboa", lugar=lugar.id)
    livre.tipo_da_parada = "livre"

    resultado = asyncio.run(servico.associar(_VIAGEM, [chegada, livre]))

    assert chegada.id_lugar is None and livre.id_lugar is None
    assert resultado.confirmadas == [] and resultado.nao_confirmadas == []
    assert paradas.atualizar.await_count == 2


def test_rota_e_calculo_nao_usam_ponto_de_chegada_mesmo_com_id_lugar():
    servico, *_ = _identificacao(_destino())
    lugar = _lugar(codigo="ChIJ-lisboa", latitude="38.72", longitude="-9.14", cidade="Lisboa")
    servico._lugares.buscar_por_ids.return_value = [lugar]
    chegada = _parada_orm("Chegada a Lisboa", "Lisboa", lugar=lugar.id)
    chegada.tipo_da_parada = "chegada"

    assert asyncio.run(servico.locais(_VIAGEM, [chegada])) == [None]


# --- M6: falha do mapa e do banco depois da alteração -----------------------------------------------


class _Fabrica:
    def __init__(self):
        self.sessao = AsyncMock()

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.sessao

    async def __aexit__(self, *_):
        return False


def _execucao(monkeypatch, associar):
    from app.repositorios.parada import ParadaRepository
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    nova = _parada_orm("Hotel Novo", "Lisboa")
    nova.tipo_da_parada = "hospedagem"

    async def buscar(_self, _id):
        return nova

    monkeypatch.setattr(ParadaRepository, "buscar_por_id", buscar)
    monkeypatch.setattr(IdentificacaoDeParada, "associar", associar)
    return ExecucaoDeAlteracao(_Fabrica(), _configuracao()), nova


def test_cota_do_google_na_alteracao_e_dita_e_nao_engolida(monkeypatch):
    async def associar(_self, _id, paradas, **_o):
        r = ResultadoDaAssociacao(cota_esgotada=True, falhas_do_google=1)
        r.nao_confirmadas.extend(paradas)
        return r

    execucao, nova = _execucao(monkeypatch, associar)

    nomes, motivo = asyncio.run(execucao._identificar(_VIAGEM, [nova.id]))

    assert nomes == ["Hotel Novo"]
    assert "limite de consultas ao mapa" in motivo


def test_chave_ou_google_fora_do_ar_na_alteracao_vira_motivo(monkeypatch):
    async def associar(_self, _id, _paradas, **_o):
        raise GoogleMapsIndisponivel()

    execucao, nova = _execucao(monkeypatch, associar)

    nomes, motivo = asyncio.run(execucao._identificar(_VIAGEM, [nova.id]))

    assert nomes == ["Hotel Novo"] and "mapa não respondeu" in motivo


def test_erro_de_banco_na_alteracao_e_registrado_como_erro_e_dito(monkeypatch, caplog):
    async def associar(_self, _id, _paradas, **_o):
        raise OperationalError("update", {}, Exception("caiu"))

    execucao, nova = _execucao(monkeypatch, associar)

    with caplog.at_level("ERROR"):
        nomes, motivo = asyncio.run(execucao._identificar(_VIAGEM, [nova.id]))

    assert nomes == ["Hotel Novo"] and "salvar" in motivo
    assert any(registro.levelname == "ERROR" for registro in caplog.records)


def test_bug_inesperado_nao_e_mais_engolido(monkeypatch):
    async def associar(_self, _id, _paradas, **_o):
        raise ValueError("bug")

    execucao, nova = _execucao(monkeypatch, associar)

    with pytest.raises(ValueError):
        asyncio.run(execucao._identificar(_VIAGEM, [nova.id]))


def test_cota_exceda_e_subclasse_do_erro_do_google():
    from app.mapas.erros import ErroDoGoogleMaps

    assert issubclass(CotaDoGoogleExcedida, ErroDoGoogleMaps)


