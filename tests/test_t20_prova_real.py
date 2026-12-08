"""Tarefa 20: os textos REAIS da prova de 07/12/2026 (resumo da busca e fala do modelo) como dublês. Sem rede e sem custo."""

import asyncio
import json
from datetime import date
from pathlib import Path

import pytest

from app.ia import busca_web
from app.ia.assistente import AssistenteServico
from app.ia.busca_web import FonteWeb
from app.ia.ferramentas import NOME_WEB
from app.ia.fonte_oficial import classificar
from app.ia.prompts.turno import INSTRUCOES_DO_TURNO
from app.ia.turno import condicoes_criticas_ausentes
from app.ia.verificacao import nomes_proprios_nao_verificados
from app.servicos import recomendacoes
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _args, _cenario, _fabrica, _Modelo, _pesquisador, _saida
from tests.test_ia_assistente import _CONTA, _VIAGEM, _configuracao
from tests.test_ia_geracao_roteiro import _contexto

REAL = json.loads((Path(__file__).parent / "dados" / "t20_prova_real_2.json").read_text())
COLISEU, SCUDERIE = REAL["coliseu"], REAL["scuderie"]


def _conversar(monkeypatch, caso, fala, *, site, resumo=None):
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    memoria = _cenario(monkeypatch)

    async def web(_c, _consulta, *, id_da_viagem, id_do_usuario, dominios_oficiais=()):
        fontes = tuple(classificar([FonteWeb("t", url) for url in caso["fontes"]], dominios_oficiais))
        texto = busca_web.limpar(busca_web._sem_links_em_markdown(resumo or caso["resumo"]), busca_web.LIMITE_DO_RESUMO)
        return busca_web.ResultadoDaBuscaWeb(texto, fontes, date(2026, 12, 7))

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta=caso["consulta"]))
        return _saida(fala, "pergunta")

    lugares = [_resultado("Coliseu", "ChIJ-coliseu").model_copy(update={"site": site})] if site else []
    servico = AssistenteServico(
        _fabrica(memoria), _configuracao(viagen_busca_web_ativa=True), turno=_Modelo(roteiro),
        pesquisar=_pesquisador(lugares), buscar_na_web=web,
    )
    return asyncio.run(servico.conversar(_CONTA, _VIAGEM, caso["pergunta"]))


def test_pr1_a_fala_real_do_coliseu_mantem_o_preco_o_forum_e_o_palatino(monkeypatch):
    resultado = _conversar(monkeypatch, COLISEU, COLISEU["texto_do_modelo"], site="https://colosseo.it/")
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "€ 18,00" in texto and "Fórum Romano" in texto and "Palatino" in texto
    assert "A mesma fonte informa" in texto  # a frase anterior ficou: a referência tem antecedente
    assert "consultado em 07/12/2026" in texto and all(f.oficial for f in resultado.fontes)
    assert "Atenção" not in texto


def test_pr1_sem_fonte_oficial_a_traducao_nao_vale_e_a_referencia_nao_fica_solta(monkeypatch):
    resultado = _conversar(monkeypatch, COLISEU, COLISEU["texto_do_modelo"], site=None)
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Fórum Romano" not in texto
    assert "mesma fonte" not in texto and "A fonte consultada informa" in texto
    # A frase do preço caiu: a resposta diz isso e não fica só com o complemento.
    assert texto.startswith("Não consegui confirmar o valor atual. Confira nos links abaixo (não são do site oficial).")


@pytest.mark.parametrize(
    "fala",
    [
        "Ingressos sem fila com a Skip Line Roma por € 18,00.",
        "O ingresso com guia da Golden Tours custa € 18,00, segundo a fonte consultada.",
        "A inteira custa € 18,00 no Fórum Imperial Tickets.",
        "Segundo a fonte consultada, a Taverna do Foro cobra € 18,00 de entrada.",
    ],
)
def test_pr1_revenda_e_nome_que_nao_esta_na_fonte_continuam_fora(monkeypatch, fala):
    texto = _conversar(monkeypatch, COLISEU, fala, site="https://colosseo.it/").mensagem_do_assistente.texto_da_mensagem
    for proibido in ("Skip Line", "Golden Tours", "Imperial", "Taverna"):
        assert proibido not in texto


def test_pr2_a_fala_real_das_scuderie_ganha_o_aviso_de_fechamento(monkeypatch):
    texto = _conversar(monkeypatch, SCUDERIE, SCUDERIE["texto_do_modelo"], site=None).mensagem_do_assistente.texto_da_mensagem
    assert "fechamento temporário" in texto and "€ 18" in texto
    assert texto.index("fechamento temporário") < texto.index("Fonte:")


