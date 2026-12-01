"""Tarefa 16, BE-1: hospedagem sem repetição no roteiro completo e regra D2 (hotel nas duas pontas, nunca waypoint).

Tudo sem banco e com o Google mockado. Nenhuma chamada paga.
"""

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.esquemas.deslocamento import PedidoDoDia
from app.mapas.deslocamento import TrechoMedido
from app.servicos.disponibilidade_de_deslocamento import avaliar_dia
from app.servicos.hospedagem_do_dia import DiaDoPlano, planejar_dias
from app.servicos.roteiro_completo import _hospedagens
from tests.test_deslocamento import _CONTA, _PROPOSTA, _VIAGEM, _configuracao
from tests.test_deslocamento import _servico as _servico_de_deslocamento
from tests.test_tarefa12_hospedagem_aeroportos import (
    _lugar,
    _lugar_orm,
    _mapa,
    _medir_com,
    _parada,
    _parada_orm,
)


def _destinos():
    return []  # a associação a um destino tem teste próprio (test_roteiro_completo); aqui só o agrupamento


# ---------- hospedagens[] do roteiro completo ----------


def test_hotel_unico_repetido_em_todos_os_dias_vira_uma_entrada_com_os_dias():
    hotel, a = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A")
    dias = [DiaDoPlano(n, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]) for n in (1, 2, 3, 4)]
    itens = _hospedagens(dias, _mapa(hotel, a), _destinos())

    assert len(itens) == 1
    assert itens[0].dias == [1, 2, 3, 4] and itens[0].parada.numero_do_dia == 1 and itens[0].parada.nome == "Hotel"


def test_hotel_so_no_dia_1_vale_para_todos_os_dias_da_viagem():
    hotel, a = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel)])] + [DiaDoPlano(n, [_parada(1, "A", lugar=a)]) for n in (2, 3)]
    itens = _hospedagens(dias, _mapa(hotel, a), _destinos())
    assert [(i.parada.nome, i.dias) for i in itens] == [("Hotel", [1, 2, 3])]


def test_hoteis_diferentes_viram_entradas_com_periodos_distintos():
    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.80", "-43.30")
    a = _lugar("A")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1)]), DiaDoPlano(2, [_parada(1, "A", lugar=a)]),
            DiaDoPlano(3, [_parada(1, "Hotel 2", "hospedagem", h2)]), DiaDoPlano(4, [_parada(1, "A", lugar=a)])]
    itens = _hospedagens(dias, _mapa(h1, h2, a), _destinos())
    assert [(i.parada.nome, i.dias) for i in itens] == [("Hotel 1", [1, 2]), ("Hotel 2", [3, 4])]


def test_voltar_ao_hotel_antigo_depois_de_outro_e_periodo_novo():
    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.80", "-43.30")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1)]), DiaDoPlano(2, [_parada(1, "Hotel 2", "hospedagem", h2)]),
            DiaDoPlano(3, [_parada(1, "Hotel 1", "hospedagem", h1)])]
    itens = _hospedagens(dias, _mapa(h1, h2), _destinos())
    assert [(i.parada.nome, i.dias) for i in itens] == [("Hotel 1", [1]), ("Hotel 2", [2]), ("Hotel 1", [3])]


def test_nomes_parecidos_com_lugares_diferentes_nao_sao_fundidos():
    h1, h2 = _lugar("Hotel Central", "-22.97", "-43.18"), _lugar("Hotel Central II", "-22.96", "-43.17")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel Central", "hospedagem", h1)]), DiaDoPlano(2, [_parada(1, "Hotel Central", "hospedagem", h2)])]
    assert len(_hospedagens(dias, _mapa(h1, h2), _destinos())) == 2  # a chave é o lugar, nunca a similaridade do nome


def test_hotel_sem_lugar_usa_o_nome_normalizado_e_continua_aparecendo():
    dias = [DiaDoPlano(1, [_parada(1, "Hotel X", "hospedagem")]), DiaDoPlano(2, [_parada(1, "  hotel   x ", "hospedagem")]),
            DiaDoPlano(3, [_parada(1, "Hotel Y", "hospedagem")])]
    itens = _hospedagens(dias, {}, _destinos())
    assert [(i.parada.nome, i.dias, i.lugar) for i in itens] == [("Hotel X", [1, 2], None), ("Hotel Y", [3], None)]


def test_roteiro_sem_hospedagem_devolve_lista_vazia():
    a = _lugar("A")
    assert _hospedagens([DiaDoPlano(1, [_parada(1, "A", lugar=a)])], _mapa(a), _destinos()) == []


# ---------- regra D2 ----------


def test_hotel_unico_em_quatro_dias_hotel_nas_duas_pontas_em_todos():
    hotel, a, b = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A", "-22.91"), _lugar("B", "-22.92")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a), _parada(3, "B", lugar=b)])] + [
        DiaDoPlano(n, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]) for n in (2, 3, 4)
    ]
    planos = planejar_dias(dias, _mapa(hotel, a, b))
    for numero in (1, 2, 3, 4):
        plano = planos[numero]
        assert plano.origem.tipo == "hospedagem" and plano.destino.tipo == "hospedagem", numero
        assert plano.ida.id_lugar == hotel.id and plano.retorno.id_lugar == hotel.id, numero
        assert plano.ponto_da_primeira.nome == "A" and plano.ponto_da_ultima.nome == "B"


