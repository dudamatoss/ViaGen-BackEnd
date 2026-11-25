"""Etapa B3: plano composto (N operações, uma confirmação, execução atômica) e instruções de alto nível.

`ajustar_chegada`, `deslocar_a_partir_de` e `ajustar_ritmo` são expandidas pelo backend em operações
simples e validadas uma a uma, cada uma sobre o estado resultante da anterior. Tudo com fakes: sem banco
(exceto o teste de catálogo no banco isolado), sem OpenAI e sem Google.
"""

import asyncio
import json
import os
import uuid
from datetime import date, time
from decimal import Decimal
from types import SimpleNamespace

import psycopg
import pytest

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.servicos import recomendacoes
from app.ia.composto.contexto_em_memoria import aplicar_ao_contexto
from app.ia.composto.planejamento import planejar_operacoes
from app.ia.composto.tipos import ItemDeOperacao
from app.servicos.contexto_da_viagem import (
    ContextoDaViagem,
    DiaDoContexto,
    LugarDoContexto,
    ParadaDoContexto,
    PropostaDoContexto,
)
from app.ia.ferramentas import FERRAMENTAS, NOME_PROPOR
from app.modelos.confirmacao import Confirmacao
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.lugar import LugarRepository
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar_varias
from app.servicos.confirmacao_de_alteracao import (
    gravar_plano,
    operacoes_da_linha,
    operacoes_executaveis,
    plano_da_linha,
)
from app.servicos.estado_do_roteiro import estado_do_roteiro
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import (
    ITEM_VAZIO,
    _cenario,
    _item,
    _Modelo,
    _plano_de,
    _saida,
    _servico,
)
from tests.test_ia_assistente import _CONTA, _VIAGEM, _contexto, _falar


@pytest.fixture(autouse=True)
def _sem_lista():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


# ---------- apoio ----------


def _p(nome, ordem, inicio, fim, tipo="atracao", confirmado=False, cidade="Salvador"):
    lugar = (
        LugarDoContexto(
            id=uuid.uuid4(), nome_do_lugar=nome, endereco_completo=None, cidade=cidade, pais="Brasil",
            sigla_do_pais="BR", latitude=Decimal("-12.97"), longitude=Decimal("-38.5"),
        )
        if confirmado
        else None
    )
    return ParadaDoContexto(
        id=uuid.uuid4(), ordem_no_dia=ordem, nome_da_parada=nome, cidade=cidade, pais="Brasil",
        hora_de_inicio=inicio, hora_de_fim=fim, duracao_em_minutos=None, horario_visita="ainda_nao_verificado",
        comentario=None, lugar=lugar, deslocamento=None, tipo_da_parada=tipo,
    )


def _t(texto):
    hora, minuto = texto.split(":")
    return time(int(hora), int(minuto))


def _ctx(dia1, dia2=None, dias=2):
    """Contexto com o dia 1 dado e, se houver, o dia 2. Salvador/Brasil."""

    base = _contexto()
    viagem = base.viagem.model_copy(update={"quantidade_de_dias": dias, "data_de_termino": date(2026, 12, dias)})
    lista = [
        DiaDoContexto(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1), titulo_do_dia=None, paradas=dia1)
    ]
    if dia2 is not None:
        lista.append(
            DiaDoContexto(id=uuid.uuid4(), numero_do_dia=2, data_dia=date(2026, 12, 2), titulo_do_dia=None, paradas=dia2)
        )
    proposta = PropostaDoContexto(
        id=uuid.uuid4(), numero_da_proposta=1, status_exibicao="aprovado", atual=True,
        data_inicio=date(2026, 12, 1), data_de_termino=date(2026, 12, dias), quantidade_de_dias=dias,
        dias=lista, avisos=[],
    )
    return base.model_copy(update={"viagem": viagem, "proposta": proposta})


def _dia1_de_voo():
    return [
        _p("Chegada", 1, _t("08:00"), _t("09:00"), "chegada"),
        _p("Hotel Mar", 2, _t("10:00"), _t("11:00"), "hospedagem"),
        _p("Museu", 3, _t("11:00"), _t("13:00")),
        _p("Almoço", 4, _t("13:00"), _t("14:00"), "restaurante"),
        _p("Parque", 5, _t("14:30"), _t("17:00")),
        _p("Jantar", 6, _t("19:00"), _t("20:00"), "restaurante"),
    ]


def _plano(contexto, *itens, mensagem=None, resolver=lambda ref: None):
    return planejar_operacoes(contexto, [ItemDeOperacao.model_validate(_item(**i)) for i in itens], mensagem, resolver)


def _estado_final(contexto, plano):
    for operacao in plano.operacoes:
        contexto = aplicar_ao_contexto(contexto, operacao)
    return contexto


def _linhas(contexto, numero=1):
    dia = next(d for d in contexto.proposta.dias if d.numero_do_dia == numero)
    return [(p.nome_da_parada, p.hora_de_inicio.strftime("%H:%M") if p.hora_de_inicio else None,
             p.hora_de_fim.strftime("%H:%M") if p.hora_de_fim else None) for p in dia.paradas]


def _coerente(contexto):
    for dia in contexto.proposta.dias:
        marcadas = [(p.hora_de_inicio, p.hora_de_fim) for p in dia.paradas if p.hora_de_inicio and p.hora_de_fim]
        assert [i for i, _ in marcadas] == sorted(i for i, _ in marcadas)
        for (i1, f1), (i2, _f2) in zip(marcadas, marcadas[1:]):
            assert f1 <= i2


# ---------- estado em memória ----------