def test_pr2_nao_repete_o_aviso_quando_a_fala_ja_diz_nem_avisa_sem_sinal():
    resumo = SCUDERIE["resumo"]
    assert condicoes_criticas_ausentes(resumo, "A instituição está temporariamente fechada.") == []
    for sem_sinal in ("O museu fecha às segundas.", "Não está temporariamente fechado.", "Fechado em 25 de dezembro.", COLISEU["resumo"]):
        assert condicoes_criticas_ausentes(sem_sinal, "") == []
    assert len(condicoes_criticas_ausentes("Sold out. The tower is under restoration.", "")) == 2


def test_pr3_o_modelo_recebe_a_ordem_de_listar_categorias_e_a_lista_sobrevive_ao_filtro(monkeypatch):
    assert "um item por linha" in INSTRUCOES_DO_TURNO
    assert "um item por linha" in busca_web.observacao(busca_web.ResultadoDaBuscaWeb("x", (), date(2026, 12, 7)))
    fala = (
        "Segundo a fonte consultada:\n"
        "- Inteira (Coliseu, Fórum Romano e Palatino): € 18,00\n"
        "- Reduzida: € 2,00 para cidadãos da União Europeia de 18 a 25 anos\n"
        "- Roma Pass: € 11,50\n"
        "- Gratuidade: primeiro domingo do mês, 25 de abril, 2 de junho e 4 de novembro\n"
        "- Reserva obrigatória do horário; ingresso válido por 24 horas\n"
        "Recomendo a Taverna Bellatrix ao lado."
    )
    texto = _conversar(monkeypatch, COLISEU, fala, site="https://colosseo.it/").mensagem_do_assistente.texto_da_mensagem
    linhas = texto.split("\n")
    for trecho in ("€ 18,00", "€ 2,00", "€ 11,50", "primeiro domingo", "Reserva obrigatória"):
        assert any(trecho in linha and linha.startswith("- ") for linha in linhas), (trecho, texto)
    assert "Bellatrix" not in texto


def test_o_resumo_real_sem_os_links_cabe_inteiro():
    limpo = busca_web._sem_links_em_markdown(COLISEU["resumo"])
    assert "utm_source" not in limpo.split("- **Como chegar")[0] and "](http" not in limpo.split("- **Como chegar")[0]
    assert len(limpo) < len(COLISEU["resumo"]) * 0.7


@pytest.mark.parametrize(
    "fala, barrado",
    [
        ("- Inteira: € 18,00", False),
        ("- Reserva obrigatória do horário", False),
        ("Reduzida: € 2,00 para cidadãos da União Europeia", False),
        ("O bar Reserva é ótimo.", True),
        ("Vá ao Cortesia hoje.", True),
        ("- Reserva é um bar incrível", True),
    ],
)
def test_pr3_rotulo_de_preco_so_vale_no_comeco_do_item(fala, barrado):
    assert bool(nomes_proprios_nao_verificados(fala, _contexto("Roma"))) is barrado


@pytest.mark.parametrize(
    "resumo",
    [
        "No momento está temporariamente fechada.",
        "No site oficial consta temporariamente fechada.",
        "Fechada para o público até novo aviso.",
        "O museu está fechado por tempo indeterminado.",
        "The gallery is closed until further notice.",
        "Fechado de 10/01 a 20/02.",
        "Fechado de 10 de janeiro a 20 de fevereiro.",
        "Sem previsão de reabertura, está temporariamente fechada.",
    ],
)
def test_v1_redacoes_de_fechamento_geram_um_so_aviso(resumo):
    assert len(condicoes_criticas_ausentes(resumo, "A inteira custa € 18.")) == 1
    assert condicoes_criticas_ausentes(resumo, resumo) == []  # a fala já diz: não duplica


@pytest.mark.parametrize(
    "resumo",
    [
        "Não está temporariamente fechada.",
        "Nunca esteve temporariamente fechada.",
        "Funciona sem ficar temporariamente fechada.",
        "The museum is not temporarily closed.",
        "Fechado às segundas, das 10h às 12h.",
        "Fechado de segunda a quarta.",
        "Fechado em 25 de dezembro.",
    ],
)
def test_v1_negacao_e_fechamento_de_rotina_nao_geram_aviso(resumo):
    assert condicoes_criticas_ausentes(resumo, "") == []
