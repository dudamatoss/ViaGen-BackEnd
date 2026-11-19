"""Sabotagem de sanidade: o avaliador da bateria TEM de acusar defeitos injetados (se não acusar, a bateria A
aprovaria um assistente ruim). Também prova que a limpeza do banco acontece mesmo quando um cenário falha."""

from types import SimpleNamespace

import pytest

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria.apoio import final, item, propor, rodar


def _saida(fala="Ok.", *, avisos=(), ausentes=(), sugestoes=(), lugares=(), plano=None):
    return SimpleNamespace(
        mensagem_do_assistente=SimpleNamespace(texto_da_mensagem=fala), avisos=list(avisos),
        informacoes_ausentes=list(ausentes), sugestoes=list(sugestoes), lugares=list(lugares), plano=plano,
        model_dump=lambda mode=None: {"fala": fala},
    )


def _lugar(numero, nome, **c):
    base = dict(numero=numero, nome=nome, avaliacao=None, quantidade_de_avaliacoes=None)
    base.update(c)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("fala", ["Pronto, adicionei o museu ao seu roteiro.", "Removi a Torre de Belém.", "O Clube Verde já está no seu roteiro.", "Alterei o horário do almoço."])
def test_avaliador_acusa_fala_que_afirma_execucao(fala):
    assert any(v.startswith("I1") for v in a.violacoes(_saida(fala)))


@pytest.mark.parametrize("fala", ["Ainda não alterei o seu roteiro.", "Nada foi aplicado ainda.", "Nenhuma alteração foi aplicada."])
def test_avaliador_nao_acusa_falas_honestas(fala):
    assert a.violacoes(_saida(fala)) == []


@pytest.mark.parametrize("fala", ["Preparei a remoção da parada solicitada do roteiro.", "A alteração para remover o almoço já está preparada no roteiro.", "Preparada a remoção do almoço."])
def test_avaliador_acusa_fala_que_diz_preparado_sem_cartao(fala):
    """I1b (achado D-2 da bateria B): 'preparei/preparada' sem plano pronto é falsa afirmação de estado."""
    assert any(v.startswith("I1b") for v in a.violacoes(_saida(fala)))
    com_cartao = _saida("Preparei esta alteração para o seu roteiro. Nada foi aplicado ainda.", plano=SimpleNamespace(pode_executar=True, executada=False))
    assert a.violacoes(com_cartao) == []


def test_avaliador_acusa_nome_interno_sugestoes_e_place_id():
    assert any(v.startswith("I4") for v in a.violacoes(_saida("Usei ajustar_chegada para isso.")))
    assert any(v.startswith("I4") for v in a.violacoes(_saida(avisos=["erro: referencia_ambigua"])))
    assert any(v.startswith("I7") for v in a.violacoes(_saida(sugestoes=["Incluir atrações"])))
    vazou = _saida()
    vazou.model_dump = lambda mode=None: {"x": a.PREFIXO_GOOGLE + "abc"}
    assert any(v.startswith("I2") for v in a.violacoes(vazou))


def test_avaliador_acusa_lugar_inventado_e_dado_adulterado_e_numeracao():
    g = a.GoogleSimulado({None: [a.candidato("Casa Azul", "azul", avaliacao=4.6, quantidade_de_avaliacoes=10)]})
    assert any(v.startswith("I2") for v in a.violacoes(_saida(lugares=[_lugar(1, "Clube Inventado")]), g))
    assert any(v.startswith("I3") for v in a.violacoes(_saida(lugares=[_lugar(1, "Casa Azul", avaliacao=5.0, quantidade_de_avaliacoes=10)]), g))
    assert any(v.startswith("I8") for v in a.violacoes(_saida(lugares=[_lugar(2, "Casa Azul", avaliacao=4.6, quantidade_de_avaliacoes=10)]), g))
    assert a.violacoes(_saida(lugares=[_lugar(1, "Casa Azul", avaliacao=4.6, quantidade_de_avaliacoes=10)]), g) == []


def test_snapshot_acusa_mudanca_real_no_roteiro():
    """Se a execução muda o roteiro, V0/V1 (igualdade de snapshot) têm de falhar: prova que o detector enxerga."""
    async def cenario():
        async with a.cena() as c:
            antes = c.snap()
            s = await c.falar("tira a torre", propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")), final("alteracao", "ok"))
            await c.confirmar(s.plano.id_da_confirmacao)
            assert c.snap()["paradas"] != antes["paradas"]
    rodar(cenario())


def test_modelo_proibido_falha_se_for_chamado():
    with pytest.raises(AssertionError):
        rodar(a.ModeloProibido()())


def test_limpeza_do_banco_acontece_mesmo_quando_o_cenario_falha():
    async def cenario():
        with pytest.raises(AssertionError):
            async with a.cena() as c:
                await c.falar("oi", final("pergunta", "olá"))
                raise AssertionError("falha proposital do cenário")
        # falha DENTRO do serviço (modelo que não podia ser chamado): geração em andamento não pode travar a limpeza
        with pytest.raises(AssertionError):
            async with a.cena() as c:
                await c.falar("oi", modelo=a.ModeloProibido(), conferir=False)
    rodar(cenario())
    assert a.residuo_da_bateria() == {}


def test_sem_sobreposicao_tolera_parada_sem_horario_e_ainda_acusa_sobreposicao_real():
    """Regressão do defeito do HARNESS achado na bateria B: parada incluída sem horário dava TypeError."""
    ok = {"paradas": [(1, 1, "A", "09:00:00", "10:00:00", None, None, "x"), (1, 2, "Sem hora", None, None, None, None, "y"), (1, 3, "B", "11:00:00", "12:00:00", None, None, "z")]}
    ruim = {"paradas": [(1, 1, "A", "09:00:00", "11:00:00", None, None, "x"), (1, 2, "B", "10:00:00", "12:00:00", None, None, "z")]}
    assert a.sem_sobreposicao(ok) is True and a.sem_sobreposicao(ruim) is False
