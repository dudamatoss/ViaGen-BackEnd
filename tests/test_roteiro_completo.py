"""Tarefa 11 / B12: leitura agregada da proposta para o PDF. Sem banco, sem Google."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.erros import RecursoNaoEncontrado
from app.main import criar_aplicacao
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos
from app.rotas.planejamento import obter_servico_de_roteiro_completo
from app.servicos.roteiro_completo import RoteiroCompletoServico
from app.servicos.usuario import obter_servico_de_usuario
from app.tokens import criar_token_de_acesso
from tests.test_deslocamento import _usuarios, _configuracao

registrar_modelos()

_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_VIAGEM, _PROPOSTA = uuid.uuid4(), uuid.uuid4()
_INSTANTE = datetime(2026, 11, 6, 22, 0, tzinfo=timezone.utc)


def _servico():
    servico = RoteiroCompletoServico(AsyncMock())
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_lugares", "_destinos", "_trajetos", "_trechos"):
        setattr(servico, nome, AsyncMock())
    # E3: o roteiro lê as paradas de todos os dias numa consulta; o mock a deriva do `listar` por dia (que cada teste configura)
    async def _paradas_dos_dias(ids):
        return [p for i in ids for p in await servico._paradas.listar(i)]

    servico._paradas.listar_dos_dias.side_effect = _paradas_dos_dias
    return servico


def _mundo(servico):
    viagem = SimpleNamespace(
        id=_VIAGEM, id_do_usuario=_CONTA, local_de_partida="São Paulo", quantidade_de_viajantes=2, data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="moderado", orcamento_por_pessoa=Decimal("1500.50"), moeda="BRL", atracoes="Museus", observacoes=None,
        resumo_do_roteiro="Três dias em Lisboa.", link_da_imagem_de_capa="https://exemplo/capa.jpg",
        id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None, hora_de_chegada=None, hora_de_saida=None,
        antecedencia_da_saida_em_minutos=None,
    )
    proposta = SimpleNamespace(id=_PROPOSTA, numero_da_proposta=2, status_exibicao="exibida", atual=True, data_inicio=date(2026, 12, 1), quantidade_de_dias=2)
    destino = SimpleNamespace(ordem_do_destino=1, nome_destino="Lisboa", cidade="Lisboa", pais="Portugal", sigla_do_pais="PT", quantidade_de_dias=2, id_lugar=None)
    d1, d2 = uuid.uuid4(), uuid.uuid4()
    dias = [
        SimpleNamespace(id=d2, numero_do_dia=2, data_dia=date(2026, 12, 2), titulo_do_dia=None),
        SimpleNamespace(id=d1, numero_do_dia=1, data_dia=date(2026, 12, 1), titulo_do_dia="Belém"),
    ]
    lugar_id = uuid.uuid4()
    lugar = Lugar(id=lugar_id, id_google="ChIJ-torre", nome_do_lugar="Torre de Belém", tipo_busca="busca_de_texto_no_google",
                  endereco_completo="Av. Brasília, Lisboa", latitude=Decimal("38.691600"), longitude=Decimal("-9.216000"),
                  cidade="Lisboa", pais="Portugal", data_consulta=_INSTANTE)

    def parada(ordem, dia, nome, tipo, id_lugar=None):
        return Parada(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=ordem, id_lugar=id_lugar, nome_da_parada=nome, cidade="Lisboa", pais="Portugal",
                      hora_de_inicio=time(9 + ordem), hora_de_fim=time(10 + ordem), horario_visita="ainda_nao_verificado", tipo_da_parada=tipo,
                      descricao="Descrição", destaques=["a"], dicas=None)

    chegada = parada(1, d1, "Chegada", "chegada")
    torre = parada(3, d1, "Torre de Belém", "atracao", lugar_id)  # ordem fora de ordem na lista, de propósito
    castelo = parada(2, d1, "Castelo", "atracao")
    outro = parada(1, d2, "Passeio", "livre")
    por_dia = {d1: [torre, chegada, castelo], d2: [outro]}
    trajeto = Trajeto(id=uuid.uuid4(), id_saida=castelo.id, id_chegada=torre.id, transporte="carro", distancia_em_metros=4200, tempo_em_segundos=780, servico="rotas_do_google")

    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._propostas.buscar_da_viagem.return_value = proposta
    servico._destinos.listar.return_value = [destino]
    servico._dias.listar.return_value = dias
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._lugares.buscar_por_ids.return_value = [lugar]
    servico._trajetos.listar_por_saidas.return_value = [trajeto]
    servico._trechos.listar_dos_dias.return_value = []
    return SimpleNamespace(chegada=chegada, torre=torre, castelo=castelo, trajeto=trajeto, lugar=lugar)


def test_devolve_tudo_numa_resposta_ordenado_e_com_lugar_e_trajeto():
    servico = _servico()
    m = _mundo(servico)

    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    assert [d.numero_do_dia for d in roteiro.dias] == [1, 2]  # dias ordenados
    assert [p.nome_da_parada for p in roteiro.dias[0].paradas] == ["Chegada", "Castelo", "Torre de Belém"]  # paradas ordenadas
    assert roteiro.numero_da_proposta == 2 and roteiro.atual is True and roteiro.viagem.resumo_do_roteiro == "Três dias em Lisboa."
    assert roteiro.viagem.orcamento_por_pessoa == Decimal("1500.50") and roteiro.destinos[0].sigla_do_pais == "PT"
    torre = roteiro.dias[0].paradas[2]
    assert torre.lugar.id_google == "ChIJ-torre" and torre.lugar.endereco_completo == "Av. Brasília, Lisboa"
    assert torre.lugar.latitude == Decimal("38.691600") and torre.lugar.longitude == Decimal("-9.216")
    assert roteiro.dias[0].paradas[0].lugar is None  # chegada: sem lugar
    castelo = roteiro.dias[0].paradas[1]
    assert castelo.deslocamento.id_chegada == m.torre.id and castelo.deslocamento.distancia_em_metros == 4200 and castelo.deslocamento.transporte == "carro"
    assert torre.deslocamento is None
    assert torre.destaques == ["a"] and torre.dicas is None and torre.tipo_da_parada == "atracao"


def test_nao_vaza_dono_nem_capa_e_o_json_so_tem_o_contrato():
    servico = _servico()
    _mundo(servico)
    corpo = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA)).para_json()

    texto = str(corpo)
    assert "id_do_usuario" not in texto and "capa" not in texto and "data_consulta" not in texto and "tipo_busca" not in texto
    assert set(corpo["viagem"]) == {"local_de_partida", "quantidade_de_viajantes", "data_de_inicio", "faixa_de_orcamento", "orcamento_por_pessoa", "moeda", "atracoes", "observacoes", "resumo_do_roteiro", "aeroporto_de_chegada", "aeroporto_de_saida"}
    assert set(corpo["dias"][0]["paradas"][2]["lugar"]) == {"id", "id_google", "nome_do_lugar", "endereco_completo", "latitude", "longitude", "cidade", "pais"}


def test_viagem_ou_proposta_alheia_e_404_sem_ler_o_resto():
    servico = _servico()
    _mundo(servico)
    servico._viagens.buscar_do_usuario.return_value = None
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.buscar(uuid.uuid4(), _VIAGEM, _PROPOSTA))
    servico._dias.listar.assert_not_called()

    servico._viagens.buscar_do_usuario.return_value = SimpleNamespace(id=_VIAGEM)
    servico._propostas.buscar_da_viagem.return_value = None  # proposta de outra viagem
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.buscar(_CONTA, _VIAGEM, uuid.uuid4()))
    servico._paradas.listar.assert_not_called()


def test_nao_chama_o_google_nem_grava(monkeypatch):
    servico = _servico()
    _mundo(servico)

    async def proibido(*_a, **_k):
        raise AssertionError("não deve chamar o Google")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)
    asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))
    servico._sessao.commit.assert_not_called()


def test_dia_sem_paradas_e_proposta_vazia_funcionam():
    servico = _servico()
    _mundo(servico)
    servico._dias.listar.return_value = []
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))
    assert roteiro.dias == []
    servico._trajetos.listar_por_saidas.assert_not_called()


def test_endpoint_exige_token_e_devolve_200(monkeypatch):
    async def conexao_proibida(**_p):
        raise AssertionError("sem banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    servico = _servico()
    _mundo(servico)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_roteiro_completo] = lambda: servico
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    caminho = f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/roteiro-completo"

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        assert cliente.get(caminho).status_code == 401
        cliente.headers["Authorization"] = f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"
        ok = cliente.get(caminho)
        servico._viagens.buscar_do_usuario.return_value = None
        alheio = cliente.get(caminho)

    assert ok.status_code == 200
    corpo = ok.json()
    assert corpo["dias"][0]["paradas"][2]["lugar"]["id_google"] == "ChIJ-torre"
    assert corpo["dias"][0]["paradas"][1]["deslocamento"]["tempo_em_segundos"] == 780
    assert alheio.status_code == 404 and alheio.json()["codigo"] == "nao_encontrado"
