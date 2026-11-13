"""Pesquisas de país e de cidade. O cliente do Google é falso e a rede não é chamada."""

import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.configuracao import Configuracao
from app.esquemas.localidade import PedidoDePesquisaDeCidade, PedidoDePesquisaDePais
from app.esquemas.usuario import UsuarioSaida
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES
from app.localidades.paises import LIMITE_DE_PAISES, pesquisar_paises, sigla_conhecida
from app.main import criar_aplicacao
from app.mapas.cidades import ler_sugestoes, montar_consulta, pesquisar_cidades
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    GoogleMapsIndisponivel,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CHAVE = "cole-aqui-a-chave-privada"
_SEGREDO = "d" * 32
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 12, 21, 0, tzinfo=timezone.utc)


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
        self.request = httpx.Request("POST", "https://places.googleapis.com/v1/places:autocomplete")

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


def _pedido_cidade(**alteracoes) -> PedidoDePesquisaDeCidade:
    dados = {"termo": "Rom", "sigla_do_pais": "IT"}
    dados.update(alteracoes)
    return PedidoDePesquisaDeCidade(**dados)


def _sugestao(identificador: str, nome: str, texto: str) -> dict[str, object]:
    return {
        "placePrediction": {
            "place": f"places/{identificador}",
            "placeId": identificador,
            "text": {"text": texto},
            "structuredFormat": {"mainText": {"text": nome}},
            "types": ["locality", "political"],
        }
    }


def test_catalogo_tem_os_paises_atribuidos_sem_repetir():
    siglas = [sigla for sigla, _nome in CATALOGO_DE_PAISES]
    nomes = [nome for _sigla, nome in CATALOGO_DE_PAISES]

    assert len(CATALOGO_DE_PAISES) == 249
    assert len(set(siglas)) == 249
    assert len(set(nomes)) == 249
    assert all(len(sigla) == 2 and sigla.isalpha() and sigla.isupper() for sigla in siglas)
    assert ("BR", "Brasil") in CATALOGO_DE_PAISES
    assert ("IT", "Itália") in CATALOGO_DE_PAISES
    assert ("GB", "Reino Unido") in CATALOGO_DE_PAISES


def test_pesquisa_pais_por_nome_completo_e_parcial():
    completo = pesquisar_paises("Itália")
    parcial = pesquisar_paises("ita")
    sem_acento = pesquisar_paises("italia")
    pela_sigla = pesquisar_paises("us")

    assert [(pais.nome, pais.sigla) for pais in completo] == [("Itália", "IT")]
    assert parcial[0].sigla == "IT"
    assert parcial[0].nome == "Itália"
    assert sem_acento[0].sigla == "IT"
    assert any(pais.sigla == "US" and pais.nome == "Estados Unidos" for pais in pela_sigla)
    assert len(parcial) == len({pais.sigla for pais in parcial})


def test_pesquisa_de_pais_sem_resultado_e_termo_vazio():
    assert pesquisar_paises("zzzzzz") == []
    with pytest.raises(ValidationError):
        PedidoDePesquisaDePais(termo="  ")
    with pytest.raises(ValidationError):
        PedidoDePesquisaDePais(termo="")


def test_pesquisa_ampla_respeita_o_limite_e_nao_repete():
    resultados = pesquisar_paises("a")
    siglas = [pais.sigla for pais in resultados]

    assert len(resultados) == LIMITE_DE_PAISES
    assert len(set(siglas)) == LIMITE_DE_PAISES
    assert all(pais.nome.casefold().startswith(("a", "á", "à", "â", "ã")) for pais in resultados)


def test_pesquisa_de_pais_nao_chama_o_google(monkeypatch):
    def cliente_proibido(_configuracao):
        raise AssertionError("país não consulta o Google")

    monkeypatch.setattr("app.mapas.cliente.obter_cliente", cliente_proibido)

    assert pesquisar_paises("Brasil")[0].sigla == "BR"


def test_autocomplete_restringe_cidade_ao_pais_e_aceita_termo_parcial():
    completo = montar_consulta(_pedido_cidade(termo="Roma"))
    parcial = montar_consulta(_pedido_cidade(termo="Ro", sigla_do_pais="it"))

    assert completo["input"] == "Roma"
    assert completo["includedPrimaryTypes"] == ["(cities)"]
    assert completo["includedRegionCodes"] == ["it"]
    assert completo["languageCode"] == "pt-BR"
    assert "Itália" not in str(completo)
    assert parcial["input"] == "Ro"
    assert parcial["includedRegionCodes"] == ["it"]
    assert "regionCode" not in completo
    assert "textQuery" not in completo