def test_aplicar_ao_contexto_usa_a_mesma_aplicar_da_execucao():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00")), _p("B", 2, _t("11:00"), _t("12:00"))])
    plano = _plano(contexto, dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="A"))

    depois = _estado_final(contexto, plano.plano)

    assert [(n, o) for n, o in [(p.nome_da_parada, p.ordem_no_dia) for p in depois.proposta.dias[0].paradas]] == [("B", 1)]
    assert len(contexto.proposta.dias[0].paradas) == 2  # o original não muda


def test_parada_incluida_no_plano_tem_o_id_que_a_execucao_vai_criar():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00"))])
    resultado = _plano(
        contexto,
        dict(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade="Salvador", pais="Brasil", hora_de_inicio="20:00", hora_de_fim="21:00"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="A"),
    )

    adicionar = resultado.plano.operacoes[0]
    assert adicionar.id_da_nova_parada is not None
    dias = [DiaAlvo(id=resultado.plano.operacoes[0].id_do_dia, numero_do_dia=1, data_dia=date(2026, 12, 1),
                    paradas=[ParadaAlvo(id=contexto.proposta.dias[0].paradas[0].id, id_do_dia=resultado.plano.operacoes[0].id_do_dia,
                                        ordem_no_dia=1, nome_da_parada="A", cidade="Salvador", pais="Brasil", id_lugar=None,
                                        hora_de_inicio=_t("09:00"), hora_de_fim=_t("10:00"))])]
    efeito = aplicar_varias(resultado.plano.operacoes, dias)
    assert [p.id for p in efeito.dias[0].paradas] == [adicionar.id_da_nova_parada]


# ---------- plano composto de operações simples ----------


def test_cada_operacao_e_planejada_sobre_o_estado_da_anterior():
    contexto = _ctx([_p("Mercado", 1, _t("09:00"), _t("10:00")), _p("Farol", 2, _t("11:00"), _t("12:00"))])
    # Depois de remover o Mercado, o Farol vira a ordem 1: a segunda operação o encontra pela ordem nova.
    resultado = _plano(
        contexto,
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"),
        dict(operacao="alterar_horarios", numero_do_dia=1, ordem_no_dia=1, hora_de_inicio="15:00", hora_de_fim="16:00"),
    )

    plano = resultado.plano
    assert plano.situacao == "validada" and plano.tipo_do_plano == "plano_composto"
    assert [o.tipo for o in plano.operacoes] == ["remover_atividade", "alterar_horarios"]
    assert plano.operacoes[1].nome_da_parada == "Farol"
    assert _linhas(_estado_final(contexto, plano)) == [("Farol", "15:00", "16:00")]
    # Tarefa 11 / D3: o resumo é curto e estruturado; a lista numerada "1. Retirar… 2. Mudar…" saiu do resumo
    # (cada explicação técnica continua em `operacoes[].explicacao`).
    estruturado = plano.resumo_estruturado
    # B3/A4: a retirada não repete o nome em `mudancas` (ele está em `afetadas`).
    assert estruturado is not None and estruturado.mudancas == ["Uma atividade sai do roteiro (dia 1).", "Farol passa para 15:00–16:00 (dia 1)."]
    assert [(a.nome, a.acao) for a in estruturado.afetadas] == [("Mercado", "removida"), ("Farol", "horario")]
    assert "1. " not in plano.resumo and "Saem: Mercado." in plano.resumo  # no texto do histórico a retirada leva o nome
    assert "Retirar Mercado" in plano.operacoes[0].explicacao and "Mudar o horário de Farol" in plano.operacoes[1].explicacao


def test_operacao_recusada_derruba_o_plano_inteiro_e_diz_qual_pedido_falhou():
    contexto = _ctx([_p("Mercado", 1, _t("09:00"), _t("10:00"))])

    resultado = _plano(
        contexto,
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Cinema"),
    )

    plano = resultado.plano
    assert plano.classificacao == "esclarecimento" and plano.operacoes == [] and plano.pode_executar is False
    # B8/R-5: a pergunta diz DO QUE fala: "No pedido 2 de 2 (tirar Cinema): …".
    assert plano.pergunta.startswith("No pedido 2 de 2 (tirar Cinema):")
    assert operacoes_executaveis(plano) is None


def test_limite_de_operacoes_por_plano():
    contexto = _ctx([_p(f"A{i}", i, _t(f"{8 + i}:00"), _t(f"{8 + i}:30")) for i in range(1, 11)])
    itens = [dict(operacao="remover_atividade", numero_do_dia=1, ordem_no_dia=1) for _ in range(9)]

    muitas = _plano(contexto, *itens)
    oito = _plano(contexto, *itens[:8])

    assert muitas.plano.codigo == "muitas_operacoes"
    assert oito.plano.situacao == "validada" and len(oito.plano.operacoes) == 8


def test_um_pedido_simples_continua_sendo_o_plano_de_sempre():
    contexto = _ctx([_p("Mercado", 1, _t("09:00"), _t("10:00"))])

    plano = _plano(contexto, dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")).plano

    assert plano.tipo_do_plano is None and len(plano.operacoes) == 1
    assert plano.resumo == "Retirar Mercado do dia 1."


def test_adicionar_so_com_lugar_verificado_e_o_candidato_acompanha_a_operacao():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00"))])
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Casa Azul", "g1")])[0]

    resultado = _plano(
        contexto,
        dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00"),
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="A", hora_de_inicio="09:30", hora_de_fim="10:30"),
        resolver=lambda ref: candidato if ref == "r1" else None,
    )

    assert resultado.plano.operacoes[0].nome_da_parada == "Casa Azul"
    assert resultado.candidatos == [candidato, None]


