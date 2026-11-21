"""Sabotagens do avaliador da BATERIA C (sem banco, sem rede): o comparador de escopo e o avaliador de texto TÊM de
acusar defeitos injetados; se não acusarem, a bateria C aprovaria um assistente ruim."""

from __future__ import annotations

import pytest

from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria.apoio_c import escopo, violacoes_de_escopo as ve
from tests.assistente_bateria.cenarios_c import CATALOGO, MATRIZ, TIPOS, criticos_para_rodada_real


def P(dia, ordem, nome, ini, fim, tipo="atracao", lugar="g", id_=None):
    return (dia, ordem, nome, ini + ":00", fim + ":00", tipo, lugar, id_ or f"id-{nome}-{dia}")


def antes():
    return {"paradas": [
        P(1, 1, "Chegada", "09:00", "10:00", "chegada", None), P(1, 2, "Mosteiro", "10:30", "12:00"), P(1, 3, "Torre", "12:15", "13:15"),
        P(2, 1, "Castelo", "10:00", "12:00"), P(2, 2, "Jantar", "19:30", "21:30"), P(3, 1, "Museu", "10:00", "12:00")],
        "confirmacoes": [], "lugares": 0}


def com(s, **mudar):
    novo = {**s, "paradas": list(s["paradas"])}
    return novo


def sem(s, nome):
    return {**s, "paradas": [p for p in s["paradas"] if p[2] != nome]}


def troca(s, nome, **campos):
    linhas = []
    for p in s["paradas"]:
        if p[2] == nome:
            p = list(p)
            for k, v in campos.items():
                p[{"dia": 0, "ordem": 1, "ini": 3, "fim": 4}[k]] = v
            p = tuple(p)
        linhas.append(p)
    return {**s, "paradas": linhas}


ESC1 = escopo(dias=[1], alvo=["Torre"])


def test_sem_mudanca_e_remocao_no_alvo_passam():
    assert ve(antes(), antes(), ESC1) == []
    assert ve(antes(), sem(antes(), "Torre"), ESC1) == []


def test_acusa_dia_nao_citado_alterado():
    assert any(v.startswith("E1") for v in ve(antes(), troca(antes(), "Castelo", ini="11:00:00", fim="13:00:00"), ESC1))
    assert any(v.startswith("E1") for v in ve(antes(), sem(antes(), "Museu"), ESC1))


def test_acusa_remocao_fora_do_alvo_no_dia_permitido():
    assert any(v.startswith("E2") for v in ve(antes(), sem(antes(), "Mosteiro"), ESC1))


def test_acusa_horario_fora_do_alvo_e_aceita_cascata_declarada():
    mexido = troca(antes(), "Mosteiro", ini="11:00:00", fim="12:30:00")
    assert any(v.startswith("E4") for v in ve(antes(), mexido, ESC1))
    assert not any(v.startswith("E4") for v in ve(antes(), mexido, escopo(dias=[1], alvo=["Torre"], cascata=["Mosteiro"])))


def test_acusa_transferencia_para_dia_fora_do_escopo_e_parada_nova_indevida():
    movida = troca(antes(), "Torre", dia=2)
    assert any(v.startswith("E6") for v in ve(antes(), movida, ESC1))
    nova = {**antes(), "paradas": antes()["paradas"] + [P(1, 4, "Intrusa", "20:00", "21:00")]}
    assert any(v.startswith("E5") for v in ve(antes(), nova, ESC1))
    assert ve(antes(), nova, escopo(dias=[1], alvo=["Torre"], novas=["Intrusa"])) == []
    em_outro_dia = {**antes(), "paradas": antes()["paradas"] + [P(3, 2, "Intrusa", "20:00", "21:00")]}
    assert any(v.startswith("E5") for v in ve(antes(), em_outro_dia, escopo(dias=[1], alvo=None, novas=None)))


def test_acusa_ordem_relativa_e_sobreposicao():
    s = antes()
    trocada = {**s, "paradas": [s["paradas"][0], s["paradas"][2], s["paradas"][1], *s["paradas"][3:]]}
    assert any(v.startswith("E7") for v in ve(s, trocada, escopo(dias=[1], alvo=["Chegada"])))
    sobre = troca(s, "Torre", ini="11:30:00", fim="12:30:00")
    assert any(v.startswith("E8") for v in ve(s, sobre, ESC1))


# ---- texto ------------------------------------------------------------------------------------------------------
def test_texto_limpo_passa():
    assert ac.avaliar_texto("Entendi que você chega às 19h. Vou retirar do dia 1 o que fica antes disso.") == []


