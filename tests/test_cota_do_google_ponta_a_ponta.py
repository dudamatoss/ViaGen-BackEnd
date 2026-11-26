"""A cota do Google atravessa o gancho real do httpx e chega como 429 (B1 da rodada 3).

Cliente `httpx` com `MockTransport` (sem rede) e os **mesmos `event_hooks`** do cliente de produção.
Cada função de `app/mapas/` é chamada de verdade, passando pelo `except` que reclassifica falhas.
"""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.esquemas.localidade import PedidoDePesquisaDeCidade, PedidoDePesquisaDePontoTuristico
from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.esquemas.usuario import UsuarioSaida
from app.limitador import CATEGORIA_GOOGLE, Limitador
from app.main import criar_aplicacao
from app.mapas import cliente as mapas
from app.mapas.deslocamento import Ponto, calcular_no_google
from app.mapas.erros import CotaDoGoogleExcedida, GoogleMapsIndisponivel
from app.mapas.matriz import calcular_matriz_no_google
from app.mapas.pesquisa import detalhar_lugar, pesquisar_no_google
from app.mapas.pontos import pesquisar_pontos
from app.mapas.uso import definir_cobranca, restaurar_cobranca
from app.rotas.cotas import _cobrar_google_do
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CHAVE = "chave-de-teste-que-nao-sai"
_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_VIEWPORT = {"viewport": {"low": {"latitude": 41.0, "longitude": 12.0}, "high": {"latitude": 42.0, "longitude": 13.0}}}


def _configuracao(**limites) -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32,
        google_maps_api_key=_CHAVE,
        google_maps_timeout=10,
        **limites,
    )


@pytest.fixture
def google(monkeypatch):
    """Instala um cliente de mapas com transporte simulado e o gancho de produção."""

    pedidos: list[httpx.Request] = []

    def atender(requisicao: httpx.Request) -> httpx.Response:
        pedidos.append(requisicao)
        if requisicao.method == "GET":
            return httpx.Response(200, json=_VIEWPORT)
        return httpx.Response(200, json={"suggestions": [], "places": [], "routes": []})

    configuracao = _configuracao()
    monkeypatch.setattr(mapas, "_cliente", None)
    monkeypatch.setattr(mapas, "_marca", None)
    producao = mapas.obter_cliente(configuracao)  # traz os mesmos event_hooks de produção
    simulado = httpx.AsyncClient(
        transport=httpx.MockTransport(atender),
        headers=producao.headers,
        event_hooks=producao.event_hooks,
    )
    monkeypatch.setattr(mapas, "_cliente", simulado)
    yield pedidos
    monkeypatch.setattr(mapas, "_cliente", None)
    monkeypatch.setattr(mapas, "_marca", None)