# ---------- deslocar_a_partir_de ----------


def _dia_cheio():
    return [_p("A", 1, _t("09:00"), _t("10:00")), _p("B", 2, _t("10:30"), _t("11:30")), _p("C", 3, _t("12:00"), _t("13:00")), _p("D", 4, _t("15:00"), _t("16:00"))]


def test_deslocar_empurra_em_cascata_a_partir_da_atividade_e_so_ela_e_as_seguintes():
    contexto = _ctx(_dia_cheio())

    resultado = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="B", minutos=60))

    plano = resultado.plano
    assert plano.situacao == "validada" and plano.tipo_do_plano == "deslocar_a_partir_de"
    assert [o.nome_da_parada for o in plano.operacoes] == ["D", "C", "B"]  # a última primeiro: sem sobreposição no meio
    depois = _estado_final(contexto, plano)
    assert _linhas(depois) == [("A", "09:00", "10:00"), ("B", "11:30", "12:30"), ("C", "13:00", "14:00"), ("D", "16:00", "17:00")]
    _coerente(depois)
    # D3: frase curta do que a pessoa pediu + mudanças agrupadas (3 operações viram 1 linha).
    assert plano.resumo.startswith("Você quer empurrar 60 minutos mais tarde “B” e o que vem depois no dia 1.")
    assert plano.resumo_estruturado.mudancas == ["3 atividades do dia 1 têm o horário ajustado: B, C e mais 1."]
    assert all("Horário atual" in o.explicacao for o in plano.operacoes)


def test_deslocar_para_mais_cedo_comeca_pela_primeira_e_respeita_a_anterior():
    contexto = _ctx(_dia_cheio())

    cedo = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="C", minutos=-30)).plano
    colide = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="B", minutos=-60)).plano

    assert [o.nome_da_parada for o in cedo.operacoes] == ["C", "D"]
    assert _linhas(_estado_final(contexto, cedo))[2:] == [("C", "11:30", "12:30"), ("D", "14:30", "15:30")]
    assert colide.pode_executar is False and operacoes_executaveis(colide) is None and "cruza “A”" in colide.pergunta and "Qual horário você prefere?" in colide.pergunta  # B8/R-5: diz quem cruza e onde há folga


def test_deslocar_que_passa_da_meia_noite_pergunta_e_nao_aplica():
    contexto = _ctx([_p("A", 1, _t("21:00"), _t("22:30"))])

    plano = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="A", minutos=120)).plano

    assert plano.codigo == "atividade_cruza_meia_noite" and plano.operacoes == [] and "fora do dia" in plano.pergunta


@pytest.mark.parametrize("campos,codigo", [
    (dict(minutos=None), "minutos_invalidos"),
    (dict(minutos=0), "minutos_invalidos"),
    (dict(minutos=900), "minutos_invalidos"),
    (dict(minutos=30, nome_da_parada="Cinema"), "parada_inexistente"),
    (dict(minutos=30, numero_do_dia=9), "dia_inexistente"),
])
def test_deslocar_com_pedido_incompleto_pergunta(campos, codigo):
    contexto = _ctx(_dia_cheio())
    base = dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="B")
    base.update(campos)

    plano = _plano(contexto, base).plano

    assert plano.codigo == codigo and plano.pergunta and plano.pode_executar is False


def test_deslocar_atividade_sem_horario_pergunta_o_horario():
    contexto = _ctx([_p("Livre", 1, None, None)])

    plano = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="Livre", minutos=30)).plano

    assert plano.codigo == "parada_sem_horario"


# ---------- ajustar_chegada ----------


def test_ajustar_chegada_mostra_cada_mudanca_com_o_motivo_e_nunca_apaga_escondido():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])

    # D1 (Tarefa 11): antes, o servidor passava sozinho as atividades para o dia 2. Agora pergunta; só move com o
    # consentimento da pessoa (se_nao_couber="passar_para_dia").
    pergunta = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00")).plano
    assert pergunta.codigo == "chegada_atividade_nao_cabe" and pergunta.operacoes == []
    assert pergunta.opcoes == ["Retirar do roteiro", "Passar para o dia 2", "Manter e mudar o horário de chegada"]
    resultado = _plano(
        contexto,
        dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2),
    )

    plano = resultado.plano
    assert plano.situacao == "validada" and plano.tipo_do_plano == "ajustar_chegada" and plano.pode_executar is False
    tipos = [o.tipo for o in plano.operacoes]
    assert tipos.count("transferir_entre_dias") == 3 and tipos.count("alterar_horarios") == 2
    assert all("chegada" in o.explicacao for o in plano.operacoes)  # cada mudança diz por quê
    assert "vão do dia 1 para o dia 2" in plano.resumo and "passa para o dia 2 no mesmo horário" in " ".join(o.explicacao for o in plano.operacoes)
    depois = _estado_final(contexto, plano)
    assert _linhas(depois) == [("Chegada", "15:00", "16:00"), ("Hotel Mar", "16:00", "17:00"), ("Jantar", "19:00", "20:00")]
    _coerente(depois)
    assert sorted(n for n, *_ in _linhas(depois, 2)) == ["Almoço", "Museu", "Parque", "Praia"]
    # Nada é apagado: tudo o que saiu do dia 1 está no dia 2.
    assert not [o for o in plano.operacoes if o.tipo == "remover_atividade"]
    assert operacoes_executaveis(plano) is not None


