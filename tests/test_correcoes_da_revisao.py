"""Correções da revisão da Tarefa 9 (A1, A2, M2-M7). Só fakes: sem rede e sem banco."""

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from app.ia import orcamento
from app.servicos.contexto_da_viagem import LugarDoContexto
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


# --- A2: teto de tempo ------------------------------------------------------------------------------


def test_o_teto_do_post_de_geracao_e_conhecido_e_cobre_o_pior_caso():
    assert orcamento.TEMPO_MAXIMO_DO_POST_DE_GERACAO_EM_SEGUNDOS == 280.0
    assert orcamento.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS == 250.0
    # abaixo dos 300 s em que o fetch do Node corta a resposta (UND_ERR_HEADERS_TIMEOUT)
    assert orcamento.TEMPO_MAXIMO_DO_POST_DE_GERACAO_EM_SEGUNDOS < 300.0
    pior_sem_segunda = 180 + orcamento.TETO_DA_ASSOCIACAO_EM_SEGUNDOS + orcamento.MARGEM_DO_POST_EM_SEGUNDOS
    assert pior_sem_segunda <= orcamento.TEMPO_MAXIMO_DO_POST_DE_GERACAO_EM_SEGUNDOS
    assert (
        orcamento.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS + orcamento.MARGEM_DO_POST_EM_SEGUNDOS
        == orcamento.TEMPO_MAXIMO_DO_POST_DE_GERACAO_EM_SEGUNDOS
    )


def test_sem_tempo_no_orcamento_nao_ha_segunda_chamada_e_o_aviso_diz_isso(monkeypatch):
    monkeypatch.setattr("app.ia.orquestrador.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS", 100.0)  # < 60 + 60
    memoria = _Memoria()
    substituir = _substitutas()
    _identificar(monkeypatch, {"Mercado Modelo"})

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert substituir.chamadas == []
    assert resultado.geracao.status_geracao == "bloqueada"
    assert any("não deixou espaço" in aviso for aviso in resultado.avisos)
    assert [c.ordem_da_chamada for c in memoria.chamadas] == [1]  # nenhuma chamada 2 gasta


def test_com_tempo_a_segunda_chamada_acontece(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas()
    _identificar(monkeypatch, {"Mercado Modelo"})

    _gerar(monkeypatch, memoria, substituir)

    assert len(substituir.chamadas) == 1


def test_passado_o_prazo_a_associacao_nao_consulta_o_google_e_sinaliza(monkeypatch):
    servico, *_ = _identificacao(_destino())
    chamadas = []

    async def busca(*args, **kwargs):
        chamadas.append(args)
        return []

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    parada = _parada_orm("Museu", "Rio de Janeiro")
    parada.tipo_da_parada = "atracao"

    resultado = asyncio.run(servico.associar(_VIAGEM, [parada], ate=0.0))  # instante já vencido

    assert chamadas == []
    assert resultado.tempo_esgotado is True
    assert resultado.nao_confirmadas == [parada]


def test_associacao_que_estourou_o_tempo_avisa_e_nao_pede_segunda_tentativa(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas()

    async def associar(_self, _id, paradas, **_o):
        r = ResultadoDaAssociacao(tempo_esgotado=True)
        r.nao_confirmadas.extend(paradas)
        return r

    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    monkeypatch.setattr(IdentificacaoDeParada, "associar", associar)

    resultado = _gerar(monkeypatch, memoria, substituir)

    assert substituir.chamadas == []
    assert any("tempo para confirmar os locais" in aviso for aviso in resultado.avisos)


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


def test_openai_180_mais_associacao_60_pula_a_segunda_tentativa_com_aviso(monkeypatch):
    # Pior caso do padrão: 180 s de OpenAI + 60 s de associação = 240 s já gastos. 240 + 60 + 60 > 250.
    import time

    from app.ia.orquestrador import GeracaoDeRoteiroServico, _Vaga
    from tests.test_ia_geracao_roteiro import _fabrica
    from tests.test_ia_geracao_roteiro import _ligar, _saida as _s  # noqa: F401

    memoria = _Memoria()
    _ligar(monkeypatch, memoria)
    substituir = _substitutas()
    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=None, solicitar_substituicao=substituir
    )
    from app.esquemas.geracao_roteiro import GeracaoDeRoteiroSaida
    from app.esquemas.geracao import GeracaoSaida
    from datetime import datetime, timezone

    agora = datetime(2026, 11, 18, tzinfo=timezone.utc)
    vazia = GeracaoDeRoteiroSaida(
        geracao=GeracaoSaida(
            id=uuid.uuid4(), id_da_viagem=uuid.uuid4(), origem="planejamento_inicial", id_mensagem=None,
            status_geracao="concluida", id_proposta_gerada=None, codigo_erro=None,
            data_pedido=agora, data_inicio=agora, data_fim=agora,
        ),
        chamada=None, proposta=None, dias=[], texto=None, avisos=["Aviso do modelo."],
    )
    vaga = _Vaga(uuid.uuid4(), 1, 1, "atracao", "X", "C", "P", None, None)

    pulou = asyncio.run(
        servico._segunda_tentativa(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), _contexto(), vazia, [vaga], time.monotonic() - 240)
    )
    assert substituir.chamadas == []
    assert "não deixou espaço" in pulou.avisos[0] and pulou.avisos[-1] == "Aviso do modelo."

    # com 130 s gastos (250 - 60 - 60) a rodada ainda cabe
    assert 130 + 60 + 60 <= orcamento.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS
    assert 131 + 60 + 60 > orcamento.ORCAMENTO_TOTAL_DA_GERACAO_EM_SEGUNDOS