def test_aeroporto_de_chegada_e_ponta_do_dia_1_e_o_de_saida_so_no_ultimo_dia():  # T17: a chegada passou a ser ponta
    hotel, a = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A")
    galeao = _lugar("Galeão", "-22.81", "-43.25")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]), DiaDoPlano(2, [_parada(1, "A", lugar=a)])]
    planos = planejar_dias(dias, _mapa(hotel, a, galeao), galeao, galeao)
    assert planos[1].origem.tipo == "aeroporto_de_chegada" and planos[1].destino.tipo == "hospedagem"  # T17: dia 1 sai do aeroporto, passa no hotel
    assert planos[2].origem.tipo == "hospedagem" and planos[2].destino.tipo == "aeroporto_de_saida"  # P11


def test_P11_cartao_do_ultimo_dia_e_o_hotel_da_vespera_nao_o_novo_que_so_aparece_no_ultimo_dia():
    h1, h2, a, b = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.96", "-43.17"), _lugar("A", "-22.91"), _lugar("B", "-22.92")
    galeao = _lugar("Galeão", "-22.81", "-43.25")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1), _parada(2, "A", lugar=a)]), DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
            DiaDoPlano(3, [_parada(1, "Hotel 2", "hospedagem", h2), _parada(2, "A", lugar=a), _parada(3, "B", lugar=b)])]
    for aeroporto in (None, galeao):
        ultimo = planejar_dias(dias, _mapa(h1, h2, a, b, galeao), None, aeroporto)[3]
        assert ultimo.hospedagem.parada.nome_da_parada == "Hotel 1" and ultimo.origem.nome == "Hotel 1"  # cartão = rota
    assert ultimo.destino.tipo == "aeroporto_de_saida"
    sem = planejar_dias(dias, _mapa(h1, h2, a, b), None, None)[3]
    assert sem.destino.nome == "Hotel 1" and sem.fim_motivo == "retorna_a_hospedagem"


