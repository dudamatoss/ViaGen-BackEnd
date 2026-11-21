"""Registro das rotas e dependências HTTP, sem banco."""

from unittest.mock import AsyncMock

import psycopg
from fastapi import Depends
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.persistencia import obter_sessao
from app.rotas import roteadores, saude
from app.rotas.assistente import roteador as roteador_do_assistente
from app.rotas.confirmacao import roteador as roteador_da_confirmacao
from app.rotas.conta import roteador as roteador_da_conta
from app.rotas.dependencias import Pagina, paginacao
from app.rotas.localidade import roteador as roteador_da_localidade
from app.rotas.lugar import roteador as roteador_do_lugar
from app.rotas.saude import roteador as roteador_de_saude
from app.rotas.viagem import roteador as roteador_da_viagem
from app.servicos.base import Servico, dependencia_do_servico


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


def _operacoes(rotas) -> list[tuple[str, set[str]]]:
    saida: list[tuple[str, set[str]]] = []
    for rota in rotas:
        if hasattr(rota, "path"):
            saida.append((rota.path, rota.methods))
            continue
        incluido = getattr(rota, "original_router", None)
        if incluido is not None:
            saida.extend(_operacoes(incluido.routes))
    return saida


def test_registro_reune_saude_e_os_dominios():
    assert roteadores == (
        roteador_de_saude,
        roteador_da_conta,
        roteador_da_viagem,
        roteador_do_lugar,
        roteador_da_localidade,
        roteador_do_assistente,
        roteador_da_confirmacao,
    )
    assert saude is not None
    assert [rota.path for rota in roteador_de_saude.routes] == ["/health"]
    assert _operacoes(roteador_da_conta.routes) == [
        ("/usuarios", {"POST"}),
        ("/auth/registrar", {"POST"}),
        ("/auth/login", {"POST"}),
        ("/auth/me", {"GET"}),
        ("/auth/logout", {"POST"}),
        ("/auth/senha", {"POST"}),
        ("/usuarios/{identificador}", {"GET"}),
        ("/usuarios/{identificador}", {"PATCH"}),
        ("/usuarios/{identificador}", {"DELETE"}),
        ("/usuarios/{identificador}/preferencias", {"POST"}),
        ("/usuarios/{identificador}/preferencias", {"GET"}),
        ("/usuarios/{identificador}/preferencias", {"PATCH"}),
        ("/usuarios/{identificador}/preferencias", {"DELETE"}),
        ("/usuarios/{identificador}/notificacoes", {"POST"}),
        ("/usuarios/{identificador}/notificacoes", {"GET"}),
        ("/usuarios/{identificador}/notificacoes", {"PATCH"}),
        ("/usuarios/{identificador}/notificacoes", {"DELETE"}),
        ("/usuarios/{identificador}/configuracao", {"POST"}),
        ("/usuarios/{identificador}/configuracao", {"GET"}),
        ("/usuarios/{identificador}/configuracao", {"PATCH"}),
        ("/usuarios/{identificador}/configuracao", {"DELETE"}),
    ]
    assert [(rota.path, rota.methods) for rota in roteador_do_lugar.routes] == [
        ("/lugares/pesquisa", {"POST"}),
        ("/lugares/selecao", {"POST"}),
        ("/lugares/{identificador}", {"GET"}),
    ]
    assert _operacoes(roteador_da_viagem.routes) == [
        ("/usuarios/{identificador}/viagens", {"POST"}),
        ("/usuarios/{identificador}/viagens", {"GET"}),
        ("/viagens/{id_da_viagem}", {"GET"}),
        ("/viagens/{id_da_viagem}", {"PATCH"}),
        ("/viagens/{id_da_viagem}", {"DELETE"}),
        ("/viagens/{id_da_viagem}/destinos", {"POST"}),
        ("/viagens/{id_da_viagem}/destinos", {"GET"}),
        ("/viagens/{id_da_viagem}/destinos/ordem", {"PUT"}),
        ("/viagens/{id_da_viagem}/destinos/{id_do_destino}", {"GET"}),
        ("/viagens/{id_da_viagem}/destinos/{id_do_destino}", {"PATCH"}),
        ("/viagens/{id_da_viagem}/destinos/{id_do_destino}", {"DELETE"}),
        ("/viagens/{id_da_viagem}/propostas", {"POST"}),
        ("/viagens/{id_da_viagem}/propostas", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/atual", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/detalhe", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}", {"PATCH"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/atual", {"PUT"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}", {"DELETE"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias", {"POST"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}", {"GET"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}", {"PATCH"}),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}", {"DELETE"}),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
            {"POST"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
            {"PATCH"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
            {"DELETE"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos",
            {"POST"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/roteiro-completo",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/acoes-de-deslocamento",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/acoes-de-deslocamento",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/trecho",
            {"POST"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/calculo",
            {"POST"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/otimizacao",
            {"POST"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_saida}/trajeto-de-saida",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_chegada}/trajeto-de-chegada",
            {"GET"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
            {"PATCH"},
        ),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
            {"DELETE"},
        ),
    ]
    assert [(rota.path, rota.methods) for rota in roteador_do_assistente.routes] == [
        ("/viagens/{id_da_viagem}/conversa", {"POST"}),
        ("/viagens/{id_da_viagem}/conversa", {"GET"}),
        ("/viagens/{id_da_viagem}/conversa/{id_da_conversa}", {"GET"}),
        ("/viagens/{id_da_viagem}/conversa/{id_da_conversa}", {"DELETE"}),
        ("/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens", {"GET"}),
        (
            "/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens/{id_da_mensagem}",
            {"GET"},
        ),
            ("/viagens/{id_da_viagem}/assistente", {"POST"}),
            ("/viagens/{id_da_viagem}/geracoes/roteiro", {"POST"}),
        ("/viagens/{id_da_viagem}/geracoes", {"GET"}),
        ("/viagens/{id_da_viagem}/geracoes/{id_da_geracao}", {"GET"}),
        ("/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia", {"GET"}),
        (
            "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia/{id_da_chamada}",
            {"GET"},
        ),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos", {"GET"}),
        (
            "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos/{id_do_aviso}",
            {"GET"},
        ),
    ]


def test_aplicacao_publica_saude_cadastro_e_documentacao_local():
    aplicacao = criar_aplicacao(_configuracao())
    incluidos = [
        rota.original_router
        for rota in aplicacao.routes
        if hasattr(rota, "original_router")
    ]

    assert incluidos == list(roteadores)

    with TestClient(aplicacao) as cliente:
        esquema = cliente.get("/openapi.json")

    assert esquema.status_code == 200
    documento = esquema.json()
    assert documento["info"]["title"] == "ViaGen"
    assert set(documento["paths"]) == {
        "/health",
        "/usuarios",
        "/auth/registrar",
        "/auth/login",
        "/auth/me",
        "/auth/logout",
        "/auth/senha",
        "/usuarios/{identificador}",
        "/usuarios/{identificador}/preferencias",
        "/usuarios/{identificador}/notificacoes",
        "/usuarios/{identificador}/configuracao",
        "/usuarios/{identificador}/viagens",
        "/viagens/{id_da_viagem}",
        "/viagens/{id_da_viagem}/destinos",
        "/viagens/{id_da_viagem}/destinos/ordem",
        "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
        "/viagens/{id_da_viagem}/propostas",
        "/viagens/{id_da_viagem}/propostas/atual",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/detalhe",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/atual",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/roteiro-completo",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/acoes-de-deslocamento",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/acoes-de-deslocamento",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/trecho",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/calculo",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/otimizacao",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_saida}/trajeto-de-saida",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_chegada}/trajeto-de-chegada",
        "/lugares/pesquisa",
        "/lugares/selecao",
        "/lugares/{identificador}",
        "/paises/pesquisa",
        "/cidades/pesquisa",
        "/pontos-turisticos/pesquisa",
        "/viagens/{id_da_viagem}/conversa",
        "/viagens/{id_da_viagem}/conversa/{id_da_conversa}",
        "/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens",
        "/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens/{id_da_mensagem}",
        "/viagens/{id_da_viagem}/assistente",
        "/viagens/{id_da_viagem}/confirmacoes",
        "/viagens/{id_da_viagem}/confirmacoes/{id_da_confirmacao}/execucao",
        "/viagens/{id_da_viagem}/confirmacoes/{id_da_confirmacao}/cancelamento",
        "/viagens/{id_da_viagem}/geracoes",
        "/viagens/{id_da_viagem}/geracoes/roteiro",
        "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}",
        "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia",
        "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia/{id_da_chamada}",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos",
        "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos/{id_do_aviso}",
    }
    assert documento["paths"]["/health"]["get"]["responses"]["200"]
    assert documento["paths"]["/usuarios"]["post"]["responses"]["201"]


def test_paginacao_usa_o_padrao_e_recusa_o_intervalo(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a paginação não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/pagina-de-teste")
    async def ver(pagina: Pagina = Depends(paginacao)) -> dict[str, int]:
        return {"limite": pagina.limite, "deslocamento": pagina.deslocamento}

    with TestClient(aplicacao) as cliente:
        padrao = cliente.get("/pagina-de-teste")
        acima = cliente.get("/pagina-de-teste?limite=101")
        negativo = cliente.get("/pagina-de-teste?deslocamento=-1")

    assert padrao.status_code == 200
    assert padrao.json() == {"limite": 20, "deslocamento": 0}
    assert acima.status_code == 422
    assert acima.json()["codigo"] == "dados_invalidos"
    assert acima.json()["campos"][0]["mensagem"] == "valor fora do limite"
    assert negativo.status_code == 422
    assert "segredo-de-teste" not in acima.text


def test_sessao_do_pedido_pode_ser_substituida():
    aplicacao = criar_aplicacao(_configuracao())
    sessao = AsyncMock()

    async def sessao_falsa():
        yield sessao

    aplicacao.dependency_overrides[obter_sessao] = sessao_falsa

    @aplicacao.get("/sessao-de-teste")
    async def ver(servico: Servico = Depends(dependencia_do_servico(Servico))) -> dict[str, bool]:
        return {"mesma": servico._sessao is sessao}

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/sessao-de-teste")

    assert resposta.status_code == 200
    assert resposta.json() == {"mesma": True}
