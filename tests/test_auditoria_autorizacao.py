"""Varredura das rotas publicadas. Confere token e o isolamento já coberto por entidade."""

import re
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.tokens import criar_token_de_acesso

_ID = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_SEGREDO = "d" * 32
_PUBLICAS = {
    ("/health", "get"),
    ("/usuarios", "post"),
    ("/auth/registrar", "post"),
    ("/auth/login", "post"),
}
_PARAMETRO = re.compile(r"\{[^}]+\}")


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo=_SEGREDO,
        viagen_jwt_minutos=30,
    )


def _cliente(monkeypatch) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("a auditoria não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    return TestClient(criar_aplicacao(_configuracao()))


def _caminho(modelo: str) -> str:
    return _PARAMETRO.sub(str(_ID), modelo)


def _valor(esquema: dict, componentes: dict):
    if "$ref" in esquema:
        nome = esquema["$ref"].rsplit("/", 1)[-1]
        return _valor(componentes[nome], componentes)
    if "allOf" in esquema:
        junto: dict = {}
        for parte in esquema["allOf"]:
            valor = _valor(parte, componentes)
            if isinstance(valor, dict):
                junto.update(valor)
        return junto
    if "anyOf" in esquema:
        return _valor(esquema["anyOf"][0], componentes)
    tipo = esquema.get("type")
    if tipo == "object" or "properties" in esquema:
        corpo = {}
        for campo in esquema.get("required", []):
            corpo[campo] = _valor(esquema["properties"][campo], componentes)
        return corpo
    if "enum" in esquema:
        return esquema["enum"][0]
    if esquema.get("format") == "uuid":
        return str(_ID)
    if esquema.get("format") == "date":
        return "2026-12-01"
    if esquema.get("format") == "date-time":
        return "2026-11-03T19:00:00Z"
    if tipo == "integer":
        if "exclusiveMinimum" in esquema:
            return int(esquema["exclusiveMinimum"]) + 1
        return max(int(esquema.get("minimum", 1)), 1)
    if tipo == "number":
        return 1
    if tipo == "boolean":
        return True
    if tipo == "array":
        return [_valor(esquema.get("items", {}), componentes)]
    exemplos = esquema.get("examples")
    if isinstance(exemplos, list) and exemplos:
        return exemplos[0]
    if esquema.get("example") is not None:
        return esquema["example"]
    if tipo == "string":
        return "a" * max(int(esquema.get("minLength", 1)), 1)
    return "a"


def _corpo(operacao: dict, componentes: dict) -> dict | None:
    pedido = operacao.get("requestBody")
    if pedido is None:
        return None
    conteudo = pedido.get("content", {}).get("application/json", {})
    if "schema" not in conteudo:
        return {}
    return _valor(conteudo["schema"], componentes)


def test_rotas_publicadas_separam_acesso_livre_e_token(monkeypatch):
    with _cliente(monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()
        componentes = documento["components"]["schemas"]
        expirado = criar_token_de_acesso(
            _ID,
            _configuracao(),
            agora=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        operacoes = []
        for caminho, metodos in documento["paths"].items():
            for metodo, operacao in metodos.items():
                if metodo in {"parameters", "summary", "description"}:
                    continue
                operacoes.append((caminho, metodo, operacao))

        livres = {
            (caminho, metodo)
            for caminho, metodo, _operacao in operacoes
            if (caminho, metodo) in _PUBLICAS
        }
        assert livres == _PUBLICAS

        saude = cliente.get("/health")
        assert saude.status_code == 200

        for caminho, metodo, operacao in operacoes:
            endereco = _caminho(caminho)
            corpo = _corpo(operacao, componentes)
            if (caminho, metodo) in _PUBLICAS:
                assert "security" not in operacao
                continue
            assert any("HTTPBearer" in item for item in operacao["security"])
            sem_token = cliente.request(metodo, endereco, json=corpo)
            invalido = cliente.request(
                metodo,
                endereco,
                json=corpo,
                headers={"Authorization": "Bearer nao-e-um-token"},
            )
            vencido = cliente.request(
                metodo,
                endereco,
                json=corpo,
                headers={"Authorization": f"Bearer {expirado}"},
            )
            for resposta in (sem_token, invalido, vencido):
                assert resposta.status_code == 401, (metodo, caminho, resposta.status_code, resposta.text)
                assert resposta.json()["codigo"] == "nao_autenticado"
                assert resposta.headers["www-authenticate"] == "Bearer"


_REMOVIDAS = {
    ("/lugares", "get"),
    ("/lugares", "post"),
    ("/lugares/{identificador}", "delete"),
    ("/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens", "post"),
    ("/viagens/{id_da_viagem}/geracoes", "post"),
    ("/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia", "post"),
    ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos", "post"),
    ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos/{id_do_aviso}", "patch"),
    ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos/{id_do_aviso}", "delete"),
}


def test_escritas_internas_nao_estao_publicadas(monkeypatch):
    """AUD-01 e AUD-16: só o servidor grava lugar, mensagem, geração, chamada e aviso."""

    with _cliente(monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    publicadas = {
        (caminho, metodo) for caminho, metodos in documento["paths"].items() for metodo in metodos
    }
    assert publicadas.isdisjoint(_REMOVIDAS)
    # As leituras que o BFF usa continuam publicadas.
    assert ("/lugares/{identificador}", "get") in publicadas
    # Pós-entrega T14: a pesquisa e a seleção de lugares foram aposentadas (sem tela e sem consumidor).
    assert ("/lugares/selecao", "post") not in publicadas
    assert ("/lugares/pesquisa", "post") not in publicadas
    assert ("/viagens/{id_da_viagem}/assistente", "post") in publicadas
    assert ("/viagens/{id_da_viagem}/geracoes/roteiro", "post") in publicadas
    assert ("/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens", "get") in publicadas
