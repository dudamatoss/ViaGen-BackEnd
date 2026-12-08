"""Tarefa 20: busca web e turno com o CLIENTE REAL do SDK da OpenAI sobre um transporte falso (nenhuma saída de rede).

A prova D3 de 07/12 mostrou que os dublês com `.json()` escondiam um defeito: o envelope de `with_raw_response`
(`LegacyAPIResponse`) não tem esse método, e toda busca web falhava depois de paga."""

import asyncio
import json
import uuid

import httpx2
import pytest
from openai import AsyncOpenAI

from app.ia import busca_web
from app.ia import cliente as modulo_do_cliente
from app.ia.prompts.saida import SaidaDoTurno
from tests.test_ia_geracao_roteiro import _configuracao


def _resposta(texto: str, anotacoes=()) -> dict:
    return {
        "id": "resp_1", "object": "response", "created_at": 1, "model": "gpt-5.4-mini", "status": "completed",
        "output": [
            {"type": "web_search_call", "id": "ws_1", "status": "completed", "action": {"type": "search", "query": "q"}},
            {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": texto, "annotations": list(anotacoes)}]},
        ],
        "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
    }


def _sdk(corpo: dict, pedidos: list) -> AsyncOpenAI:
    def responder(pedido: httpx2.Request) -> httpx2.Response:
        pedidos.append(json.loads(pedido.content))
        return httpx2.Response(200, json=corpo)

    return AsyncOpenAI(api_key="chave-falsa", max_retries=0, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(responder)))


def test_o_envelope_do_sdk_instalado_nao_tem_json():
    """Se isto mudar numa atualização do SDK, a leitura continua valendo; o teste só documenta o motivo dela."""

    async def ler():
        envelope = await _sdk(_resposta("x"), []).responses.with_raw_response.create(model="m", input="x")
        return hasattr(envelope, "json"), await modulo_do_cliente.corpo_do_envelope(envelope)

    tem_json, corpo = asyncio.run(ler())
    assert tem_json is False and corpo["status"] == "completed"


def test_busca_web_le_a_resposta_do_sdk_real():
    busca_web.esquecer_cache()
    anotacao = {"type": "url_citation", "url": "https://colosseo.it/en/", "title": "Parco", "start_index": 0, "end_index": 1}
    pedidos: list = []
    configuracao = _configuracao().model_copy(update={"viagen_busca_web_ativa": True})
    marca = busca_web.definir_cobranca_da_busca(lambda: None)
    try:
        resultado = asyncio.run(
            busca_web.buscar_na_web(
                configuracao, "preço do ingresso do Coliseu", id_da_viagem=uuid.uuid4(), id_do_usuario=uuid.uuid4(),
                cliente=_sdk(_resposta("Inteira 18 euros.", [anotacao]), pedidos), dominios_oficiais=("colosseo.it",),
            )
        )
    finally:
        busca_web.restaurar_cobranca_da_busca(marca)
    assert resultado.resumo == "Inteira 18 euros."
    assert [(f.url, f.oficial) for f in resultado.fontes] == [("https://colosseo.it/en/", True)]
    assert len(pedidos) == 1 and pedidos[0]["tools"] == [{"type": "web_search", "search_context_size": "low"}]


def test_rodada_do_turno_le_a_resposta_do_sdk_real():
    texto = json.dumps({"intencao": "pergunta", "texto": "ok", "lugares": [], "avisos": [], "informacoes_ausentes": []})

    async def rodada():
        return await modulo_do_cliente._chamar(
            _sdk(_resposta(texto), []), {"model": "m", "input": [], "text_format": SaidaDoTurno}, SaidaDoTurno
        )

    assert asyncio.run(rodada()).output_parsed.texto == "ok"
