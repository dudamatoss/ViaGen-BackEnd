"""Tarefa 12 — Etapa 2, critério de aceite: pedidos COMPLETOS e válidos viram cartão com 0 perguntas (modelo simulado por pedido).

O modelo é um roteiro fixo (pesquisa quando precisa + `propor_alteracao` com o que a pessoa disse); o que se mede é a decisão do
servidor: nenhuma guarda/validação pode transformar um pedido completo numa pergunta. Dado ausente, conflito real, cidade fora da
viagem, "sim" digitado e hora do voo continuam perguntando.
"""

import json
import uuid

import pytest

from app.servicos import recomendacoes
from app.servicos.contexto_da_viagem import DestinoDoContexto
from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
from tests.test_assistente_b2 import _balada, _cenario, _item, _Modelo, _plano_de, _saida, _servico
from tests.test_assistente_b3 import _ctx, _p, _t
from tests.test_ia_assistente import _falar
from tests.test_tarefa12_hospedagem_aeroportos import (
    _hotel_do_rio,
    _lugar_do_contexto,
    _resultado_so_com_tipo_principal,
)


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _rio(nome, ordem, ini, fim, tipo="atracao"):
    parada = _p(nome, ordem, _t(ini), _t(fim), tipo, cidade="Rio de Janeiro")
    return parada.model_copy(update={"lugar": _lugar_do_contexto(nome, "-22.95", "-43.20", "Rio de Janeiro")})


def _contexto():
    base = _ctx(
        [_rio("Hotel Rio", 1, "16:00", "16:30", "hospedagem"), _rio("Cristo Redentor", 2, "17:00", "19:00"), _rio("Jantar na Lapa", 3, "20:00", "21:30", "restaurante")],
        [_rio("Jardim Botânico", 1, "09:00", "11:00"), _rio("Almoço na Colombo", 2, "12:30", "14:00", "restaurante"), _rio("Praia de Ipanema", 3, "15:00", "17:00")],
    )
    destino = DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=1, nome_destino="Rio de Janeiro", cidade="Rio de Janeiro")
    return base.model_copy(update={"destinos": [destino]})


def _pesquisar(**campos):
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    return json.dumps({c: None for c in ferramenta["parameters"]["required"]} | campos)


def _pedido(monkeypatch, mensagem, roteiro, resultados=()):
    memoria = _cenario(monkeypatch, _contexto())
    return _falar(_servico(memoria, _Modelo(roteiro), list(resultados)), mensagem)


def _sem_pergunta(resultado):
    assert resultado.plano.pode_executar is True, (resultado.plano.codigo, resultado.plano.pergunta)
    assert resultado.plano.pergunta is None and resultado.plano.opcoes == [] and resultado.plano.classificacao == "alteracao"
    assert resultado.intencao == "alteracao" and resultado.plano.resumo_estruturado is not None


def test_aceite_1_troque_meu_hotel_para_o_hotel_fasano(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="hospedagem", texto="Hotel Fasano", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_hospedagem", numero_do_dia=None, lugar_ref="b1")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "Troque meu hotel para o Hotel Fasano.", roteiro, [_hotel_do_rio("Hotel Fasano Rio de Janeiro", "Av. Vieira Souto, Ipanema, Rio de Janeiro")]))


def test_aceite_2_chego_pelo_galeao_as_15h(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="aeroporto", texto="Galeão", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_chegada", numero_do_dia=None, lugar_ref="b1", hora_de_chegada="15:00")))
        return _saida("ok", "alteracao")

    galeao = _resultado_so_com_tipo_principal("Aeroporto Internacional do Galeão", "international_airport")
    _sem_pergunta(_pedido(monkeypatch, "Chego pelo Galeão às 15h.", roteiro, [galeao]))


def test_aceite_3_inclua_x_no_dia_2_as_20h(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="museu", texto="Museu do Amanhã", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1", hora_de_inicio="20:00", hora_de_fim="21:30")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "Inclua o Museu do Amanhã no dia 2 às 20h.", roteiro, [_balada("Museu do Amanhã", "ChIJ-amanha")]))


def test_aceite_4_tire_o_jantar_do_dia_1(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Jantar na Lapa")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "Tire o jantar do dia 1.", roteiro))


def test_aceite_5_mude_o_almoco_para_as_13h(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Almoço na Colombo", hora_de_inicio="13:00", hora_de_fim="14:30")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "Mude o almoço do dia 2 para as 13h.", roteiro))


def test_aceite_6_troque_o_restaurante_a_pelo_b(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="restaurante", texto="Confeitaria Nova", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Almoço na Colombo", lugar_ref="b1")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "Troque o Almoço na Colombo pela Confeitaria Nova.", roteiro, [_balada("Confeitaria Nova", "ChIJ-nova")]))


def test_P5_hotel_com_dia_citado_nao_cai_na_pergunta_de_escopo(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="hospedagem", texto="Hotel Fasano", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_hospedagem", numero_do_dia=2, lugar_ref="b1")))
        return _saida("ok", "alteracao")

    _sem_pergunta(_pedido(monkeypatch, "No dia 2 troque meu hotel para o Hotel Fasano.", roteiro, [_hotel_do_rio("Hotel Fasano Rio de Janeiro", "Ipanema, Rio de Janeiro")]))


# ---------- o que CONTINUA perguntando (dado que só a pessoa tem, cidade fora da viagem, "sim" solto) ----------


def test_continua_a_perguntar_a_hora_do_voo_quando_ela_nao_foi_dita(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="aeroporto", texto="Galeão", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_chegada", numero_do_dia=None, lugar_ref="b1")))  # sem hora
        return _saida("A que horas é o voo?", "alteracao")

    galeao = _resultado_so_com_tipo_principal("Aeroporto Internacional do Galeão", "international_airport")
    resultado = _pedido(monkeypatch, "Chego pelo Galeão.", roteiro, [galeao])

    assert resultado.plano.pode_executar is True  # o aeroporto sai no cartão
    assert "hora_do_voo" in resultado.plano.informacoes_ausentes or "voo" in resultado.mensagem_do_assistente.texto_da_mensagem.casefold()


def test_continua_recusando_hotel_em_cidade_fora_da_viagem_com_opcoes(monkeypatch):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="hospedagem", texto="hotel", cidade="Roma"))
        return _saida("Roma não faz parte da viagem.", "esclarecimento")

    resultado = _pedido(monkeypatch, "Quero um hotel em Roma.", roteiro, [_hotel_do_rio("Hotel Y", "Rua, Rio de Janeiro")])

    assert resultado.plano.codigo == "inviavel_geografico" and resultado.plano.pode_executar is False
    assert resultado.plano.opcoes == ["Procurar em Rio de Janeiro", "Manter como está"] and resultado.plano.id_da_pergunta is not None


def test_sim_digitado_nunca_executa_nem_cria_cartao(monkeypatch):
    async def roteiro(_executar):
        from tests.test_assistente_b2 import _saida

        return _saida("Certo.", "pergunta")  # Tarefa 16 (C2): sem cartão aguardando, "sim" é conversa e vai ao modelo

    resultado = _pedido(monkeypatch, "sim", roteiro)

    assert resultado.plano.pode_executar is False and resultado.plano.executada is False
