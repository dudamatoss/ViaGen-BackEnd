"""Sugestões de pontos turísticos. O cliente do Google é falso e a rede não é chamada."""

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
from app.esquemas.localidade import PedidoDePesquisaDePontoTuristico
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.erros import RecursoNaoEncontrado
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    GoogleMapsIndisponivel,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)
from app.mapas.pontos import limpar_cache_de_contexto, LIMITE_DE_PONTOS, ler_sugestoes, ler_viewport, montar_consulta, pesquisar_pontos
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CHAVE = "cole-aqui-a-chave-privada"
_SEGREDO = "d" * 32
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 14, 4, 0, tzinfo=timezone.utc)
_TIPOS = [
    "tourist_attraction",
    "museum",
    "park",
    "historical_landmark",
    "point_of_interest",
]
_RETANGULO = (-23.082705, -43.795449, -22.746054, -43.099081)
_VIEWPORT = {
    "viewport": {
        "low": {"latitude": _RETANGULO[0], "longitude": _RETANGULO[1]},
        "high": {"latitude": _RETANGULO[2], "longitude": _RETANGULO[3]},
    }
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
    def __init__(
        self,
        resposta: _Resposta | Exception,
        por_termo: dict[str, _Resposta] | None = None,
        detalhe: _Resposta | Exception | None = None,
    ) -> None:
        self.pedidos: list[tuple[str, str, dict[str, str], object]] = []
        self._resposta = resposta
        self._por_termo = por_termo or {}
        self._detalhe = _Resposta(200, _VIEWPORT) if detalhe is None else detalhe

    async def get(self, url, headers=None):
        self.pedidos.append(("GET", url, headers or {}, None))
        if isinstance(self._detalhe, Exception):
            raise self._detalhe
        return self._detalhe

    async def post(self, url, headers=None, json=None):
        self.pedidos.append(("POST", url, headers or {}, json))
        if isinstance(self._resposta, Exception):
            raise self._resposta
        termo = json.get("input") if isinstance(json, dict) else None
        if isinstance(termo, str) and termo in self._por_termo:
            return self._por_termo[termo]
        return self._resposta


def _dados(**alteracoes) -> dict[str, str]:
    dados = {
        "termo": "Pão",
        "sigla_do_pais": "BR",
        "cidade": "Rio de Janeiro",
        "id_google_cidade": "ChIJ-rio",
    }
    dados.update(alteracoes)
    return dados


def _pedido(**alteracoes) -> PedidoDePesquisaDePontoTuristico:
    return PedidoDePesquisaDePontoTuristico(**_dados(**alteracoes))


def _sugestao(
    identificador: str,
    nome: str,
    texto: str,
    local: str | None = None,
) -> dict[str, object]:
    formato: dict[str, object] = {"mainText": {"text": nome}}
    if local is not None:
        formato["secondaryText"] = {"text": local}
    return {
        "placePrediction": {
            "place": f"places/{identificador}",
            "placeId": identificador,
            "text": {"text": texto},
            "structuredFormat": formato,
        }
    }


def test_autocomplete_restringe_o_termo_ao_pais_e_a_cidade():
    consulta = montar_consulta(_pedido(), _RETANGULO)
    retangulo = consulta["locationRestriction"]["rectangle"]
    oeste = retangulo["low"]["longitude"]
    leste = retangulo["high"]["longitude"]

    assert consulta["input"] == "Pão"
    assert consulta["languageCode"] == "pt-BR"
    assert consulta["includedPrimaryTypes"] == _TIPOS
    assert consulta["includedRegionCodes"] == ["br"]
    assert retangulo["low"]["latitude"] == _RETANGULO[0]
    assert retangulo["high"]["latitude"] == _RETANGULO[2]
    assert "Rio de Janeiro" not in consulta["input"]
    assert "São Paulo" not in consulta["input"]
    assert not oeste <= -46.633 <= leste
    assert "locationBias" not in consulta
    assert "textQuery" not in consulta
    assert "sessionToken" not in consulta
    assert "(cities)" not in str(consulta)


def test_termo_curto_vazio_ou_sem_cidade_nao_monta_consulta():
    with pytest.raises(ValidationError):
        _pedido(termo="")
    with pytest.raises(ValidationError):
        _pedido(termo=" ")
    with pytest.raises(ValidationError):
        _pedido(termo="a")
    with pytest.raises(ValidationError):
        _pedido(termo="..")
    with pytest.raises(ValidationError):
        _pedido(termo="c" * 121)
    with pytest.raises(ValidationError):
        _pedido(sigla_do_pais="XX")
    with pytest.raises(ValidationError):
        _pedido(sigla_do_pais="Brasil")
    with pytest.raises(ValidationError):
        _pedido(cidade=" ")
    with pytest.raises(ValidationError):
        _pedido(cidade="...")
    with pytest.raises(ValidationError):
        _pedido(id_google_cidade=" ")
    with pytest.raises(ValidationError):
        _pedido(id_google_cidade="places/ChIJ-rio")
    incompleto = _dados()
    del incompleto["cidade"]
    with pytest.raises(ValidationError):
        PedidoDePesquisaDePontoTuristico(**incompleto)
    assert _pedido(sigla_do_pais="br").sigla_do_pais == "BR"


def test_ponto_conhecido_devolve_nome_place_id_cidade_e_pais():
    pontos = ler_sugestoes(
        {
            "suggestions": [
                _sugestao("ChIJ-coliseu", "Coliseu", "Coliseu, Roma, Itália", "Roma, Itália"),
            ]
        }
    )

    assert len(pontos) == 1
    assert pontos[0].nome == "Coliseu"
    assert pontos[0].id_google == "ChIJ-coliseu"
    assert pontos[0].texto == "Coliseu, Roma, Itália"
    assert pontos[0].local == "Roma, Itália"
    assert pontos[0].cidade == "Roma"
    assert pontos[0].pais == "Itália"


def test_varios_resultados_conservam_a_ordem_e_o_limite():
    sugestoes = [
        _sugestao("ChIJ-museu", "Museu do Louvre", "Museu do Louvre, Paris, França", "Paris, França"),
        _sugestao("ChIJ-torre", "Torre Eiffel", "Torre Eiffel, Paris, França", "Paris, França"),
        _sugestao("ChIJ-arco", "Arco do Triunfo", "Arco do Triunfo, Paris, França", "Paris, França"),
    ]

    pontos = ler_sugestoes({"suggestions": sugestoes})

    assert [ponto.nome for ponto in pontos] == ["Museu do Louvre", "Torre Eiffel", "Arco do Triunfo"]
    assert [ponto.id_google for ponto in pontos] == ["ChIJ-museu", "ChIJ-torre", "ChIJ-arco"]
    assert all(ponto.cidade == "Paris" and ponto.pais == "França" for ponto in pontos)
    assert len(sugestoes) <= LIMITE_DE_PONTOS


def test_excesso_repeticao_e_previsao_sem_lugar_ficam_de_fora():
    sugestoes = [
        _sugestao(f"ChIJ-{indice}", f"Ponto {indice}", f"Ponto {indice}, Roma, Itália", "Roma, Itália")
        for indice in range(6)
    ]
    sugestoes.append(_sugestao("ChIJ-0", "Repetido", "Repetido, Roma, Itália", "Roma, Itália"))
    sugestoes.append({"queryPrediction": {"text": {"text": "coliseu"}}})
    sugestoes.append({"placePrediction": {"placeId": "  ", "text": {"text": "Sem id"}}})

    pontos = ler_sugestoes({"suggestions": sugestoes})

    assert len(pontos) == LIMITE_DE_PONTOS
    assert [ponto.id_google for ponto in pontos] == [f"ChIJ-{indice}" for indice in range(5)]
    assert ler_sugestoes({}) == []
    assert ler_sugestoes({"suggestions": []}) == []
    assert ler_sugestoes({"suggestions": None}) == []


def test_cidade_selecionada_exclui_municipio_vizinho_e_nome_parecido():
    sugestoes = [
        _sugestao(
            "ChIJ-niteroi",
            "Pão e Etc",
            "Pão e Etc, Icaraí, Niterói - RJ, Brasil",
            "Rua Ator Paulo Gustavo - Icaraí, Niterói - RJ, Brasil",
        ),
        _sugestao(
            "ChIJ-nova-iguacu",
            "Cara do Alho",
            "Cara do Alho, Nova Iguaçu - RJ, Brasil",
            "Rua Luís Sobral - Maria da Luz, Nova Iguaçu - RJ, Brasil",
        ),
        _sugestao(
            "ChIJ-urca",
            "Pão de Açúcar",
            "Pão de Açúcar, Urca, Rio de Janeiro - RJ, Brasil",
            "Urca, Rio de Janeiro - RJ, Brasil",
        ),
        _sugestao(
            "ChIJ-potengi",
            "Museu do Potengi",
            "Museu do Potengi, São Paulo do Potengi, RN, Brasil",
            "São Paulo do Potengi, RN, Brasil",
        ),
        _sugestao(
            "ChIJ-ipiranga",
            "Museu do Ipiranga",
            "Museu do Ipiranga, São Paulo - SP, Brasil",
            "Rua dos Patriotas - Ipiranga, São Paulo - SP, Brasil",
        ),
        _sugestao("ChIJ-sem-endereco", "Mirante", "Mirante", None),
    ]

    rio = ler_sugestoes({"suggestions": sugestoes}, "Rio de Janeiro")
    paulo = ler_sugestoes({"suggestions": sugestoes}, "São Paulo")

    assert [ponto.id_google for ponto in rio] == ["ChIJ-urca"]
    assert [ponto.id_google for ponto in paulo] == ["ChIJ-ipiranga"]


def test_local_longo_preenche_so_o_pais_conhecido():
    pontos = ler_sugestoes(
        {
            "suggestions": [
                _sugestao(
                    "ChIJ-torre",
                    "Torre Eiffel",
                    "Torre Eiffel, Champ de Mars, Paris, França",
                    "Champ de Mars, Paris, França",
                ),
                _sugestao("ChIJ-sem-pais", "Mirante", "Mirante, Centro", "Centro"),
                _sugestao("ChIJ-pais-estranho", "Mercado", "Mercado, Roma, Lazio", "Roma, Lazio"),
            ]
        }
    )

    assert pontos[0].cidade is None
    assert pontos[0].pais == "França"
    assert pontos[0].local == "Champ de Mars, Paris, França"
    assert pontos[1].cidade is None
    assert pontos[1].pais is None
    assert pontos[1].local == "Centro"
    assert pontos[2].cidade is None
    assert pontos[2].pais is None
    assert pontos[2].local == "Roma, Lazio"


def test_falha_timeout_e_resposta_invalida_nao_repetem_a_chave(monkeypatch):
    async def executar(resposta):
        cliente = _Cliente(resposta)
        monkeypatch.setattr("app.mapas.pontos.obter_cliente", lambda _configuracao: cliente)
        with pytest.raises(Exception) as erro:
            await pesquisar_pontos(_configuracao(), _pedido())
        return erro.value, cliente

    ausente = None
    try:
        asyncio.run(pesquisar_pontos(_configuracao(google_maps_api_key=""), _pedido()))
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
    corpo = next(item[3] for item in cliente_prazo.pedidos if item[0] == "POST")
    leitura = next(item for item in cliente_prazo.pedidos if item[0] == "GET")
    assert corpo["includedPrimaryTypes"] == _TIPOS
    assert corpo["languageCode"] == "pt-BR"
    assert corpo["includedRegionCodes"] == ["br"]
    assert corpo["input"] == "Pão"
    assert "Rio de Janeiro" not in corpo["input"]
    assert "places:searchText" not in next(item[1] for item in cliente_prazo.pedidos if item[0] == "POST")
    assert "places/ChIJ-rio" in leitura[1]
    assert leitura[2]["X-Goog-FieldMask"] == "viewport,location,addressComponents"  # Tarefa 13: centro, estado e país na mesma leitura
    assert _CHAVE not in str(cliente.pedidos[0][2])
    with pytest.raises(RespostaDoGoogleMapsInesperada):
        ler_sugestoes([_CHAVE])
    with pytest.raises(RespostaDoGoogleMapsInesperada):
        ler_viewport({})


def test_cidade_desconhecida_ou_sem_area_nao_pede_sugestao(monkeypatch):
    async def executar(detalhe):
        cliente = _Cliente(_Resposta(200, {"suggestions": [_sugestao("ChIJ-sp", "Pão", "Pão, São Paulo", "São Paulo")]}), detalhe=detalhe)
        monkeypatch.setattr("app.mapas.pontos.obter_cliente", lambda _configuracao: cliente)
        with pytest.raises(Exception) as erro:
            await pesquisar_pontos(_configuracao(), _pedido())
        return erro.value, cliente

    ausente, cliente_ausente = asyncio.run(executar(_Resposta(404, {})))
    sem_area, cliente_sem_area = asyncio.run(executar(_Resposta(200, {"viewport": {}})))

    assert isinstance(ausente, RecursoNaoEncontrado)
    assert isinstance(sem_area, RespostaDoGoogleMapsInesperada)
    assert [item[0] for item in cliente_ausente.pedidos] == ["GET"]
    assert [item[0] for item in cliente_sem_area.pedidos] == ["GET"]


def test_endpoint_exige_token_e_devolve_o_contrato(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a sugestão não deve conectar ao banco neste teste")

    cliente_google = _Cliente(
        _Resposta(
            200,
            {
                "suggestions": [
                    _sugestao(
                        "ChIJ-pao",
                        "Pão de Açúcar",
                        "Pão de Açúcar, Rio de Janeiro, Brasil",
                        "Rio de Janeiro, Brasil",
                    ),
                ]
            },
        ),
        por_termo={"zzzz": _Resposta(200, {"suggestions": []})},
    )
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    monkeypatch.setattr("app.mapas.pontos.obter_cliente", lambda _configuracao: cliente_google)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()

    with TestClient(aplicacao) as cliente:
        sem_token = cliente.post("/pontos-turisticos/pesquisa", json=_dados())
        token = criar_token_de_acesso(_CONTA, _configuracao())
        cliente.headers["Authorization"] = f"Bearer {token}"
        curto = cliente.post("/pontos-turisticos/pesquisa", json=_dados(termo="a"))
        vazio_no_campo = cliente.post("/pontos-turisticos/pesquisa", json=_dados(termo=" "))
        sem_cidade = _dados()
        del sem_cidade["cidade"]
        sem_contexto = cliente.post("/pontos-turisticos/pesquisa", json=sem_cidade)
        resposta = cliente.post("/pontos-turisticos/pesquisa", json=_dados())
        vazio = cliente.post("/pontos-turisticos/pesquisa", json=_dados(termo="zzzz"))

    assert sem_token.status_code == 401
    assert sem_token.json()["codigo"] == "nao_autenticado"
    assert curto.status_code == 422
    assert vazio_no_campo.status_code == 422
    assert sem_contexto.status_code == 422
    assert resposta.status_code == 200
    assert resposta.json() == [
        {
            "nome": "Pão de Açúcar",
            "id_google": "ChIJ-pao",
            "texto": "Pão de Açúcar, Rio de Janeiro, Brasil",
            "local": "Rio de Janeiro, Brasil",
            "cidade": "Rio de Janeiro",
            "pais": "Brasil",
        },
    ]
    assert vazio.status_code == 200
    assert vazio.json() == []
    posts = [item for item in cliente_google.pedidos if item[0] == "POST"]
    gets = [item for item in cliente_google.pedidos if item[0] == "GET"]
    # I7: a segunda tecla reaproveita o contexto da cidade lido há pouco (1 GET para as 2 pesquisas).
    assert [item[0] for item in cliente_google.pedidos] == ["GET", "POST", "POST"]
    assert len(gets) == 1
    assert posts[0][3]["input"] == "Pão"
    assert posts[0][3]["includedRegionCodes"] == ["br"]
    assert "Rio de Janeiro" not in posts[0][3]["input"]
    assert posts[1][3]["input"] == "zzzz"
    assert posts[1][3]["locationRestriction"]["rectangle"]["low"]["longitude"] == _RETANGULO[1]
    assert _CHAVE not in resposta.text


def test_falha_do_google_vira_resposta_http(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a falha não deve conectar ao banco neste teste")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    monkeypatch.setattr(
        "app.mapas.pontos.obter_cliente",
        lambda _configuracao: _Cliente(httpx.TimeoutException(_CHAVE)),
    )
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()

    with TestClient(aplicacao) as cliente:
        token = criar_token_de_acesso(_CONTA, _configuracao())
        cliente.headers["Authorization"] = f"Bearer {token}"
        prazo = cliente.post("/pontos-turisticos/pesquisa", json=_dados())
        cliente_google = _Cliente(
            _Resposta(200, {"suggestions": []}),
            detalhe=_Resposta(404, {}),
        )
        monkeypatch.setattr("app.mapas.pontos.obter_cliente", lambda _configuracao: cliente_google)
        limpar_cache_de_contexto()  # a 1ª chamada já leu o contexto da cidade: aqui a cidade deixa de existir
        cidade = cliente.post("/pontos-turisticos/pesquisa", json=_dados())

    assert cidade.status_code == 404
    assert cidade.json()["codigo"] == "nao_encontrado"
    assert [item[0] for item in cliente_google.pedidos] == ["GET"]

    assert prazo.status_code == 504
    assert prazo.json()["codigo"] == "mapas_prazo"
    assert _CHAVE not in prazo.text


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