def test_ajustar_chegada_retira_so_quando_nao_cabe_em_outro_dia_e_diz_isso():
    contexto = _ctx(_dia1_de_voo(), [_p("Outro", 1, _t("11:00"), _t("13:00")), _p("Lanche", 2, _t("13:00"), _t("14:00")), _p("Passeio", 3, _t("14:30"), _t("17:00"))])

    # D1: a retirada só vem depois da escolha explícita (se_nao_couber="retirar"); o servidor não tenta mais os dias seguintes.
    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="retirar")).plano

    remover = [o for o in plano.operacoes if o.tipo == "remover_atividade"]
    assert len(remover) == 3
    assert all(
        "não cabe depois da chegada às 15:00" in o.explicacao
        and "você escolheu retirar" in o.explicacao
        and "será RETIRADA do roteiro" in o.explicacao
        for o in remover
    )
    # B3/A4: o motivo explica uma vez e sem repetir nomes; a lista de retiradas não vai mais para `impactos`.
    assert plano.resumo_estruturado.motivo == "Não cabem depois da chegada às 15:00."
    assert sorted(a.nome for a in plano.resumo_estruturado.afetadas if a.acao == "removida") == ["Almoço", "Museu", "Parque"] or len([a for a in plano.resumo_estruturado.afetadas if a.acao == "removida"]) == 3
    assert any("3 atividades saem do roteiro do dia 1" in m for m in plano.resumo_estruturado.mudancas)
    assert not any("serão retiradas" in i for i in plano.impactos)
    assert "Retirar Museu do dia 1" in " ".join(o.explicacao for o in plano.operacoes)


def test_ajustar_chegada_no_ultimo_dia_retira_com_motivo():
    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("11:00")), _p("Jantar", 2, _t("19:00"), _t("20:00"), "restaurante")], dias=1)

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="14:00")).plano

    assert [(o.tipo, o.nome_da_parada) for o in plano.operacoes if o.tipo != "definir_aeroporto_chegada"] == [("remover_atividade", "Museu")]
    assert plano.operacoes[0].tipo == "definir_aeroporto_chegada" and plano.operacoes[0].hora_do_voo == time(14, 0)  # D10: guarda a hora do voo
    assert "não cabe depois da chegada às 14:00 e não há dia seguinte; será RETIRADA do roteiro" in plano.operacoes[1].explicacao


def test_ajustar_chegada_encurta_a_atividade_que_ja_estava_em_andamento():
    contexto = _ctx([_p("Passeio", 1, _t("13:00"), _t("17:00")), _p("Jantar", 2, _t("19:00"), _t("20:00"), "restaurante")])

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="14:00", margem_minutos=30)).plano

    assert [(o.tipo, o.hora_de_inicio, o.hora_de_fim) for o in plano.operacoes if o.tipo != "definir_aeroporto_chegada"] == [("alterar_horarios", time(14, 30), time(17, 0))]
    assert "começaria antes da chegada" in plano.operacoes[1].explicacao


def test_ajustar_chegada_sem_nada_a_mudar_so_registra_a_hora_do_voo_sem_perguntar():
    """E2/P8: antes perguntava "Quer outra folga?"; agora o plano é só o registro da hora do voo (dia 1) e avisa que nada mudou."""

    contexto = _ctx([_p("Jantar", 1, _t("19:00"), _t("20:00"), "restaurante")])

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="08:00")).plano

    assert plano.codigo != "nada_a_ajustar" and plano.pergunta is None and plano.situacao == "validada"
    assert [o.tipo for o in plano.operacoes] == ["definir_aeroporto_chegada"] and plano.operacoes[0].hora_do_voo == time(8, 0)
    assert any("já começa depois da chegada" in aviso for aviso in plano.avisos)


@pytest.mark.parametrize("campos,codigo", [
    (dict(hora_de_chegada=None), "chegada_sem_horario"),
    (dict(hora_de_chegada="muito tarde"), "chegada_sem_horario"),
    (dict(hora_de_chegada="15:00", margem_minutos=999), "margem_invalida"),
    (dict(hora_de_chegada="15:00", numero_do_dia=7), "dia_inexistente"),
])
def test_ajustar_chegada_com_dado_faltando_pergunta(campos, codigo):
    base = dict(operacao="ajustar_chegada", numero_do_dia=1)
    base.update(campos)

    assert _plano(_ctx(_dia1_de_voo()), base).plano.codigo == codigo


def test_ajustar_chegada_que_empurra_para_depois_da_meia_noite_pergunta():
    contexto = _ctx([_p("Hotel", 1, _t("08:00"), _t("12:00"), "hospedagem")])

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="22:30", margem_minutos=60)).plano

    assert plano.codigo == "atividade_cruza_meia_noite"


# ---------- ajustar_ritmo ----------


def _dia_de_cinco():
    return [
        _p("Praça", 1, _t("08:00"), _t("09:00"), confirmado=True),
        _p("Museu", 2, _t("09:30"), _t("12:00"), confirmado=True),
        _p("Almoço", 3, _t("12:00"), _t("13:00"), "restaurante"),
        _p("Igreja", 4, _t("13:30"), _t("14:00")),
        _p("Forte", 5, _t("14:30"), _t("17:00"), confirmado=True),
        _p("Mirante", 6, _t("17:30"), _t("18:30")),
        _p("Jantar", 7, _t("19:00"), _t("20:00"), "restaurante"),
    ]


