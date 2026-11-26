"""Pesquisa de lugares com cliente falso. Não chama o Google nem abre o banco."""

import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)
from app.mapas.pesquisa import detalhar_lugar, ler_busca, montar_consulta, pesquisar_no_google, _endereco
from app.persistencia import registrar_modelos

registrar_modelos()

_CHAVE = "cole-aqui-a-chave-privada"
_SEGREDO = "d" * 32
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 6, 21, 0, tzinfo=timezone.utc)
_LUGAR = {
    "id": "ChIJ-museu",
    "displayName": {"text": "Museu", "languageCode": "pt-BR"},
    "formattedAddress": "Rua 1, Lisboa",
    "addressComponents": [
        {"longText": "Lisboa", "shortText": "Lisboa", "types": ["locality"]},
        {"longText": "Portugal", "shortText": "PT", "types": ["country"]},
    ],
    "location": {"latitude": 38.713909, "longitude": -9.133476},
    "primaryType": "museum",
    "primaryTypeDisplayName": {"text": "Museu"},
    "rating": 4.6,
    "userRatingCount": 12,
    "priceLevel": "PRICE_LEVEL_MODERATE",
    "regularOpeningHours": {"weekdayDescriptions": ["segunda: 10:00–18:00"], "openNow": True},
    "internationalPhoneNumber": "+351 21 000 0000",
    "websiteUri": "https://museu.exemplo",
    "photos": [
        {"name": "places/ChIJ-museu/photos/abc", "widthPx": 800, "heightPx": 600},
    ],
}


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "segredo-de-teste",
        "viagen_jwt_segredo": _SEGREDO,
        "google_maps_api_key": _CHAVE,
        "google_maps_timeout": 10,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


class _Resposta:
    def __init__(self, status: int, corpo: object) -> None:
        self.status_code = status
        self._corpo = corpo
        self.request = httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText")

    def json(self):
        if self._corpo == b"invalido":
            raise ValueError(_CHAVE)
        return self._corpo

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                _CHAVE,
                request=self.request,
                response=httpx.Response(self.status_code, request=self.request),
            )


class _Cliente:
    def __init__(self, resposta: _Resposta | Exception) -> None:
        self.pedidos: list[tuple[str, str, dict[str, str], object]] = []
        self._resposta = resposta

    async def post(self, url, headers=None, json=None):
        self.pedidos.append(("POST", url, headers or {}, json))
        if isinstance(self._resposta, Exception):
            raise self._resposta
        return self._resposta

    async def get(self, url, headers=None):
        self.pedidos.append(("GET", url, headers or {}, None))
        if isinstance(self._resposta, Exception):
            raise self._resposta
        return self._resposta


def _pedido(**alteracoes) -> PedidoDePesquisa:
    dados = {"texto": "museu", "destino": "Lisboa", "limite": 5}
    dados.update(alteracoes)
    return PedidoDePesquisa(**dados)


def test_pesquisa_por_nome_categoria_e_destino():
    por_nome = montar_consulta(_pedido())
    por_categoria = montar_consulta(_pedido(texto=None, categoria="restaurante"))
    por_coordenada = montar_consulta(
        _pedido(latitude=Decimal("38.713909"), longitude=Decimal("-9.133476"), raio_metros=1500)
    )

    assert por_nome["textQuery"] == "museu em Lisboa"
    assert por_nome["pageSize"] == 5
    assert "includedType" not in por_nome
    assert por_categoria["textQuery"] == "restaurante em Lisboa"
    assert "includedType" not in por_categoria and "regionCode" not in por_categoria
    assert por_coordenada["locationBias"]["circle"]["radius"] == 1500.0
    assert "key=" not in str(por_nome)


def test_parametros_incompletos_sao_recusados():
    with pytest.raises(ValidationError):
        _pedido(texto=None, destino=None, categoria=None)
    with pytest.raises(ValidationError):
        _pedido(latitude=Decimal("1"))
    with pytest.raises(ValidationError):
        _pedido(raio_metros=1000)
    with pytest.raises(ValidationError):
        _pedido(limite=21)


def test_resultado_completo_e_lista_vazia():
    resultados = ler_busca({"places": [_LUGAR, {"id": "sem-nome"}, "texto"]})

    assert len(resultados) == 1
    lugar = resultados[0]
    assert lugar.id_google == "ChIJ-museu"
    assert lugar.nome_do_lugar == "Museu"
    assert lugar.cidade == "Lisboa"
    assert lugar.pais == "Portugal"
    assert lugar.sigla_do_pais == "PT"
    assert lugar.latitude == Decimal("38.713909")
    assert lugar.categoria == "Museu"
    assert lugar.avaliacao == 4.6
    assert lugar.quantidade_de_avaliacoes == 12
    assert lugar.faixa_de_preco == "PRICE_LEVEL_MODERATE"
    assert lugar.horarios == ["segunda: 10:00–18:00"]
    assert lugar.telefone == "+351 21 000 0000"
    assert lugar.site == "https://museu.exemplo"
    assert lugar.fotografias[0].referencia == "places/ChIJ-museu/photos/abc"
    assert "openNow" not in lugar.model_dump()
    assert ler_busca({"places": []}) == []


