"""Cliente de mapas com transporte falso. Não chama o Google."""

import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.mapas.cliente import classificar_falha, classificar_status, encerrar_cliente, obter_cliente
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CredenciaisDoGoogleMapsRecusadas,
    GoogleMapsIndisponivel,
    LimiteDoGoogleMapsExcedido,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)

_CHAVE = "cole-aqui-a-chave-privada"


@pytest.fixture(autouse=True)
def _limpar_cliente():
    yield
    asyncio.run(encerrar_cliente())


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "segredo-de-teste",
        "viagen_jwt_segredo": "d" * 32,
        "google_maps_api_key": _CHAVE,
        "google_maps_timeout": 10,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def test_chave_ausente_nao_cria_cliente(monkeypatch):
    criados: list[object] = []
    original = httpx.AsyncClient

    class _Cliente(original):
        def __init__(self, *args, **kwargs):
            criados.append(kwargs)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr("app.mapas.cliente.httpx.AsyncClient", _Cliente)

    with pytest.raises(ChaveDoGoogleMapsAusente):
        obter_cliente(_configuracao(google_maps_api_key="  "))

    assert criados == []


def test_cliente_e_reutilizado_e_nao_chama_o_google(monkeypatch):
    async def _pedido(*_args, **_kwargs):
        raise AssertionError("o teste não deve chamar o google")

    monkeypatch.setattr(httpx.AsyncClient, "request", _pedido)

    async def cenario():
        primeiro = obter_cliente(_configuracao())
        segundo = obter_cliente(_configuracao())
        terceiro = obter_cliente(_configuracao(google_maps_timeout=12))
        await asyncio.sleep(0)
        await encerrar_cliente()
        return primeiro, segundo, terceiro

    primeiro, segundo, terceiro = asyncio.run(cenario())

    assert primeiro is segundo
    assert terceiro is not primeiro
    assert primeiro.headers["X-Goog-Api-Key"] == _CHAVE
    assert primeiro.timeout == httpx.Timeout(10.0)
    assert terceiro.timeout == httpx.Timeout(12.0)
    assert _CHAVE not in repr(primeiro)


def test_falhas_nao_repetem_a_chave(caplog):
    caplog.set_level(logging.WARNING, logger="viagen.mapas")
    pedido = httpx.Request("GET", "https://maps.googleapis.com")
    recusa = httpx.HTTPStatusError(
        _CHAVE,
        request=pedido,
        response=httpx.Response(401, request=pedido, content=_CHAVE.encode()),
    )
    prazo = httpx.TimeoutException(_CHAVE)
    conexao = httpx.ConnectError(_CHAVE)

    falhas = (
        classificar_falha(recusa),
        classificar_falha(prazo),
        classificar_falha(conexao),
        classificar_status(429),
        classificar_status(503),
        classificar_status(404),
    )

    assert isinstance(falhas[0], CredenciaisDoGoogleMapsRecusadas)
    assert isinstance(falhas[1], PrazoDoGoogleMapsEsgotado)
    assert isinstance(falhas[2], GoogleMapsIndisponivel)
    assert isinstance(falhas[3], LimiteDoGoogleMapsExcedido)
    assert isinstance(falhas[4], GoogleMapsIndisponivel)
    assert isinstance(falhas[5], RespostaDoGoogleMapsInesperada)
    texto = " ".join(str(falha) for falha in falhas) + caplog.text
    assert _CHAVE not in texto


def test_saude_nao_expoe_a_chave_privada():
    aplicacao = criar_aplicacao(_configuracao())

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/health")
        documento = cliente.get("/openapi.json")

    assert resposta.status_code == 200
    assert resposta.json() == {"status": "ok"}
    assert _CHAVE not in resposta.text
    assert _CHAVE not in documento.text
