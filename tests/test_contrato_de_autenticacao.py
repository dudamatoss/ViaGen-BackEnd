"""Tarefa 14 / E3-R7: TODA rota efetiva do app exige `obter_usuario_atual`, exceto uma lista explícita de públicas.

Fixa no BackEnd a premissa de que o BFF depende (AUD-26: leituras sem `GET /auth/me` porque o BE valida o token
em toda requisição). Uma rota nova sem a dependência faz este teste falhar, a não ser que entre, com justificativa,
em `PUBLICAS`. A dependência pode vir da própria rota, de um roteador ou de uma dependência intermediária.
Nenhuma rota é alterada por este teste: ele só observa.
"""

from app.autenticacao import obter_usuario_atual
from app.configuracao import Configuracao
from app.main import criar_aplicacao

# (método, caminho) → por que é público. O que existe ANTES de haver token, ou não toca em dado de conta.
PUBLICAS: dict[tuple[str, str], str] = {
    ("GET", "/health"): "sonda de vida do processo (balanceador/monitor); não lê banco nem dado de conta",
    ("POST", "/usuarios"): "cadastro da conta: ainda não existe token",
    ("POST", "/auth/registrar"): "alias do cadastro: ainda não existe token",
    ("POST", "/auth/login"): "troca credenciais por token; protegido por limitador de tentativas (app.limitador)",
}

# Só existem com `viagen_ambiente="local"` (docs desligadas fora dele): documentação gerada, sem dado de conta.
PUBLICAS_SO_NO_AMBIENTE_LOCAL: dict[tuple[str, str], str] = {
    ("GET", "/openapi.json"): "esquema OpenAPI, só no ambiente local",
    ("GET", "/docs"): "Swagger UI, só no ambiente local",
    ("GET", "/docs/oauth2-redirect"): "retorno do OAuth2 do Swagger UI, só no ambiente local",
    ("GET", "/redoc"): "ReDoc, só no ambiente local",
}


def _aplicacao(ambiente: str):
    return criar_aplicacao(
        Configuracao(
            _env_file=None, viagen_ambiente=ambiente, viagen_banco_host="x", viagen_banco_porta=5432,
            viagen_banco_nome="x", viagen_banco_usuario="x", viagen_jwt_segredo="s" * 48,
        )
    )


def _rotas_efetivas(rota):
    """Percorre as rotas do app, inclusive as dos roteadores incluídos (FastAPI 0.159: `_IncludedRouter`)."""

    if hasattr(rota, "effective_candidates"):
        for filha in rota.effective_candidates():
            yield from _rotas_efetivas(filha)
    else:
        yield rota


def _exige(dependente, alvo) -> bool:
    return any(d.call is alvo or _exige(d, alvo) for d in dependente.dependencies)


def _todas(ambiente: str) -> list[tuple[str, str, bool]]:
    """(método, caminho, exige `obter_usuario_atual`) de TODA rota do app. Rota sem `dependant` (docs) não exige."""

    rotas = [r for raiz in _aplicacao(ambiente).routes for r in _rotas_efetivas(raiz)]
    return [
        (metodo, r.path, hasattr(r, "dependant") and _exige(r.dependant, obter_usuario_atual))
        for r in rotas
        for metodo in sorted(r.methods or ())
        if metodo not in {"HEAD", "OPTIONS"}
    ]


def test_o_percurso_enxerga_o_app_inteiro():
    rotas = _todas("local")
    assert len(rotas) >= 80  # se o FastAPI mudar a estrutura interna, o teste não pode passar vazio
    caminhos = {c for _, c, _ in rotas}
    assert "/health" in caminhos and "/openapi.json" in caminhos
    assert any(c.startswith("/viagens/{id_da_viagem}/propostas") for c in caminhos)
    assert any(c.startswith("/usuarios/") for c in caminhos)
    assert any(c.startswith("/lugares") or c.startswith("/cidades") for c in caminhos)  # pesquisas pagas também entram


def test_toda_rota_exige_o_usuario_autenticado_exceto_as_publicas_listadas():
    publicas = {**PUBLICAS, **PUBLICAS_SO_NO_AMBIENTE_LOCAL}
    sem = [(m, c) for m, c, ok in _todas("local") if not ok and (m, c) not in publicas]
    assert sem == [], f"rotas sem obter_usuario_atual (inclua a dependência ou justifique em PUBLICAS): {sem}"


def test_as_excecoes_publicas_existem_de_verdade_e_nao_exigem_token():
    por_rota = {(m, c): ok for m, c, ok in _todas("local")}
    for rota in {**PUBLICAS, **PUBLICAS_SO_NO_AMBIENTE_LOCAL}:
        assert rota in por_rota, f"{rota} não existe mais: tire-a da lista"
        assert por_rota[rota] is False, f"{rota} já exige token: tire-a da lista"


def test_fora_do_ambiente_local_so_ha_as_publicas_de_conta_e_nenhuma_documentacao():
    sem_token = {(m, c) for m, c, ok in _todas("producao") if not ok}
    assert sem_token == set(PUBLICAS)