def test_sigla_do_google_vira_o_nome_do_catalogo():
    _cidade, pais, sigla = _endereco([
        {"longText": "Rio de Janeiro", "shortText": "Rio de Janeiro", "types": ["locality"]},
        {"longText": "Brazil", "shortText": "br", "types": ["country"]},
    ])

    assert pais == "Brasil"
    assert sigla == "BR"


def test_resposta_invalida_nao_repete_a_chave():
    with pytest.raises(RespostaDoGoogleMapsInesperada) as erro:
        ler_busca({"places": _CHAVE})

    assert _CHAVE not in str(erro.value)


def test_falhas_de_comunicacao_nao_repetem_a_chave(monkeypatch):
    async def executar(resposta):
        cliente = _Cliente(resposta)
        monkeypatch.setattr("app.mapas.pesquisa.obter_cliente", lambda _configuracao: cliente)
        with pytest.raises(Exception) as erro:
            await pesquisar_no_google(_configuracao(), _pedido(), para_assistente=True)
        return erro.value, cliente

    ausente = None
    try:
        asyncio.run(pesquisar_no_google(_configuracao(google_maps_api_key=""), _pedido(), para_assistente=True))
    except ChaveDoGoogleMapsAusente as erro:
        ausente = erro
    prazo, cliente = asyncio.run(executar(httpx.TimeoutException(_CHAVE)))
    invalida, cliente = asyncio.run(executar(_Resposta(200, b"invalido")))

    assert isinstance(prazo, PrazoDoGoogleMapsEsgotado)
    assert isinstance(invalida, RespostaDoGoogleMapsInesperada)
    assert isinstance(ausente, ChaveDoGoogleMapsAusente)
    assert _CHAVE not in f"{prazo} {invalida} {ausente}"
    assert cliente.pedidos[0][0] == "POST"
    assert "key=" not in cliente.pedidos[0][1]
    assert _CHAVE not in cliente.pedidos[0][2]["X-Goog-FieldMask"]
    assert "places.id" in cliente.pedidos[0][2]["X-Goog-FieldMask"]
    assert "places.regularOpeningHours" in cliente.pedidos[0][2]["X-Goog-FieldMask"]


def test_detalhe_pede_so_o_que_o_catalogo_guarda(monkeypatch):
    cliente = _Cliente(_Resposta(200, _LUGAR))
    monkeypatch.setattr("app.mapas.pesquisa.obter_cliente", lambda _configuracao: cliente)

    cadastro = asyncio.run(detalhar_lugar(_configuracao(), "ChIJ-museu"))

    assert cadastro.id_google == "ChIJ-museu"
    assert cadastro.tipo_busca == "busca_de_texto_no_google"
    assert cadastro.cidade == "Lisboa"
    metodo, url, cabecalhos, _corpo = cliente.pedidos[0]
    assert metodo == "GET"
    assert url.endswith("/places/ChIJ-museu")
    assert "rating" not in cabecalhos["X-Goog-FieldMask"]
    ausente = _Cliente(_Resposta(404, {}))
    monkeypatch.setattr("app.mapas.pesquisa.obter_cliente", lambda _configuracao: ausente)
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(detalhar_lugar(_configuracao(), "ChIJ-ausente"))
    assert "photos" not in cabecalhos["X-Goog-FieldMask"]
    assert _CHAVE not in url


def test_texto_do_google_acima_do_teto_e_cortado_e_nao_derruba_a_selecao():
    from app.esquemas.lugar import TETO_DO_NOME, TETO_DO_ENDERECO, aparar
    from app.mapas.pesquisa import _cadastro

    item = {
        "id": "ChIJ-longo",
        "displayName": {"text": "N" * 900},
        "formattedAddress": "E" * 2000,
        "location": {"latitude": 1.5, "longitude": 2.5},
    }

    cadastro = _cadastro(item, "ChIJ-longo")

    assert len(cadastro.nome_do_lugar) == TETO_DO_NOME
    assert len(cadastro.endereco_completo) == TETO_DO_ENDERECO
    assert aparar("curto", 300) == "curto"
    assert aparar(None, 300) is None
