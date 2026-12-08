"""T20 (Tester), regressão v6: textos REAIS da prova 2 pelo SDK real da OpenAI sobre transporte falso. Sem rede e sem custo.

Turno (laço real, `with_raw_response`) e busca web (`buscar_na_web` real, com `url_citation`) passam pelo SDK instalado; só o
HTTP é dublê. As fixtures `tests/dados/t20_prova_real_2.json` foram conferidas contra os arquivos da prova (idênticas).
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from openai import AsyncOpenAI

from app.ia import busca_web
from app.ia import cliente as modulo_do_cliente
from app.ia.assistente import AssistenteServico
from app.servicos import recomendacoes
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _cenario, _fabrica
from tests.test_ia_assistente import _CONTA, _VIAGEM, _configuracao

REAL = json.loads((Path(__file__).parent / "dados" / "t20_prova_real_2.json").read_text())
COLISEU, SCUDERIE = REAL["coliseu"], REAL["scuderie"]
SITE_COLISEU, SITE_SCUDERIE = "https://colosseo.it/", "https://scuderiequirinale.it/"
SEM_VALOR = "Não consegui confirmar o valor atual."


def _corpo(itens):
    return {"id": "resp_t20", "object": "response", "created_at": 1, "model": "gpt-5.4-mini", "status": "completed",
            "output": itens, "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}


def _mensagem(texto, anotacoes=()):
    return {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": texto, "annotations": list(anotacoes)}]}


def conversar(monkeypatch, caso, fala=None, *, site):
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    memoria = _cenario(monkeypatch)
    pedidos = {"turno": 0, "web": 0}

    def responder(pedido):
        corpo = json.loads(pedido.content)
        if any(f.get("type") == "web_search" for f in corpo.get("tools") or []):
            pedidos["web"] += 1
            notas = [{"type": "url_citation", "url": u + "?utm_source=openai", "title": "t", "start_index": 0, "end_index": 1} for u in caso["fontes"]]
            return httpx2.Response(200, json=_corpo([_mensagem(caso["resumo"], notas)]))
        pedidos["turno"] += 1
        if pedidos["turno"] == 1:  # como na prova: o modelo pede a busca na 1ª rodada
            return httpx2.Response(200, json=_corpo([{"type": "function_call", "id": "fc_1", "call_id": "c1", "status": "completed",
                                                      "name": "pesquisar_na_web", "arguments": json.dumps({"consulta": caso["consulta"]})}]))
        saida = {"intencao": "pergunta", "texto": fala or caso["texto_do_modelo"], "lugares": [], "avisos": [], "informacoes_ausentes": []}
        return httpx2.Response(200, json=_corpo([_mensagem(json.dumps(saida, ensure_ascii=False))]))

    sdk = AsyncOpenAI(api_key="chave-falsa", max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(responder)))
    monkeypatch.setattr(modulo_do_cliente, "obter_cliente", lambda _c: sdk)

    async def pesquisar(_c, _pedido):
        if not site:
            return []
        nome = "Coliseu" if caso is COLISEU else "Scuderie del Quirinale"
        return [_resultado(nome, "ChIJ-t20").model_copy(update={"site": site})]

    servico = AssistenteServico(_fabrica(memoria), _configuracao(viagen_busca_web_ativa=True), pesquisar=pesquisar)
    marca = busca_web.definir_cobranca_da_busca(lambda: None)
    try:
        r = asyncio.run(servico.conversar(_CONTA, _VIAGEM, caso["pergunta"]))
    finally:
        busca_web.restaurar_cobranca_da_busca(marca)
    assert pedidos["web"] == 1
    return SimpleNamespace(texto=r.mensagem_do_assistente.texto_da_mensagem, fontes=r.fontes, data=r.consultado_em, avisos=r.avisos if hasattr(r, "avisos") else [])


def test_P1_coliseu_mantem_preco_forum_e_palatino_com_fonte_oficial(monkeypatch):
    c = conversar(monkeypatch, COLISEU, site=SITE_COLISEU)
    for trecho in ("€ 18,00", "Fórum Romano", "Palatino", "reserva de horário"):
        assert trecho in c.texto, c.texto
    assert SEM_VALOR not in c.texto
    assert [f.oficial for f in c.fontes] == [True, True] and c.data is not None
    assert all("utm_" not in f.url for f in c.fontes)


@pytest.mark.parametrize("site", [None, SITE_SCUDERIE], ids=["como_na_prova", "com_places"])
def test_P2_scuderie_avisa_o_fechamento_temporario_e_mantem_os_valores(monkeypatch, site):
    c = conversar(monkeypatch, SCUDERIE, site=site)
    assert "fechamento temporário" in c.texto, c.texto
    for valor in ("€ 18", "€ 16", "€ 12", "€ 5", "€ 3", "€ 2,50"):
        assert valor in c.texto, (valor, c.texto)
    assert c.texto.index("fechamento temporário") < c.texto.index("Fonte:")
    assert all(f.oficial is bool(site) for f in c.fontes)


def test_preco_barrado_sem_fonte_oficial_diz_que_nao_confirmou(monkeypatch):
    c = conversar(monkeypatch, COLISEU, site=None)
    assert c.texto.startswith(SEM_VALOR) and "não são do site oficial" in c.texto, c.texto
    assert "€" not in c.texto and "mesma fonte" not in c.texto
    assert c.fontes and not any(f.oficial for f in c.fontes)


@pytest.mark.parametrize(
    "resto",
    ["", " A entrada exige reserva de horário.", " A reserva abre 30 dias antes e o ingresso vale por 24 horas."],
    ids=["so_a_frase_barrada", "sobra_condicao", "sobra_numero_que_nao_e_preco"],
)
def test_preco_barrado_com_fonte_oficial_diz_que_nao_confirmou_e_da_os_links(monkeypatch, resto):
    c = conversar(monkeypatch, COLISEU, "Ingressos sem fila com a Skip Line Roma por € 18,00." + resto, site=SITE_COLISEU)
    assert c.texto.startswith(f"{SEM_VALOR} Confira nos links abaixo."), c.texto
    assert "Skip Line" not in c.texto and "€" not in c.texto
    assert c.fontes and c.data is not None


def test_valor_que_sobra_nao_ganha_a_frase_de_nao_confirmado(monkeypatch):
    c = conversar(monkeypatch, COLISEU, "A inteira custa € 18,00. Ingressos sem fila com a Skip Line Roma por € 39,00.", site=SITE_COLISEU)
    assert "€ 18,00" in c.texto and SEM_VALOR not in c.texto and "39" not in c.texto, c.texto


@pytest.mark.parametrize(
    "frase",
    ["No momento está temporariamente fechada.", "no site oficial consta temporariamente fechada."],
    ids=["no_momento", "no_site"],
)
def test_P2_a_preposicao_no_nao_e_negacao_do_fechamento(monkeypatch, frase):
    original = "a página oficial em inglês mostra a instituição **temporariamente fechada** no momento."
    assert original in SCUDERIE["resumo"]
    c = conversar(monkeypatch, dict(SCUDERIE, resumo=SCUDERIE["resumo"].replace(original, frase)), site=None)
    assert "fechamento temporário" in c.texto, c.texto
