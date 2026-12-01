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