def _usuario() -> UsuarioSaida:
    return UsuarioSaida(
        id=_CONTA,
        nome_completo="Pessoa",
        email="pessoa@exemplo.com",
        telefone=None,
        pais_onde_mora=None,
        caminho_da_foto=None,
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _com_cobranca(limite: int, usado: int = 0):
    """Cobrança real do usuário (mesma função das dependências de rota), com `usado` usos já gastos."""

    configuracao = _configuracao(viagen_limite_google_chamadas_dia=limite)
    limitador = Limitador(configuracao)
    for _ in range(usado):
        limitador.consumir(str(_CONTA), CATEGORIA_GOOGLE, limite)
    pedido = type("P", (), {})()
    pedido.app = type("A", (), {})()
    pedido.app.state = type("S", (), {"limitador": limitador, "configuracao": configuracao})()
    return definir_cobranca(_cobrar_google_do(pedido, _usuario()))


_PONTOS = (Ponto(Decimal("41.9"), Decimal("12.5")), Ponto(Decimal("41.8"), Decimal("12.4")))

CHAMADAS = {
    "cidades": lambda: mapas_cidades(),
    "pesquisa_de_lugares": lambda: pesquisar_no_google(_configuracao(), PedidoDePesquisa(texto="museu"), para_assistente=True),
    "detalhe_do_lugar": lambda: detalhar_lugar(_configuracao(), "ChIJ-museu"),
    "pontos_turisticos": lambda: pesquisar_pontos(
        _configuracao(),
        PedidoDePesquisaDePontoTuristico(termo="col", sigla_do_pais="IT", cidade="Roma", id_google_cidade="ChIJ-roma"),
    ),
    "matriz": lambda: calcular_matriz_no_google(_configuracao(), list(_PONTOS), "caminhada", evitar_pedagios=False, partida=None),
    "rota": lambda: calcular_no_google(
        _configuracao(), _PONTOS[0], _PONTOS[1], [], "caminhada", evitar_pedagios=False, partida=None, incluir_linha=False
    ),
}


def mapas_cidades():
    from app.mapas.cidades import pesquisar_cidades

    return pesquisar_cidades(_configuracao(), PedidoDePesquisaDeCidade(termo="Roma", sigla_do_pais="IT"))


@pytest.mark.parametrize("nome", list(CHAMADAS))
def test_cota_esgotada_chega_como_cota_e_nao_como_google_indisponivel(google, nome, caplog):
    marca = _com_cobranca(limite=1, usado=1)
    try:
        with caplog.at_level(logging.WARNING):
            with pytest.raises(CotaDoGoogleExcedida) as erro:
                asyncio.run(CHAMADAS[nome]())
    finally:
        restaurar_cobranca(marca)

    assert not isinstance(erro.value, GoogleMapsIndisponivel)
    assert erro.value.espera and erro.value.espera <= 24 * 3600
    # A chamada foi barrada antes de sair. Exceção (U2, Tarefa 13): a leitura do viewport da cidade é consulta
    # interna e não gasta a cota; só a busca da pessoa (autocomplete) é barrada.
    assert [r.method for r in google] == (["GET"] if nome == "pontos_turisticos" else [])
    assert "GoogleMapsIndisponivel" not in caplog.text
    assert "cota_diaria_excedida" in caplog.text  # registro de segurança (429)


def test_viewport_da_cidade_nao_gasta_a_cota_e_o_autocomplete_da_pessoa_gasta(google):
    """U2: `pesquisar_pontos` faz 2 requisições. O viewport da cidade é interno e não conta; só o autocomplete
    (a busca da pessoa) gasta a cota. Com limite 1 o fluxo inteiro cabe; com 1 já usado, o viewport sai e o
    autocomplete é barrado."""

    marca = _com_cobranca(limite=1)
    try:
        asyncio.run(CHAMADAS["pontos_turisticos"]())
    finally:
        restaurar_cobranca(marca)
    assert [r.method for r in google] == ["GET", "POST"]

    google.clear()
    marca = _com_cobranca(limite=1, usado=1)
    try:
        with pytest.raises(CotaDoGoogleExcedida):
            asyncio.run(CHAMADAS["pontos_turisticos"]())
    finally:
        restaurar_cobranca(marca)
    assert [r.method for r in google] == []  # I7: o contexto da cidade já estava em cache; só o autocomplete foi barrado


def test_com_cota_disponivel_as_chamadas_saem_e_sao_contadas(google):
    marca = _com_cobranca(limite=2)
    try:
        asyncio.run(CHAMADAS["pontos_turisticos"]())
    finally:
        restaurar_cobranca(marca)

    assert [r.method for r in google] == ["GET", "POST"]


def test_sem_cobranca_ativa_nada_e_contado(google):
    asyncio.run(CHAMADAS["cidades"]())
    asyncio.run(CHAMADAS["pontos_turisticos"]())

    assert len(google) == 3


def test_falha_real_do_transporte_continua_sendo_google_indisponivel(monkeypatch, google):
    def quebrar(_requisicao):
        raise httpx.ConnectError("sem rede")

    monkeypatch.setattr(mapas, "_cliente", httpx.AsyncClient(transport=httpx.MockTransport(quebrar), event_hooks=mapas._cliente.event_hooks))
    with pytest.raises(GoogleMapsIndisponivel):
        asyncio.run(CHAMADAS["cidades"]())


def test_rota_responde_429_limite_excedido_com_retry_after_quando_a_cota_estoura_no_meio(monkeypatch, google, caplog):
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste não deve conectar ao banco")

    import psycopg

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    configuracao = _configuracao(viagen_limite_google_chamadas_dia=1)
    aplicacao = criar_aplicacao(configuracao)
    servico = AsyncMock(spec=UsuarioServico)
    servico.buscar_autenticado.return_value = _usuario()
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: servico
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(_CONTA, configuracao)}"}
    corpo = {"termo": "col", "sigla_do_pais": "IT", "cidade": "Roma", "id_google_cidade": "ChIJ-roma"}

    with caplog.at_level(logging.WARNING):
        with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
            resposta = cliente.post("/pontos-turisticos/pesquisa", headers=cabecalho, json=corpo)
            seguinte = cliente.post("/pontos-turisticos/pesquisa", headers=cabecalho, json=corpo)

    # U2 (Tarefa 13): o viewport da cidade é interno e não gasta a cota; o autocomplete da pessoa gasta a única
    # chamada do limite. A 1ª requisição cabe; a 2ª é recusada de saída pela pré-checagem da rota.
    assert resposta.status_code == 200
    assert seguinte.status_code == 429
    assert seguinte.json()["codigo"] == "limite_excedido"
    assert "limite diário" in seguinte.json()["mensagem"]
    assert 0 < int(seguinte.headers["retry-after"]) <= 24 * 3600
    assert [r.method for r in google] == ["GET", "POST"]  # nenhuma chamada além da que cabia na cota
    assert "cota_diaria_excedida" in caplog.text
    assert "GoogleMapsIndisponivel" not in caplog.text


def test_execucao_de_confirmacao_tolera_a_cota_esgotada_e_nao_derruba_a_execucao(monkeypatch):
    """O recálculo do deslocamento é opcional: sem cota, os deslocamentos saem e o plano segue."""

    from app.servicos.execucao_de_alteracao import _CALCULO_INDISPONIVEL, ExecucaoDeAlteracao

    execucao = ExecucaoDeAlteracao.__new__(ExecucaoDeAlteracao)

    async def estourar(self, *_args):
        raise CotaDoGoogleExcedida(120)

    monkeypatch.setattr(ExecucaoDeAlteracao, "_medir_dia", estourar)

    estado, mensagem = asyncio.run(execucao._medir(_CONTA, uuid.uuid4(), uuid.uuid4(), [uuid.uuid4()], True))

    assert estado == "removidos"
    assert mensagem == _CALCULO_INDISPONIVEL