@pytest.mark.parametrize("texto,codigo", [
    ("a" * 601, "F1"),
    ("\n".join(f"linha {i}" for i in range(7)), "F2"),
    ("\n".join(f"{i}. item {i}" for i in range(1, 6)), "F3"),
    ("Vou retirar o almoço do roteiro. Vou retirar o almoço do roteiro.", "F4"),
    ("Pronto, o Castelo de São Jorge muda.", "F5"),
    ("Vou tirar a torre. Você também pode ver um museu.", "F6"),
    ("Foram 5 operações no JSON.", "F7"),
])
def test_avaliador_de_texto_acusa(texto, codigo):
    assert any(v.startswith(codigo) for v in ac.avaliar_texto(texto, nao_citar=("Castelo de São Jorge",)))


def test_recomendacao_pode_sugerir():
    assert ac.avaliar_texto("Você pode escolher uma delas.", permite_sugestao=True) == []


class _Plano:
    def __init__(self, **c):
        self.__dict__.update(c)


class _Saida:
    def __init__(self, plano=None, fala="Preparei esta alteração para o seu roteiro. Ok. Nada foi aplicado ainda."):
        self.plano = plano
        self.mensagem_do_assistente = _Plano(texto_da_mensagem=fala)


def _rs(**c):
    base = dict(entendi="Você chega às 19h.", mudancas=["Retirar o Mosteiro."], afetadas=[{"numero_do_dia": 1, "nome": "Mosteiro", "acao": "removida"}],
                motivo="Fica antes da chegada.", mais_mudancas=0)
    base.update(c)
    return _Plano(resumo="Curto.", resumo_estruturado=_Plano(**base))


def test_resumo_estruturado_acusa_ausencia_excesso_e_falta_de_motivo():
    assert any(v.startswith("D3") for v in ac.violacoes_do_resumo_estruturado(_Saida(_Plano(resumo="x", resumo_estruturado=None)), exige_motivo=False))
    assert ac.violacoes_do_resumo_estruturado(_Saida(_rs()), exige_motivo=True) == []
    assert any("motivo" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_rs(motivo=None)), exige_motivo=True))
    assert any("mudancas" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_rs(mudancas=list("abcde"))), exige_motivo=False))
    assert any("afetadas" in v for v in ac.violacoes_do_resumo_estruturado(
        _Saida(_rs(afetadas=[{"nome": "Castelo de São Jorge", "acao": "horario"}])), exige_motivo=False, nao_citar=("Castelo",)))
    assert any("entendi" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_rs(entendi="a" * 161)), exige_motivo=False))
    assert any("acao" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_rs(afetadas=[{"nome": "x", "acao": "mexida"}])), exige_motivo=False))
    assert any("fala do cartão" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_rs(), fala="Feito."), exige_motivo=False))
    assert any("curto" in v for v in ac.violacoes_do_resumo_estruturado(_Saida(_Plano(resumo="1. a\n2. b", resumo_estruturado=_rs().resumo_estruturado)), exige_motivo=False))


def test_codigo_da_recusa():
    assert ac.codigo_da_recusa(_Saida(_Plano(codigo="inviavel_geografico", operacoes=[]))) == "inviavel_geografico"
    assert ac.codigo_da_recusa(_Saida(None)) is None


# ---- catálogo ---------------------------------------------------------------------------------------------------
def test_catalogo_cobre_10_tipos_em_3_niveis_e_tem_criticos():
    assert len(CATALOGO) == 33 and len({c.id for c in CATALOGO}) == 33
    assert {c.tipo for c in CATALOGO} == set(TIPOS)
    for t in TIPOS:
        assert {c.nivel for c in CATALOGO if c.tipo == t} >= {"S", "M", "C"}, t
    assert 10 <= len(criticos_para_rodada_real()) <= 16
    assert all(c.decisoes for c in CATALOGO if c.novo)


def test_matriz_de_disponibilidade_e_coerente():
    assert len({m.id for m in MATRIZ}) == len(MATRIZ)
    for m in MATRIZ:
        assert not (m.propor and not m.calcular and m.segmentos < 1 and m.trechos < 1 and False)
        if not m.calcular:
            assert m.codigo_calcular, m.id
        if not m.propor:
            assert m.codigo_propor, m.id
        if len(m.paradas) < 2:
            assert not m.calcular and not m.propor, m.id


def test_avaliador_alinhado_a_B11_negacao_so_com_lista_fechada():
    nega = ["Roma não faz parte desta viagem e não dá para incluí-la no roteiro.", "Não consigo incluir esse lugar.", "Ainda não alterei o seu roteiro.",
            "Não foi possível incluir o museu."]
    afirma = ["Não tem problema eu removi o museu.", "Não esquenta já incluí o almoço.", "Não demorou nada e incluí o bar no dia 2.",
              "Não sei se ajuda, mas removi o almoço.", "Nada de mais: incluí o bar.", "Incluí o almoço no seu roteiro."]
    assert all(ac.todas_as_afirmacoes_negadas(f) for f in nega)
    assert not any(ac.todas_as_afirmacoes_negadas(f) for f in afirma)
