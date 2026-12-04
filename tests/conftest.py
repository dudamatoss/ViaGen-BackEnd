"""Inicialização explícita dos modelos para a suíte e para cada arquivo isolado."""

from app.persistencia import registrar_modelos

registrar_modelos()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _sem_cache_de_contexto_da_cidade():
    """O cache do contexto da cidade vive no processo: cada teste começa sem ele."""

    from app.mapas.pontos import limpar_cache_de_contexto

    limpar_cache_de_contexto()
    yield
    limpar_cache_de_contexto()


@pytest.fixture(autouse=True)
def _sem_cache_de_resolucao_e_sem_espera_de_retry(monkeypatch, request):
    """T18: o cache de resolução de lugar vive no processo (cada teste começa sem ele) e a espera do backoff das
    repetições de falha transitória do Google não atrasa a suíte."""

    from app.mapas import cache as cache_de_mapas
    from app.mapas import cliente as cliente_de_mapas
    from app.mapas.cache import limpar_caches_de_resolucao

    async def _sem_espera(_segundos):
        return None

    monkeypatch.setattr(cliente_de_mapas, "_dormir", _sem_espera)
    if not request.node.get_closest_marker("com_cache_de_resolucao"):
        # Os testes antigos reaproveitam o mesmo serviço e esperam consulta nova ao Google: o cache fica desligado,
        # exceto nos testes que o exercitam (`@pytest.mark.com_cache_de_resolucao`).
        monkeypatch.setattr(cache_de_mapas.cache_de_buscas, "guardar", lambda *_a, **_k: None)
        monkeypatch.setattr(cache_de_mapas.cache_de_detalhes, "guardar", lambda *_a, **_k: None)
        monkeypatch.setattr(cache_de_mapas.cache_de_horarios, "guardar", lambda *_a, **_k: None)
    limpar_caches_de_resolucao()
    yield
    limpar_caches_de_resolucao()


@pytest.fixture(autouse=True)
def _sem_autocomplete_de_lugar_de_verdade(monkeypatch, request):
    """A última tentativa da resolução usa o autocomplete do Google. Nos testes ele nunca sai pela rede:
    por padrão não devolve sugestão; os testes da resolução o substituem pelo que querem exercitar."""

    if request.node.get_closest_marker("google_simulado_no_teste"):
        return  # I8: o teste instala o seu próprio simulador e verifica que ele foi chamado

    async def _vazio(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.servicos.identificacao_de_parada.autocompletar_lugar", _vazio)


@pytest.fixture(autouse=True)
def _sem_busca_de_alternativas_de_verdade(monkeypatch, request):
    """A lista de lugares reais da 2ª rodada (M3) consulta o Google: nos testes nunca sai pela rede."""

    if request.node.get_closest_marker("google_simulado_no_teste"):
        return

    async def _vazio(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.servicos.alternativas_reais.pesquisar_no_google", _vazio)


@pytest.fixture(autouse=True)
def _sem_leitura_das_assinaturas_nos_duples_de_sessao(request):
    """T17: a execução do assistente lê a assinatura da rota de cada dia (antes e depois). Os testes com dublê de sessão não
    têm essas consultas: eles recebem "nenhuma assinatura" (só valem os dias das operações). Os testes da assinatura usam
    `@pytest.mark.assinaturas_reais`."""

    if request.node.get_closest_marker("assinaturas_reais"):
        yield
        return

    from unittest.mock import patch

    async def vazio(self, *_args, **_kwargs):
        return {}

    # `patch` (e não `monkeypatch`): alguns testes chamam `monkeypatch.undo()` no meio e não podem desfazer este stub.
    with patch("app.servicos.deslocamento.DeslocamentoServico.assinaturas_dos_dias", vazio):
        yield


@pytest.fixture(autouse=True)
def _sem_guardas_t18_nos_testes_com_dubles_de_sessao(monkeypatch, request):
    """T18: o 409 `ponto_obrigatorio` (CRUD de parada) e o 409 `geracao_incompleta` (aprovação) leem o banco. Os testes
    antigos de serviço usam dublês de sessão que não respondem a essas leituras: ficam com as guardas desligadas. Os testes
    das guardas usam `@pytest.mark.guardas_t18_reais` (e os de integração com banco, quando precisam)."""

    if request.node.get_closest_marker("guardas_t18_reais"):
        return
    # BE-8: onde há banco real (fixture de fábrica/banco/motor) as guardas valem de verdade: o dublê é só para sessão dublada.
    if any(("fabrica" in nome or "banco" in nome or "motor" in nome) and nome != "fabrica_de_sessoes" for nome in request.fixturenames):
        return

    async def _nao_obrigatoria(*_a, **_k):
        return False, False

    async def _completa(*_a, **_k):
        return None

    async def _situacao_vazia(*_a, **_k):
        from app.servicos.pendencias import SituacaoDoRascunho

        return SituacaoDoRascunho()

    monkeypatch.setattr("app.servicos.roteiro_completo.situacao_da_proposta", _situacao_vazia)
    monkeypatch.setattr("app.servicos.geracao.situacao_da_proposta", _situacao_vazia)
    monkeypatch.setattr("app.servicos.parada.obrigatoriedade_da_parada", _nao_obrigatoria)
    monkeypatch.setattr("app.servicos.proposta.exigir_geracao_completa", _completa)


@pytest.fixture(autouse=True)
def _sem_ancoras_nem_horarios_de_verdade(monkeypatch):
    """T18: a geração busca lugares reais (âncoras) e o horário dos pontos no Google antes da IA. Nos testes isso nunca sai
    pela rede: por padrão não há âncora nem horário; os testes da T18 trocam por um dublê com o que querem exercitar."""

    from app.ia.ancoras import Ancoras

    async def _sem_ancoras(*_a, **_k):
        return Ancoras()

    async def _sem_horarios(*_a, **_k):
        return {}

    monkeypatch.setattr("app.ia.orquestrador.buscar_ancoras", _sem_ancoras)
    monkeypatch.setattr("app.ia.orquestrador.horarios_dos_pontos", _sem_horarios)