def test_ritmo_tranquilo_retira_as_de_menor_prioridade_e_poupa_refeicoes():
    contexto = _ctx(_dia_de_cinco())

    plano = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="tranquilo", numero_do_dia=1)).plano

    assert plano.tipo_do_plano == "ajustar_ritmo"
    # 5 atrações, limite 3: saem as 2 sem lugar confirmado (a mais curta primeiro): Igreja (30 min) e Mirante (1 h).
    assert sorted(o.nome_da_parada for o in plano.operacoes) == ["Igreja", "Mirante"]
    assert all(o.tipo == "remover_atividade" and "ritmo mais tranquilo" in o.explicacao for o in plano.operacoes)
    nomes = [n for n, *_ in _linhas(_estado_final(contexto, plano))]
    assert "Almoço" in nomes and "Jantar" in nomes and len(nomes) == 5
    assert "primeiro o que não tem local confirmado" in plano.resumo_estruturado.motivo


def test_ritmo_tranquilo_respeita_o_que_a_pessoa_pediu_para_tirar_e_completa_pelo_criterio():
    contexto = _ctx(_dia_de_cinco())

    plano = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="tranquilo", numero_do_dia=1, nomes_a_remover=["museu", "Inexistente"])).plano

    assert sorted(o.nome_da_parada for o in plano.operacoes) == ["Igreja", "Museu"]


def test_ritmo_tranquilo_sem_dia_vale_para_todos_e_o_limite_e_configuravel():
    contexto = _ctx(_dia_de_cinco(), [_p("Praia", 1, _t("09:00"), _t("11:00")), _p("Farol", 2, _t("12:00"), _t("13:00")), _p("Pelô", 3, _t("14:00"), _t("15:00"))])

    todos = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="tranquilo", maximo_por_dia=2, numero_do_dia=None)).plano
    folgado = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="tranquilo", maximo_por_dia=5, numero_do_dia=None)).plano

    assert {o.numero_do_dia for o in todos.operacoes} == {1, 2}
    assert len([o for o in todos.operacoes if o.numero_do_dia == 1]) == 3 and len([o for o in todos.operacoes if o.numero_do_dia == 2]) == 1
    assert folgado.codigo == "nada_a_ajustar"


@pytest.mark.parametrize("campos,codigo", [
    (dict(nivel=None), "ritmo_sem_nivel"),
    (dict(nivel="tranquilo", maximo_por_dia=0), "maximo_invalido"),
    (dict(nivel="tranquilo", maximo_por_dia=9), "maximo_invalido"),
    (dict(nivel="movimentado", numero_do_dia=1), "ritmo_sem_lugares"),
    (dict(nivel="movimentado", numero_do_dia=1, lugares_refs=["r1"], duracao_minutos=5), "duracao_invalida"),
    (dict(nivel="movimentado", numero_do_dia=1, lugares_refs=["x9"]), "lugar_desconhecido"),
])
def test_ritmo_com_pedido_incompleto_pergunta(campos, codigo):
    base = dict(operacao="ajustar_ritmo", numero_do_dia=1)
    base.update(campos)
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Casa Azul", "g1")])[0]

    plano = _plano(_ctx(_dia_de_cinco()), base, resolver=lambda ref: candidato if ref == "r1" else None).plano

    assert plano.codigo == codigo and plano.pode_executar is False


def test_ritmo_movimentado_so_inclui_lugares_verificados_em_horarios_livres():
    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("11:00")), _p("Jantar", 2, _t("19:00"), _t("20:00"), "restaurante")])
    achados = recomendacoes.candidatos_da_pesquisa([_resultado("Casa Azul", "g1"), _resultado("Clube Verde", "g2")])
    mapa = {"r1": achados[0], "r2": achados[1]}

    resultado = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="movimentado", numero_do_dia=1, lugares_refs=["r1", "r2"], duracao_minutos=90), resolver=mapa.get)

    plano = resultado.plano
    assert plano.situacao == "validada" and [o.tipo for o in plano.operacoes] == ["adicionar_parada", "adicionar_parada"]
    assert [o.nome_da_parada for o in plano.operacoes] == ["Casa Azul", "Clube Verde"]
    assert resultado.candidatos == [achados[0], achados[1]]
    assert [(o.hora_de_inicio, o.hora_de_fim) for o in plano.operacoes] == [(time(11, 30), time(13, 0)), (time(13, 30), time(15, 0))]
    assert all(o.id_da_nova_parada for o in plano.operacoes)
    _coerente(_estado_final(contexto, plano))
    assert all("ritmo mais movimentado" in o.explicacao for o in plano.operacoes)


def test_ritmo_movimentado_sem_horario_livre_pergunta_em_vez_de_apertar():
    cheio = [_p(f"A{i}", i, _t(f"{h}:00"), _t(f"{h + 1}:00")) for i, h in enumerate(range(9, 22), start=1)]
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Casa Azul", "g1")])[0]

    plano = _plano(_ctx(cheio), dict(operacao="ajustar_ritmo", nivel="movimentado", numero_do_dia=1, lugares_refs=["r1"]), resolver=lambda r: candidato).plano

    assert plano.codigo == "sem_horario_livre" and "Casa Azul" in plano.pergunta


def test_ritmo_movimentado_recusa_lugar_de_outra_cidade():
    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("10:00"))])
    longe = recomendacoes.candidatos_da_pesquisa([_resultado("Casa Manaus", "g1", cidade="Manaus")])[0]

    plano = _plano(contexto, dict(operacao="ajustar_ritmo", nivel="movimentado", numero_do_dia=1, lugares_refs=["r1"]), resolver=lambda r: longe).plano

    assert plano.situacao == "interpretada" and plano.codigo == "destino_extra" and plano.pode_executar is False


def test_adaptar_preferencias_nao_e_mais_oferecida_ao_modelo():
    enum = FERRAMENTAS[2]["parameters"]["properties"]["operacoes"]["items"]["properties"]["operacao"]["enum"]

    assert "adaptar_preferencias" not in enum
    assert {"ajustar_chegada", "deslocar_a_partir_de", "ajustar_ritmo"} <= set(enum)