def test_P11_viagem_de_um_dia_com_aeroporto_sai_do_hotel_do_dia_e_termina_no_aeroporto():
    h, a, galeao = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A"), _lugar("Galeão", "-22.81", "-43.25")
    plano = planejar_dias([DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", h), _parada(2, "A", lugar=a)])], _mapa(h, a, galeao), None, galeao)[1]
    assert plano.origem.nome == "Hotel" and plano.destino.tipo == "aeroporto_de_saida"


def test_hotel_sem_coordenada_nao_vira_ponta_e_nada_e_inventado():
    a, b = _lugar("A"), _lugar("B", "-22.91")
    sem_local = _parada(1, "Hotel", "hospedagem")  # sem lugar
    planos = planejar_dias([DiaDoPlano(1, [sem_local, _parada(2, "A", lugar=a), _parada(3, "B", lugar=b)])], _mapa(a, b))
    plano = planos[1]
    assert plano.origem.tipo == "atividade" and plano.destino.tipo == "atividade" and plano.ida is None and plano.retorno is None
    assert plano.inicio_motivo == "comeca_na_primeira_atividade" and plano.fim_motivo == "termina_na_ultima_atividade_sem_hospedagem"


def test_dia_sem_hospedagem_confirmada_entre_dias_com_hotel_fica_so_com_atividades():
    h, a, b = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A"), _lugar("B", "-22.91")
    dias = [DiaDoPlano(1, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
            DiaDoPlano(2, [_parada(1, "Hotel", "hospedagem", h), _parada(2, "A", lugar=a)])]
    planos = planejar_dias(dias, _mapa(h, a, b))
    assert planos[1].origem.tipo == "atividade" and planos[1].ida is None  # antes do 1º hotel: nada de hotel inventado
    assert planos[1].destino.tipo == "atividade"
    assert planos[2].destino.tipo == "hospedagem"


def test_troca_no_meio_da_viagem_cada_dia_usa_o_hotel_do_seu_periodo():
    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.95", "-43.20")
    a, b = _lugar("A", "-22.91"), _lugar("B", "-22.92")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
            DiaDoPlano(3, [_parada(1, "Hotel 2", "hospedagem", h2), _parada(2, "A", lugar=a)]),
            DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    planos = planejar_dias(dias, _mapa(h1, h2, a, b))
    assert [(p.origem.nome, p.destino.nome) for p in (planos[1], planos[2])] == [("Hotel 1", "Hotel 1")] * 2
    assert (planos[3].origem.nome, planos[3].destino.nome) == ("Hotel 1", "Hotel 2")  # o dia da troca
    assert (planos[4].origem.nome, planos[4].destino.nome) == ("Hotel 2", "Hotel 2")  # último dia: hotel da véspera


def test_viagem_de_um_dia_so_usa_o_hotel_do_proprio_dia():
    h, a = _lugar("Hotel", "-22.97", "-43.18"), _lugar("A")
    plano = planejar_dias([DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", h), _parada(2, "A", lugar=a)])], _mapa(h, a))[1]
    assert plano.origem.nome == "Hotel" and plano.destino.nome == "Hotel"


# ---------- cálculo: hotel nunca é waypoint intermediário, mesma chamada ----------


def _cenario_com_hotel_no_meio():
    servico, _sessao = _servico_de_deslocamento()
    dia1, dia2 = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1), SimpleNamespace(id=uuid.uuid4(), numero_do_dia=2)
    ids = {n: uuid.uuid4() for n in ("hotel", "a", "b", "c")}
    lugares = [_lugar_orm(ids["hotel"], "-22.97", "-43.18", "Hotel"), _lugar_orm(ids["a"], "-22.91", "-43.21"),
               _lugar_orm(ids["b"], "-22.95", "-43.21"), _lugar_orm(ids["c"], "-22.90", "-43.17")]
    hotel_dia1 = _parada_orm(dia1.id, 2, ids["hotel"], "Hotel", "hospedagem")
    a = _parada_orm(dia1.id, 1, ids["a"], "A", "atracao")
    hotel_dia2 = _parada_orm(dia2.id, 2, ids["hotel"], "Hotel", "hospedagem")  # hotel repetido NO MEIO do dia 2
    b = _parada_orm(dia2.id, 1, ids["b"], "B", "atracao")
    c = _parada_orm(dia2.id, 3, ids["c"], "C", "atracao")
    por_dia = {dia1.id: [a, hotel_dia1], dia2.id: [b, hotel_dia2, c]}
    servico._dias.listar.return_value = [dia1, dia2]
    servico._dias.buscar_da_proposta.return_value = SimpleNamespace(id=dia2.id, numero_do_dia=2, data_dia=date(2026, 12, 2))
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._lugares.buscar_por_ids.return_value = lugares
    servico._viagens.buscar_do_usuario.return_value = SimpleNamespace(
        meio_de_locomocao=None, evitar_pedagios=False, id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None,
        hora_de_chegada=None, hora_de_saida=None, antecedencia_da_saida_em_minutos=None,
    )
    from unittest.mock import AsyncMock

    servico._trechos_da_hospedagem = AsyncMock()
    return servico, dia2.id, (b, hotel_dia2, c)


def test_calculo_nao_usa_a_parada_de_hospedagem_como_waypoint_e_nao_chama_o_google_a_mais(monkeypatch):
    servico, id_do_dia, (b, _hotel, c) = _cenario_com_hotel_no_meio()
    chamadas = _medir_com(monkeypatch, [TrechoMedido(6400, 1080, "ida"), TrechoMedido(2000, 600, "meio"), TrechoMedido(7100, 1200, "volta")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1  # zero chamadas a mais
    _cfg, origem, destino, intermediarios = chamadas[0][0][:4]
    assert (origem.latitude, destino.latitude) == (Decimal("-22.97"), Decimal("-22.97"))  # hotel nas duas pontas
    assert [p.latitude for p in intermediarios] == [Decimal("-22.95"), Decimal("-22.90")]  # só B e C: sem hotel no meio
    assert [t.distancia_em_metros for t in resultado.trechos] == [2000]
    assert resultado.trecho_de_ida.destino.nome == "B" and resultado.trecho_de_retorno.origem.nome == "C"
    _dia, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    assert {t.papel: t.id_parada for t in novos} == {"ida": b.id, "retorno": c.id}


def test_disponibilidade_nao_conta_a_hospedagem_como_atividade():
    servico, id_do_dia, _paradas = _cenario_com_hotel_no_meio()
    disponibilidade = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia))
    assert disponibilidade.pode_calcular and disponibilidade.trechos_possiveis == 1  # B → C; o hotel não abre trecho próprio

    so_hotel_e_uma = SimpleNamespace(id=uuid.uuid4())  # sanity do helper puro: hotel + 1 atividade, sem extras, não calcula
    paradas = [_parada_orm(so_hotel_e_uma.id, 1, None, "Hotel", "hospedagem"), _parada_orm(so_hotel_e_uma.id, 2, None, "A", "atracao")]
    resultado = avaliar_dia(so_hotel_e_uma.id, 1, paradas, {}, trechos_extras=0)
    assert resultado.disponibilidade.codigo_calcular == "dia_com_menos_de_duas_paradas"


def test_frase_do_dia_de_troca_termina_na_nova_hospedagem_e_nao_volta_a_ela():
    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.95", "-43.20")
    a, b = _lugar("A", "-22.91"), _lugar("B", "-22.92")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "Hotel 2", "hospedagem", h2), _parada(2, "B", lugar=b)]),
            DiaDoPlano(3, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    planos = planejar_dias(dias, _mapa(h1, h2, a, b))
    assert planos[1].fim_motivo == "retorna_a_hospedagem"  # mesmo hotel de ida e volta
    assert planos[2].inicio_motivo == "sai_da_hospedagem" and planos[2].fim_motivo == "termina_na_hospedagem"  # hotel novo
    assert planos[3].fim_motivo == "retorna_a_hospedagem"
