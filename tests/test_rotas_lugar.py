"""HTTP do catálogo de lugares, com o serviço substituído. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_CONFLITO,
    MENSAGEM_DADOS_INVALIDOS,
    MENSAGEM_ERRO_INTERNO,
    MENSAGEM_NAO_ENCONTRADO,
    Conflito,
    RecursoNaoEncontrado,
)
from app.esquemas.lugar import CadastroDeLugar, LugarSaida
from app.main import criar_aplicacao
from app.rotas.lugar import obter_servico_de_lugar
from app.servicos.lugar import LugarServico

_IDENTIFICADOR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
    )


def _pedido(**alteracoes) -> dict[str, object]:
    corpo = {
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "endereco_completo": "Centro",
        "cidade": "Paris",
        "pais": "França",
        "sigla_do_pais": "FR",
        "tipo_busca": "busca_de_texto_no_google",
    }
    corpo.update(alteracoes)
    return corpo


def _saida() -> LugarSaida:
    return LugarSaida(
        id=_IDENTIFICADOR,
        id_google="google-paris",
        nome_do_lugar="Paris",
        endereco_completo="Centro",
        cidade="Paris",
        pais="França",
        sigla_do_pais="FR",
        latitude=None,
        longitude=None,
        tipo_busca="busca_de_texto_no_google",
        data_consulta=_INSTANTE,
    )


def _cliente(
    servico: AsyncMock,
    monkeypatch,
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_lugar] = lambda: servico
    return TestClient(aplicacao, raise_server_exceptions=raise_server_exceptions)


def _servico() -> AsyncMock:
    servico = AsyncMock(spec=LugarServico)
    servico.cadastrar.return_value = _saida()
    servico.buscar.return_value = _saida()
    servico.listar.return_value = [_saida()]
    return servico


def test_dependencia_monta_o_servico_com_a_sessao_recebida():
    sessao = AsyncMock()

    servico = obter_servico_de_lugar(sessao)

    assert isinstance(servico, LugarServico)
    assert servico._sessao is sessao


def test_cadastro_bem_sucedido_devolve_o_lugar(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/lugares", json=_pedido())

    assert resposta.status_code == 201
    assert resposta.json() == _saida().para_json()
    assert "viagens" not in resposta.json()
    argumento = servico.cadastrar.await_args.args[0]
    assert isinstance(argumento, CadastroDeLugar)
    assert argumento.id_google == "google-paris"
    assert argumento.latitude is None
    assert argumento.longitude is None
    servico.cadastrar.assert_awaited_once()


def test_cadastro_grava_o_par_de_coordenadas(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post(
            "/lugares",
            json=_pedido(latitude="48.856600", longitude="2.352200"),
        )

    assert resposta.status_code == 201
    argumento = servico.cadastrar.await_args.args[0]
    assert argumento.latitude == Decimal("48.856600")
    assert argumento.longitude == Decimal("2.352200")


def test_cadastro_recusa_corpo_invalido_sem_chamar_o_servico(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        nome = cliente.post("/lugares", json=_pedido(nome_do_lugar="  "))
        tipo = cliente.post("/lugares", json=_pedido(tipo_busca="mapa"))
        coordenada = cliente.post("/lugares", json=_pedido(latitude="48.856600"))
        sigla = cliente.post("/lugares", json=_pedido(sigla_do_pais="FRA"))

    assert nome.status_code == 422
    assert nome.json()["codigo"] == "dados_invalidos"
    assert nome.json()["mensagem"] == MENSAGEM_DADOS_INVALIDOS
    assert nome.json()["campos"] == [{"campo": "nome_do_lugar", "mensagem": "tamanho inválido"}]
    assert tipo.status_code == 422
    assert tipo.json()["campos"] == [{"campo": "tipo_busca", "mensagem": "valor não permitido"}]
    assert "mapa" not in tipo.text
    assert coordenada.status_code == 422
    assert coordenada.json()["campos"][0]["mensagem"] == "valor inválido"
    assert sigla.status_code == 422
    assert sigla.json()["campos"] == [{"campo": "sigla_do_pais", "mensagem": "tamanho inválido"}]
    servico.cadastrar.assert_not_called()


def test_cadastro_recusa_campo_controlado_pelo_sistema(monkeypatch):
    servico = _servico()
    proibidos = ("id", "data_consulta")

    with _cliente(servico, monkeypatch) as cliente:
        respostas = {
            campo: cliente.post("/lugares", json=_pedido(**{campo: "valor-de-fora"}))
            for campo in proibidos
        }

    for campo, resposta in respostas.items():
        assert resposta.status_code == 422
        assert resposta.json()["campos"] == [
            {"campo": campo, "mensagem": "campo não reconhecido"},
        ]
        assert "valor-de-fora" not in resposta.text
    servico.cadastrar.assert_not_called()


def test_cadastro_com_codigo_duplicado_responde_conflito(monkeypatch):
    servico = _servico()
    servico.cadastrar.side_effect = Conflito()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/lugares", json=_pedido())

    assert resposta.status_code == 409
    assert resposta.json() == {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
    assert "google-paris" not in resposta.text


def test_listagem_devolve_a_pagina_e_a_vazia(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        pagina = cliente.get("/lugares?limite=2&deslocamento=5")
        servico.listar.return_value = []
        vazia = cliente.get("/lugares")
        fora = cliente.get("/lugares?limite=101")

    assert pagina.status_code == 200
    assert pagina.json() == [_saida().para_json()]
    assert servico.listar.await_args_list[0].kwargs == {"limite": 2, "deslocamento": 5}
    assert vazia.status_code == 200
    assert vazia.json() == []
    assert servico.listar.await_args_list[1].kwargs == {"limite": 20, "deslocamento": 0}
    assert fora.status_code == 422
    assert fora.json()["codigo"] == "dados_invalidos"


def test_consulta_de_lugar_existente_e_inexistente(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        existente = cliente.get(f"/lugares/{_IDENTIFICADOR}")
        servico.buscar.side_effect = RecursoNaoEncontrado()
        ausente = cliente.get(f"/lugares/{_IDENTIFICADOR}")
        invalido = cliente.get("/lugares/nao-e-uuid")

    assert existente.status_code == 200
    assert existente.json() == _saida().para_json()
    servico.buscar.assert_awaited_with(_IDENTIFICADOR)
    assert ausente.status_code == 404
    assert ausente.json() == {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
    assert invalido.status_code == 422
    assert invalido.json()["campos"][0]["mensagem"] == "formato inválido"


def test_exclusao_bem_sucedida_nao_tem_corpo(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.delete(f"/lugares/{_IDENTIFICADOR}")

    assert resposta.status_code == 204
    assert resposta.content == b""
    servico.excluir.assert_awaited_once_with(_IDENTIFICADOR)


def test_exclusao_de_lugar_ausente_responde_nao_encontrado(monkeypatch):
    servico = _servico()
    servico.excluir.side_effect = RecursoNaoEncontrado()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.delete(f"/lugares/{_IDENTIFICADOR}")

    assert resposta.status_code == 404
    assert resposta.json() == {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}


def test_exclusao_de_lugar_referenciado_responde_conflito_sem_sql(monkeypatch):
    servico = _servico()
    servico.excluir.side_effect = IntegrityError(
        "DELETE FROM lugares WHERE id = %(id)s",
        {"id": str(_IDENTIFICADOR)},
        Exception("update or delete on table lugares violates foreign key"),
    )

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.delete(f"/lugares/{_IDENTIFICADOR}")

    assert resposta.status_code == 409
    assert resposta.json() == {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
    assert "DELETE" not in resposta.text
    assert "foreign key" not in resposta.text
    assert "segredo-de-teste" not in resposta.text


def test_falha_inesperada_nao_revela_o_detalhe(monkeypatch):
    servico = _servico()
    servico.buscar.side_effect = RuntimeError("id_google=google-paris")

    with _cliente(servico, monkeypatch, raise_server_exceptions=False) as cliente:
        resposta = cliente.get(f"/lugares/{_IDENTIFICADOR}")

    assert resposta.status_code == 500
    assert resposta.json() == {"codigo": "erro_interno", "mensagem": MENSAGEM_ERRO_INTERNO}
    assert "google-paris" not in resposta.text


def test_openapi_do_catalogo_nao_publica_alteracao_nem_filtro(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    lista = documento["paths"]["/lugares"]
    item = documento["paths"]["/lugares/{identificador}"]
    assert set(lista) == {"get", "post"}
    assert set(item) == {"get", "delete"}
    assert lista["get"]["tags"] == ["Lugar"]
    parametros = {parametro["name"] for parametro in lista["get"]["parameters"]}
    assert parametros == {"limite", "deslocamento"}
    pedido = documento["components"]["schemas"]["CadastroDeLugar"]["properties"]
    assert "id" not in pedido
    assert "data_consulta" not in pedido
    assert "data_consulta" in documento["components"]["schemas"]["LugarSaida"]["properties"]