# ---------- armazenamento e execução atômica ----------


def _plano_de_duas_operacoes():
    contexto = _ctx([_p("Mercado", 1, _t("09:00"), _t("10:00")), _p("Farol", 2, _t("11:00"), _t("12:00"))])
    return contexto, _plano(
        contexto,
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mercado", hora_de_inicio="09:30", hora_de_fim="10:30"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Farol"),
    ).plano


def test_operacoes_executaveis_exige_tipo_do_plano_limite_e_todas_validas():
    _contexto_, plano = _plano_de_duas_operacoes()

    assert len(operacoes_executaveis(plano)) == 2
    assert operacoes_executaveis(plano.model_copy(update={"tipo_do_plano": None})) is None
    assert operacoes_executaveis(plano.model_copy(update={"tipo_do_plano": "outro"})) is None
    assert operacoes_executaveis(plano.model_copy(update={"operacoes": plano.operacoes * 5})) is None  # 10 > 8
    quebrada = plano.operacoes[1].model_copy(update={"id_da_parada": None})
    assert operacoes_executaveis(plano.model_copy(update={"operacoes": [plano.operacoes[0], quebrada]})) is None


def test_gravar_plano_composto_grava_uma_linha_com_as_operacoes_em_json(monkeypatch):
    contexto, plano = _plano_de_duas_operacoes()
    gravadas = []
    canceladas = []

    async def adicionar(_self, linha):
        linha.id = uuid.uuid4()
        gravadas.append(linha)
        return linha

    async def cancelar(_self, *argumentos):
        canceladas.append(argumentos)
        return 1

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", adicionar)
    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)

    gravado = asyncio.run(gravar_plano(SimpleNamespace(), _CONTA, _VIAGEM, None, contexto, plano))

    assert len(gravadas) == 1 and len(canceladas) == 1  # uma confirmação; as pendentes antigas saem
    linha = gravadas[0]
    assert linha.tipo == "plano_composto" and linha.entidade == "dia" and linha.situacao == "pendente"
    assert linha.explicacao == plano.resumo and linha.estado == estado_do_roteiro(contexto.proposta.id, contexto.proposta.dias)
    assert [item["tipo"] for item in linha.operacoes] == ["alterar_horarios", "remover_atividade"]
    json.dumps(linha.operacoes)  # serializável
    assert gravado.pode_executar is True and gravado.id_da_confirmacao == linha.id and gravado.tipo_do_plano == "plano_composto"
    # ida e volta: o que a execução lê é o que o plano mostrou
    assert [o.model_dump() for o in operacoes_da_linha(linha)] == [{**o.model_dump(), "valida": True} for o in plano.operacoes]


def test_plano_da_linha_composta_e_da_linha_antiga():
    contexto, plano = _plano_de_duas_operacoes()
    nova = Confirmacao(
        id=uuid.uuid4(), id_do_usuario=_CONTA, id_da_viagem=_VIAGEM, id_proposta=contexto.proposta.id, situacao="pendente",
        tipo="plano_composto", entidade="dia", referencia="plano_composto:2:x", explicacao=plano.resumo, estado="e",
        operacoes=[o.model_dump(mode="json") for o in plano.operacoes],
    )
    antiga = Confirmacao(
        id=uuid.uuid4(), id_do_usuario=_CONTA, id_da_viagem=_VIAGEM, id_proposta=contexto.proposta.id, situacao="pendente",
        tipo="remover_atividade", entidade="parada", referencia="remover_atividade:1:1", explicacao="Retirar X.", estado="e", justificativa="",
        id_do_dia=uuid.uuid4(), id_da_parada=uuid.uuid4(), numero_do_dia=1, ordem_no_dia=1,
    )

    composto, simples = plano_da_linha(nova, executada=False), plano_da_linha(antiga, executada=False)

    assert composto.tipo_do_plano == "plano_composto" and len(composto.operacoes) == 2 and composto.resumo == plano.resumo
    assert simples.tipo_do_plano is None and len(simples.operacoes) == 1 and simples.resumo == "Retirar X."


def _dias_alvo(*paradas):
    dia = uuid.uuid4()
    return dia, [DiaAlvo(id=dia, numero_do_dia=1, data_dia=date(2026, 12, 1), paradas=[
        ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=i, nome_da_parada=n, cidade="Salvador", pais="Brasil",
                   id_lugar=None, hora_de_inicio=_t(a), hora_de_fim=_t(b))
        for i, (n, a, b) in enumerate(paradas, start=1)])]


def _op(tipo, dia, parada=None, **campos):
    return OperacaoPlanejada(
        referencia=f"{tipo}:1:1", tipo=tipo, entidade="parada", id_do_dia=dia, id_da_parada=parada,
        numero_do_dia=1, explicacao="x", valida=True, **campos,
    )


def test_aplicar_varias_e_tudo_ou_nada_e_cada_operacao_ve_o_resultado_da_anterior():
    dia, dias = _dias_alvo(("A", "09:00", "10:00"), ("B", "11:00", "12:00"))
    a, b = dias[0].paradas
    desloca_b = _op("alterar_horarios", dia, b.id, ordem_no_dia=2, hora_de_inicio=_t("10:00"), hora_de_fim=_t("11:00"))
    cabe_depois = _op("alterar_horarios", dia, a.id, ordem_no_dia=1, hora_de_inicio=_t("08:00"), hora_de_fim=_t("09:00"))
    efeito = aplicar_varias([desloca_b, cabe_depois], dias)
    assert [(p.nome_da_parada, p.hora_de_inicio) for p in efeito.dias[0].paradas] == [("A", _t("08:00")), ("B", _t("10:00"))]
    assert [(p.nome_da_parada, p.hora_de_inicio) for p in dias[0].paradas] == [("A", _t("09:00")), ("B", _t("11:00"))]  # entrada intacta

    # A segunda recusa (parada inexistente): a primeira, já "aplicada" em cópia, não sobrevive.
    inexistente = _op("remover_atividade", dia, uuid.uuid4())
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar_varias([desloca_b, inexistente], dias)
    assert erro.value.motivo == "parada"