def test_sigla_invalida_e_termo_vazio_nao_montam_consulta():
    with pytest.raises(ValidationError):
        _pedido_cidade(sigla_do_pais="XX")
    with pytest.raises(ValidationError):
        _pedido_cidade(sigla_do_pais="Brasil")
    with pytest.raises(ValidationError):
        _pedido_cidade(sigla_do_pais="I")
    with pytest.raises(ValidationError):
        _pedido_cidade(termo="  ")
    assert sigla_conhecida("it") is True
    assert sigla_conhecida("XX") is False


def test_resposta_de_cidade_traz_nome_identificador_e_texto():
    corpo = {
        "suggestions": [
            _sugestao("ChIJ-roma", "Roma", "Roma, Itália"),
            _sugestao("ChIJ-roma", "Roma repetida", "Roma, Itália"),
            {"queryPrediction": {"text": {"text": "Roma"}}},
            {"placePrediction": {"placeId": "  ", "text": {"text": "Sem id"}}},
        ]
    }

    cidades = ler_sugestoes(corpo)

    assert len(cidades) == 1
    assert cidades[0].nome == "Roma"
    assert cidades[0].id_google == "ChIJ-roma"
    assert cidades[0].texto == "Roma, Itália"
    assert ler_sugestoes({}) == []
    assert ler_sugestoes({"suggestions": []}) == []


def test_falha_timeout_e_resposta_invalida_nao_repetem_a_chave(monkeypatch):
    async def executar(resposta):
        cliente = _Cliente(resposta)
        monkeypatch.setattr("app.mapas.cidades.obter_cliente", lambda _configuracao: cliente)
        with pytest.raises(Exception) as erro:
            await pesquisar_cidades(_configuracao(), _pedido_cidade())
        return erro.value, cliente

    ausente = None
    try:
        asyncio.run(pesquisar_cidades(_configuracao(google_maps_api_key=""), _pedido_cidade()))
    except ChaveDoGoogleMapsAusente as erro:
        ausente = erro
    prazo, cliente_prazo = asyncio.run(executar(httpx.TimeoutException(_CHAVE)))
    indisponivel, _cliente = asyncio.run(executar(_Resposta(503, {"error": _CHAVE})))
    invalida, cliente = asyncio.run(executar(_Resposta(200, b"invalido")))

    assert isinstance(ausente, ChaveDoGoogleMapsAusente)
    assert isinstance(prazo, PrazoDoGoogleMapsEsgotado)
    assert isinstance(indisponivel, GoogleMapsIndisponivel)
    assert isinstance(invalida, RespostaDoGoogleMapsInesperada)
    assert _CHAVE not in f"{ausente} {prazo} {indisponivel} {invalida}"
    corpo = cliente_prazo.pedidos[0][3]
    assert corpo["includedRegionCodes"] == ["it"]
    assert _CHAVE not in str(cliente.pedidos[0][2])
    with pytest.raises(RespostaDoGoogleMapsInesperada):
        ler_sugestoes([_CHAVE])


def test_endpoints_exigem_token_e_devolvem_o_contrato(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a pesquisa não deve conectar ao banco neste teste")

    cliente_google = _Cliente(
        _Resposta(200, {"suggestions": [_sugestao("ChIJ-roma", "Roma", "Roma, Itália")]})
    )
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    monkeypatch.setattr("app.mapas.cidades.obter_cliente", lambda _configuracao: cliente_google)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()

    with TestClient(aplicacao) as cliente:
        sem_token = cliente.post("/paises/pesquisa", json={"termo": "Itália"})
        token = criar_token_de_acesso(_CONTA, _configuracao())
        cliente.headers["Authorization"] = f"Bearer {token}"
        pais = cliente.post("/paises/pesquisa", json={"termo": "Itália"})
        cidade = cliente.post("/cidades/pesquisa", json={"termo": "Rom", "sigla_do_pais": "IT"})
        sigla_invalida = cliente.post(
            "/cidades/pesquisa",
            json={"termo": "Rom", "sigla_do_pais": "XX"},
        )

    assert sem_token.status_code == 401
    assert pais.status_code == 200
    assert pais.json() == [{"nome": "Itália", "sigla": "IT"}]
    assert cidade.status_code == 200
    assert cidade.json() == [{"nome": "Roma", "id_google": "ChIJ-roma", "texto": "Roma, Itália"}]
    assert sigla_invalida.status_code == 422
    assert cliente_google.pedidos[0][3]["includedRegionCodes"] == ["it"]
    assert _CHAVE not in pais.text
    assert _CHAVE not in cidade.text


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta_do_token(identificador: uuid.UUID) -> UsuarioSaida:
        return UsuarioSaida(
            id=identificador,
            nome_completo="Pessoa de exemplo",
            email="pessoa@exemplo.com",
            telefone=None,
            pais_onde_mora=None,
            caminho_da_foto=None,
            data_aceite_termos=_INSTANTE,
            data_criacao=_INSTANTE,
            data_atualizacao=_INSTANTE,
        )

    servico.buscar_autenticado.side_effect = conta_do_token
    return servico