def test_aplicar_varias_recusa_dia_final_sobreposto():
    dia, dias = _dias_alvo(("A", "09:00", "10:00"), ("B", "11:00", "12:00"))
    b = dias[0].paradas[1]
    sobrepoe = _op("alterar_horarios", dia, b.id, ordem_no_dia=2, hora_de_inicio=_t("09:30"), hora_de_fim=_t("10:30"))

    with pytest.raises(ExecucaoRecusada):
        aplicar_varias([sobrepoe], dias)


# ---------- execução (fakes do módulo de execução) ----------


def _mundo_composto(monkeypatch, operacoes):
    from tests.test_execucao_de_alteracao import _Mundo, _dia, _ligar, _PROPOSTA

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    mundo.linha.tipo = "plano_composto"
    mundo.linha.entidade = "dia"
    mundo.linha.operacoes = [o.model_dump(mode="json") for o in operacoes]
    mundo.linha.explicacao = "2 mudanças no roteiro. 1. A. 2. B."
    mundo.linha.estado = estado_do_roteiro(_PROPOSTA, [_dia(mundo.parada)])
    return mundo


def _operacoes_da_execucao():
    from tests.test_execucao_de_alteracao import _DIA, _PARADA

    primeira = _op("alterar_horarios", _DIA, _PARADA, ordem_no_dia=1, hora_de_inicio=_t("10:00"), hora_de_fim=_t("12:00"))
    segunda = _op("alterar_horarios", _DIA, _PARADA, ordem_no_dia=1, hora_de_inicio=_t("13:00"), hora_de_fim=_t("15:00"))
    return primeira, segunda


def _neutralizar_mapa(monkeypatch):
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

    async def sem_mapa(*_a, **_k):
        return [], None

    async def sem_medida(*_a, **_k):
        return "preservados", ""

    monkeypatch.setattr(ExecucaoDeAlteracao, "_identificar", sem_mapa)
    monkeypatch.setattr(ExecucaoDeAlteracao, "_medir", sem_medida)


def test_execucao_composta_aplica_todas_em_ordem_numa_so_transacao(monkeypatch):
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _servico as servico_de_execucao

    mundo = _mundo_composto(monkeypatch, _operacoes_da_execucao())
    _neutralizar_mapa(monkeypatch)

    resultado = asyncio.run(servico_de_execucao(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert mundo.commits == 1 and mundo.linha.situacao == "executada"
    assert (mundo.parada.hora_de_inicio, mundo.parada.hora_de_fim) == (_t("13:00"), _t("15:00"))  # a segunda sobre a primeira
    assert resultado.plano.executada is True and len(resultado.plano.operacoes) == 2
    assert resultado.plano.tipo_do_plano == "plano_composto"
    assert len(mundo.mensagens) == 1  # uma fala só para o plano inteiro


def test_execucao_composta_com_uma_operacao_ruim_nao_grava_nada_e_continua_pendente(monkeypatch):
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _DIA, _servico as servico_de_execucao

    primeira, _ = _operacoes_da_execucao()
    ruim = _op("remover_atividade", _DIA, uuid.uuid4())
    mundo = _mundo_composto(monkeypatch, [primeira, ruim])
    horario_antes = (mundo.parada.hora_de_inicio, mundo.parada.hora_de_fim)

    with pytest.raises(ExecucaoRecusada) as erro:
        asyncio.run(servico_de_execucao(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert erro.value.motivo == "parada"
    assert mundo.commits == 0 and mundo.linha.situacao == "pendente" and mundo.mensagens == []
    assert (mundo.parada.hora_de_inicio, mundo.parada.hora_de_fim) == horario_antes  # a 1ª operação não vazou
    assert mundo.excluidas == []


def test_execucao_composta_e_idempotente(monkeypatch):
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _servico as servico_de_execucao

    mundo = _mundo_composto(monkeypatch, _operacoes_da_execucao())
    _neutralizar_mapa(monkeypatch)
    servico = servico_de_execucao(mundo, calcular=None)

    asyncio.run(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))
    with pytest.raises(ExecucaoRecusada) as repetida:
        asyncio.run(servico.confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert repetida.value.motivo == "ja_executada" and mundo.commits == 1


def test_execucao_composta_com_roteiro_alterado_recusa_sem_gravar(monkeypatch):
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _servico as servico_de_execucao

    mundo = _mundo_composto(monkeypatch, _operacoes_da_execucao())
    mundo.parada.nome_da_parada = "Outro nome"

    with pytest.raises(ExecucaoRecusada) as alterado:
        asyncio.run(servico_de_execucao(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert alterado.value.motivo == "roteiro_mudou" and mundo.commits == 0 and mundo.linha.situacao == "pendente"


# ---------- cenários do assistente ----------


def _linha_capturada(monkeypatch):
    capturadas = []

    async def adicionar(_self, linha):
        linha.id = uuid.uuid4()
        capturadas.append(linha)
        return linha

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", adicionar)
    return capturadas


def test_cenario_meu_voo_chega_as_15h_no_dia_1(monkeypatch):
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    memoria = _cenario(monkeypatch, contexto)
    capturadas = _linha_capturada(monkeypatch)

    async def roteiro(executar):
        await executar(
            NOME_PROPOR,
            _plano_de(_item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2)),
        )
        return _saida("Pronto, ajustei o dia 1 e já removi o que não cabia.", "informacao_nova")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Comprei a passagem e meu voo chega às 15h no dia 1.")

    plano = resultado.plano
    assert resultado.intencao == "alteracao" and plano.pode_executar is True and plano.executada is False
    assert plano.tipo_do_plano == "ajustar_chegada" and len(plano.operacoes) == 6  # + o registro da hora do voo (D10)
    assert all(o.explicacao for o in plano.operacoes)
    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert fala.startswith("Preparei esta alteração para o seu roteiro. Você chega no dia 1 às 15:00.") and len(fala) <= 600 and fala.endswith("Nada foi aplicado ainda.")
    assert "Pronto" not in fala and "removi" not in fala
    assert len(capturadas) == 1 and capturadas[0].tipo == "ajustar_chegada" and len(capturadas[0].operacoes) == 6
    assert capturadas[0].situacao == "pendente"


def test_cenario_pedido_misto_vira_um_plano_composto_com_uma_confirmacao(monkeypatch):
    contexto = _ctx([_p("Mercado", 1, _t("09:00"), _t("10:00")), _p("Farol", 2, _t("11:00"), _t("12:00")), _p("Praça", 3, _t("13:00"), _t("14:00"))])
    memoria = _cenario(monkeypatch, contexto)
    capturadas = _linha_capturada(monkeypatch)

    async def roteiro(executar):
        await executar(
            NOME_PROPOR,
            _plano_de(
                _item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"),
                _item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Praça", hora_de_inicio="16:00", hora_de_fim="17:00"),
            ),
        )
        return _saida("ok")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Tira o mercado e joga a praça pro fim da tarde.")

    assert resultado.plano.tipo_do_plano == "plano_composto" and [o.tipo for o in resultado.plano.operacoes] == ["remover_atividade", "alterar_horarios"]
    assert len(capturadas) == 1


def test_cenario_ritmo_tranquilo_e_movimentado_com_lugares_pesquisados(monkeypatch):
    contexto = _ctx(_dia_de_cinco())
    memoria = _cenario(monkeypatch, contexto)
    _linha_capturada(monkeypatch)

    async def tranquilo(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="ajustar_ritmo", nivel="tranquilo", numero_do_dia=1)))
        return _saida("Deixei mais leve!")

    r1 = _falar(_servico(memoria, _Modelo(tranquilo)), "Quero um dia mais tranquilo.")
    assert r1.plano.tipo_do_plano == "ajustar_ritmo" and r1.plano.pode_executar is True
    assert "Deixei" not in r1.mensagem_do_assistente.texto_da_mensagem

    async def sem_lugares(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="ajustar_ritmo", nivel="movimentado", numero_do_dia=1)))
        return _saida("Posso pesquisar lugares para incluir?", "esclarecimento")

    r2 = _falar(_servico(memoria, _Modelo(sem_lugares)), "Quero um dia mais movimentado.")
    assert r2.plano.pode_executar is False and "pesquise opções" in r2.mensagem_do_assistente.texto_da_mensagem


def test_cenario_instrucao_recusada_vira_pergunta_e_cancela_a_pendente(monkeypatch):
    contexto = _ctx(_dia1_de_voo())
    memoria = _cenario(monkeypatch, contexto)
    cancelamentos = []

    async def cancelar(_self, *argumentos):
        cancelamentos.append(argumentos)
        return 1

    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="ajustar_chegada", numero_do_dia=1)))
        return _saida("Feito.")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Meu voo chega tarde.")

    assert resultado.intencao == "esclarecimento" and "A que horas você chega no dia 1?" in resultado.mensagem_do_assistente.texto_da_mensagem
    assert resultado.plano.pode_executar is False and len(cancelamentos) == 1


def test_o_modelo_so_recebe_uma_ferramenta_de_proposta_com_operacoes_em_lista():
    propor = next(f for f in FERRAMENTAS if f["name"] == NOME_PROPOR)

    assert propor["parameters"]["required"] == ["operacoes"]
    item = propor["parameters"]["properties"]["operacoes"]["items"]
    assert set(item["required"]) == set(ITEM_VAZIO)  # strict: todos os campos, nulos quando não se aplicam
    assert "id_da_parada" not in item["properties"] and "id_do_dia" not in item["properties"]


# ---------- banco isolado: catálogo da migration ----------


def test_catalogo_do_banco_isolado_tem_a_coluna_e_os_checks_da_migration():
    from tests.test_auditoria_persistencia import BANCO

    assert BANCO != "viagen"
    with psycopg.connect(dbname=BANCO, user=os.environ.get("USER", ""), host="localhost") as conexao:
        coluna = conexao.execute(
            "SELECT data_type, is_nullable FROM information_schema.columns "
            "WHERE table_name = 'confirmacoes' AND column_name = 'operacoes'"
        ).fetchone()
        checks = dict(conexao.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'confirmacoes'::regclass AND contype = 'c'"
        ).fetchall())

    assert coluna == ("jsonb", "YES")
    for tipo in ("plano_composto", "ajustar_chegada", "deslocar_a_partir_de", "ajustar_ritmo"):
        assert tipo in checks["confirmacoes_tipo"]
    assert "jsonb_array_length" in checks["confirmacoes_operacoes"] and "8" in checks["confirmacoes_operacoes"]
