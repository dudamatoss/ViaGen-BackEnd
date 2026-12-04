"""T18 / BE-A1: identificação em paralelo, repetição de falha transitória, cache, orçamento da geração, máscara e medição.

Sem rede, sem banco, sem OpenAI e sem Google de verdade: o Google é um dublê e a espera do backoff é registrada, não vivida.
"""

import asyncio
import time
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.mapas import cliente as cliente_de_mapas
from app.mapas import medicao
from app.mapas.cache import CacheComValidade
from app.mapas.erros import (
    CredenciaisDoGoogleMapsRecusadas,
    CotaDoGoogleExcedida,
    GoogleMapsIndisponivel,
)
from app.mapas.pesquisa import (
    _MASCARA_DA_GERACAO,
    _MASCARA_DA_IDENTIFICACAO,
    _MASCARA_DO_ASSISTENTE,
    PedidoDeIdentificacao,
    _mascara_da_busca,
)
from app.mapas.uso import (
    OrcamentoDaGeracao,
    cobrar_chamada_ao_google,
    definir_cobranca,
    definir_cobranca_da_geracao,
    orcamento_da_geracao,
    restaurar_cobranca,
    restaurar_cobranca_da_geracao,
)
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from tests.test_identificacao_de_parada import (
    _RETANGULO_RIO,
    _configuracao,
    _destino,
    _parada,
    _resultado,
    _VIAGEM,
)

_MODULO = "app.servicos.identificacao_de_parada"


def _tipada(nome, tipo="atracao", cidade="Rio de Janeiro"):
    parada = _parada(nome, cidade)
    parada.tipo_da_parada = tipo
    return parada


def _servico(configuracao=None, *, sem_transacao=False):
    """Mesmo serviço dos testes antigos (repositórios dublês), com configuração ajustável."""

    from app.modelos.lugar import Lugar

    sessao = AsyncMock()
    sessao.in_transaction = MagicMock(return_value=True)
    lugares, paradas, destinos, pontos = AsyncMock(), AsyncMock(), AsyncMock(), AsyncMock()
    lugares.buscar_por_ids.return_value = []
    lugares.buscar_por_id_google.return_value = None
    destinos.listar.return_value = [_destino()]
    pontos.listar_dos_destinos.return_value = []

    async def guardar(lugar: Lugar) -> Lugar:
        if lugar.id is None:
            lugar.id = uuid.uuid4()
        return lugar

    lugares.adicionar.side_effect = guardar
    servico = IdentificacaoDeParada(
        sessao, lugares, paradas, destinos, pontos, configuracao or _configuracao(), sem_transacao_no_google=sem_transacao
    )
    return servico, sessao


def _com(**campos):
    return _configuracao().model_copy(update=campos)


class _Google:
    """Google simulado: cada nome vira um lugar único dentro do retângulo do Rio, com atraso e contagem de simultâneas."""

    def __init__(self, atraso=0.0, sem_resposta=(), vazios=()):
        self.atraso = atraso
        self.em_voo = 0
        self.maximo_em_voo = 0
        self.consultas: list[str] = []
        self.sem_resposta = set(sem_resposta)
        self.vazios = set(vazios)
        self.pedidos = []
        self.indices: dict[str, int] = {}

    async def busca(self, _configuracao, pedido, **_opcoes):
        self.pedidos.append(pedido)
        nome = pedido.texto
        self.consultas.append(nome)
        self.em_voo += 1
        self.maximo_em_voo = max(self.maximo_em_voo, self.em_voo)
        try:
            await asyncio.sleep(self.atraso)
            if nome in self.sem_resposta:
                raise GoogleMapsIndisponivel()
            if nome in self.vazios:
                return []
            indice = self.indices.setdefault(nome, len(self.indices) + 1)  # uma coordenada diferente por lugar
            resultado = _resultado(
                f"ChIJ-{nome}", nome, "Rio de Janeiro", str(Decimal("-22.800") - Decimal(indice) / 1000), "-43.200"
            )
            resultado._tipos = ["tourist_attraction", "point_of_interest"]
            resultado._tipo_principal = "tourist_attraction"
            return [resultado]
        finally:
            self.em_voo -= 1


def _ligar(monkeypatch, google):
    async def viewport(*_a, **_k):
        return _RETANGULO_RIO

    monkeypatch.setattr(f"{_MODULO}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{_MODULO}.pesquisar_no_google", google.busca)


# --- (1) paralelismo -------------------------------------------------------------------------------------------------


def test_associacao_em_paralelo_respeita_o_limite_a_ordem_e_nao_usa_a_sessao_durante_a_espera(monkeypatch):
    google = _Google(atraso=0.03)
    _ligar(monkeypatch, google)
    servico, sessao = _servico(_com(viagen_google_concorrencia=4), sem_transacao=True)
    commits_durante_a_espera = []

    async def commit():
        commits_durante_a_espera.append(google.em_voo)

    sessao.commit.side_effect = commit
    paradas = [_tipada(f"Atracao {i:02d}") for i in range(12)]

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert resultado.confirmadas == [p.id for p in paradas]  # ordem determinística: a da entrada
    assert 1 < google.maximo_em_voo <= 4  # paralelo, mas nunca além do limite configurado
    assert len(google.consultas) == 12  # nenhuma consulta repetida
    assert all(em_voo == 0 for em_voo in commits_durante_a_espera), "a sessão foi usada durante a espera de rede"


def test_paralelo_e_sequencial_dao_o_mesmo_resultado_e_o_paralelo_e_mais_rapido(monkeypatch):
    nomes = [f"Lugar {i:02d}" for i in range(10)]
    saidas = {}
    tempos = {}
    for concorrencia in (1, 5):
        google = _Google(atraso=0.03, vazios={"Lugar 03"})
        _ligar(monkeypatch, google)
        servico, _ = _servico(_com(viagen_google_concorrencia=concorrencia))
        paradas = [_tipada(nome) for nome in nomes]
        inicio = time.monotonic()
        resultado = asyncio.run(servico.associar(_VIAGEM, paradas))
        tempos[concorrencia] = time.monotonic() - inicio
        saidas[concorrencia] = (
            [nomes[paradas.index(next(p for p in paradas if p.id == i))] for i in resultado.confirmadas],
            [p.nome_da_parada for p in resultado.nao_confirmadas],
        )
    assert saidas[1] == saidas[5]
    assert saidas[5][1] == ["Lugar 03"]
    assert tempos[5] < tempos[1] * 0.6


def test_a_primeira_consulta_sai_sozinha_e_a_cota_para_o_lote(monkeypatch):
    chamadas = []

    async def busca(_c, pedido, **_o):
        chamadas.append(pedido.texto)
        raise CotaDoGoogleExcedida()

    async def viewport(*_a, **_k):
        return _RETANGULO_RIO

    monkeypatch.setattr(f"{_MODULO}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{_MODULO}.pesquisar_no_google", busca)
    servico, _ = _servico()
    paradas = [_tipada(f"Museu {i}") for i in range(6)]

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert len(chamadas) == 1  # a sonda; as outras cinco nem saíram em rajada
    assert resultado.cota_esgotada is True and resultado.falhas_do_google == 1
    assert len(resultado.nao_consultadas) == 6 and resultado.recusadas == []
    assert set(resultado.motivos.values()) == {"cota"}


def test_chave_recusada_na_fase_paralela_sobe_como_antes(monkeypatch):
    async def busca(*_a, **_k):
        raise CredenciaisDoGoogleMapsRecusadas()

    async def viewport(*_a, **_k):
        return _RETANGULO_RIO

    monkeypatch.setattr(f"{_MODULO}.retangulo_da_cidade", viewport)
    monkeypatch.setattr(f"{_MODULO}.pesquisar_no_google", busca)
    servico, _ = _servico()
    with pytest.raises(CredenciaisDoGoogleMapsRecusadas):
        asyncio.run(servico.associar(_VIAGEM, [_tipada("A"), _tipada("B"), _tipada("C")]))


def test_prazo_da_associacao_vencido_nao_dispara_consulta_e_marca_tempo(monkeypatch):
    google = _Google()
    _ligar(monkeypatch, google)
    servico, _ = _servico()
    paradas = [_tipada("A"), _tipada("B"), _tipada("C")]

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas, ate=time.monotonic() - 1))

    assert google.consultas == []
    assert resultado.tempo_esgotado is True
    assert set(resultado.motivos.values()) == {"tempo"}
    assert len(resultado.nao_consultadas) == 3


# --- (2) nao_consultada × recusada --------------------------------------------------------------------------------------


def test_distingue_nao_consultada_de_recusada(monkeypatch):
    google = _Google(sem_resposta={"Fora do Ar"}, vazios={"Sem Cadastro"})
    _ligar(monkeypatch, google)
    servico, _ = _servico()
    paradas = [_tipada("Achado"), _tipada("Sem Cadastro"), _tipada("Fora do Ar")]

    resultado = asyncio.run(servico.associar(_VIAGEM, paradas))

    assert resultado.confirmadas == [paradas[0].id]
    assert [p.nome_da_parada for p in resultado.recusadas] == ["Sem Cadastro"]
    assert [p.nome_da_parada for p in resultado.nao_consultadas] == ["Fora do Ar"]
    assert resultado.motivos[paradas[1].id] == "nao_encontrado"
    assert resultado.motivos[paradas[2].id] == "google_indisponivel"
    assert resultado.falhas_do_google == 1
    assert len(resultado.nao_confirmadas) == 2  # a soma continua valendo para quem já usava a lista antiga


# --- (2) retry só transitório -------------------------------------------------------------------------------------------


def _resposta(status, cabecalhos=None):
    return httpx.Response(status, request=httpx.Request("POST", "https://places.googleapis.com/x"), headers=cabecalhos)


class _Cliente:
    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.chamadas = 0

    async def post(self, url, **_kw):
        self.chamadas += 1
        item = self.respostas.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    get = post


@pytest.fixture
def esperas(monkeypatch):
    registradas: list[float] = []

    async def registrar(segundos):
        registradas.append(segundos)

    monkeypatch.setattr(cliente_de_mapas, "_dormir", registrar)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)
    return registradas


@pytest.mark.parametrize(
    "falha",
    [httpx.ReadTimeout("t"), httpx.ConnectError("c"), "503", "500", "429"],
)
def test_falha_transitoria_e_repetida_ate_2_vezes_com_backoff(falha, esperas):
    transitoria = _resposta(int(falha)) if isinstance(falha, str) else falha
    cliente = _Cliente(transitoria, transitoria, _resposta(200))

    with medicao.medindo() as medida:
        resposta = asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))

    assert resposta.status_code == 200
    assert cliente.chamadas == 3
    assert len(esperas) == 2 and esperas[1] >= esperas[0] / 2  # backoff crescente, com jitter
    assert all(0 < e <= cliente_de_mapas.ESPERA_MAXIMA_EM_SEGUNDOS for e in esperas)
    assert medida.tentativas_repetidas == 2
    assert medida.requisicoes["places_texto"] == 3  # a repetição é uma requisição de verdade


def test_esgotadas_as_repeticoes_sobe_a_falha_original(esperas):
    cliente = _Cliente(httpx.ReadTimeout("a"), httpx.ReadTimeout("b"), httpx.ReadTimeout("c"), _resposta(200))
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))
    assert cliente.chamadas == 3  # 1 + 2 repetições, nunca mais


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_4xx_nunca_e_repetido(status, esperas):
    cliente = _Cliente(_resposta(status), _resposta(200))
    resposta = asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))
    assert resposta.status_code == status  # quem chama decide (404 não é falha)
    assert cliente.chamadas == 1 and esperas == []


def test_cota_do_viagen_e_erro_de_negocio_nao_sao_repetidos(esperas):
    cliente = _Cliente(CotaDoGoogleExcedida(), _resposta(200))
    with pytest.raises(CotaDoGoogleExcedida):
        asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))
    assert cliente.chamadas == 1 and esperas == []
    assert cliente_de_mapas.e_transitoria(CredenciaisDoGoogleMapsRecusadas()) is False


def test_sem_repetir_e_com_retry_desligado_e_uma_tentativa_so(esperas, monkeypatch):
    cliente = _Cliente(httpx.ReadTimeout("a"), _resposta(200))
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto", repetir=False))
    assert cliente.chamadas == 1
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 0)
    cliente = _Cliente(httpx.ReadTimeout("a"), _resposta(200))
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))
    assert cliente.chamadas == 1


def test_retry_after_do_429_e_respeitado_dentro_do_teto(esperas):
    cliente = _Cliente(_resposta(429, {"retry-after": "2"}), _resposta(200))
    asyncio.run(cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto"))
    assert esperas == [pytest.approx(2.0, abs=0.01)] or esperas[0] >= 2.0


def test_pesquisa_do_assistente_nao_repete_escondido(monkeypatch, esperas):
    """A pessoa espera a resposta do assistente: só a identificação (`para_identificacao`) repete."""

    from app.mapas import pesquisa

    cliente = _Cliente(httpx.ReadTimeout("a"), _resposta(200))
    monkeypatch.setattr(pesquisa, "obter_cliente", lambda _c: cliente)
    from app.esquemas.pesquisa_lugar import PedidoDePesquisa

    with pytest.raises(Exception):
        asyncio.run(pesquisa.pesquisar_no_google(_configuracao(), PedidoDePesquisa(texto="cafe"), para_assistente=True))
    assert cliente.chamadas == 1


# --- (3) cache -------------------------------------------------------------------------------------------------------


def test_cache_com_validade_expira_e_respeita_o_teto():
    agora = [100.0]
    cache = CacheComValidade(teto=2, relogio=lambda: agora[0])
    cache.guardar("a", 1, 10)
    cache.guardar("b", 2, 10)
    cache.guardar("c", 3, 10)  # estoura o teto: sai o mais antigo
    assert cache.obter("a") is None and cache.obter("b") == 2 and cache.obter("c") == 3
    agora[0] = 111.0
    assert cache.obter("b") is None  # venceu
    cache.guardar("d", 4, 0)  # validade 0 = cache desligado
    assert cache.obter("d") is None


@pytest.mark.com_cache_de_resolucao
def test_cache_de_resolucao_poupa_a_consulta_na_geracao_seguinte_e_nao_cruza_cidades(monkeypatch):
    google = _Google()
    _ligar(monkeypatch, google)
    primeira, _ = _servico()
    with medicao.medindo() as medida:
        asyncio.run(primeira.associar(_VIAGEM, [_tipada("Cristo"), _tipada("Pao de Acucar")]))
    assert len(google.consultas) == 2
    segunda, _ = _servico()
    with medicao.medindo() as medida:
        resultado = asyncio.run(segunda.associar(_VIAGEM, [_tipada("Cristo"), _tipada("Pao de Acucar")]))
    assert len(google.consultas) == 2  # nenhuma consulta nova
    assert len(resultado.confirmadas) == 2
    assert medida.reaproveitadas_do_cache == 2
    assert segunda.origens and set(segunda.origens.values()) == {"cache"}
    # mesma palavra, outra cidade (outro viewport): não reaproveita
    outra = _tipada("Cristo", cidade="Lisboa")
    chave_rio = segunda._chave_do_cache(_tipada("Cristo"), None, _RETANGULO_RIO)
    chave_lisboa = segunda._chave_do_cache(outra, None, (38.6, -9.3, 38.9, -9.0))
    assert chave_rio != chave_lisboa


@pytest.mark.com_cache_de_resolucao
def test_cache_nao_guarda_o_que_nao_foi_aceito(monkeypatch):
    google = _Google(vazios={"Inexistente"})
    _ligar(monkeypatch, google)
    primeira, _ = _servico()
    asyncio.run(primeira.associar(_VIAGEM, [_tipada("Inexistente")]))
    segunda, _ = _servico()
    asyncio.run(segunda.associar(_VIAGEM, [_tipada("Inexistente")]))
    assert google.consultas.count("Inexistente") >= 2  # recusa não vira "não existe" por 6 h


# --- (4) orçamento da geração ---------------------------------------------------------------------------------------


def test_orcamento_e_proporcional_as_paradas_e_estoura_com_cota():
    orcamento = OrcamentoDaGeracao()
    assert orcamento.definir(80, 4) == 80 * 4 + OrcamentoDaGeracao.BASE
    assert orcamento.ampliar(8, 4) == 80 * 4 + OrcamentoDaGeracao.BASE + 8 * 4 + OrcamentoDaGeracao.BASE // 2
    pequeno = OrcamentoDaGeracao()
    pequeno.definir(1, 1)  # 21
    for _ in range(21):
        pequeno.consumir()
    with pytest.raises(CotaDoGoogleExcedida):
        pequeno.consumir()


def test_geracao_com_orcamento_nao_gasta_a_cota_diaria_da_pessoa_e_paga_o_teto_da_geracao():
    da_pessoa, da_geracao = [], []
    marca = definir_cobranca(lambda: da_pessoa.append(1))
    marca_g = definir_cobranca_da_geracao(lambda: da_geracao.append(1))
    try:
        cobrar_chamada_ao_google()  # fora de geração: a cota da pessoa
        assert da_pessoa == [1] and da_geracao == []
        with orcamento_da_geracao() as orcamento:
            cobrar_chamada_ao_google()  # orçamento ainda indefinido: segue a regra de sempre
            assert da_pessoa == [1, 1]
            orcamento.definir(10, 4)
            for _ in range(5):
                cobrar_chamada_ao_google()
            assert da_pessoa == [1, 1] and len(da_geracao) == 5 and orcamento.usadas == 5
    finally:
        restaurar_cobranca_da_geracao(marca_g)
        restaurar_cobranca(marca)


def test_teto_diario_da_geracao_tambem_corta_a_geracao():
    def estourou():
        raise CotaDoGoogleExcedida()

    marca_g = definir_cobranca_da_geracao(estourou)
    try:
        with orcamento_da_geracao() as orcamento:
            orcamento.definir(10, 4)
            with pytest.raises(CotaDoGoogleExcedida):
                cobrar_chamada_ao_google()
    finally:
        restaurar_cobranca_da_geracao(marca_g)


def test_consulta_interna_nao_gasta_orcamento_nem_cota(monkeypatch):
    from app.mapas.uso import consulta_interna

    gasto = []
    marca = definir_cobranca(lambda: gasto.append(1))
    try:
        cliente = _Cliente(_resposta(200))
        with consulta_interna():
            asyncio.run(cliente_de_mapas._contar_chamada(None))
        assert gasto == []
    finally:
        restaurar_cobranca(marca)


# --- (5) máscara com horário (R2) -------------------------------------------------------------------------------------


def test_so_a_identificacao_da_geracao_pede_o_horario_de_funcionamento():
    base = PedidoDeIdentificacao(texto="Museu", destino="Rio")
    geracao = PedidoDeIdentificacao(texto="Museu", destino="Rio", com_horario=True)
    assert "regularOpeningHours" not in _mascara_da_busca(base, True)
    assert _mascara_da_busca(base, True) == _MASCARA_DA_IDENTIFICACAO
    assert _mascara_da_busca(geracao, True) == _MASCARA_DA_GERACAO
    assert "places.regularOpeningHours" in _MASCARA_DA_GERACAO
    assert _MASCARA_DA_GERACAO.startswith(_MASCARA_DA_IDENTIFICACAO)  # só acrescenta, não troca campo
    assert _mascara_da_busca(geracao, False) == _MASCARA_DO_ASSISTENTE  # o assistente não muda


def test_a_associacao_da_geracao_envia_a_mascara_com_horario_e_as_outras_nao(monkeypatch):
    google = _Google()
    _ligar(monkeypatch, google)
    comum, _ = _servico()
    asyncio.run(comum.associar(_VIAGEM, [_tipada("Comum")]))
    da_geracao, _ = _servico()
    da_geracao._com_horario = True
    asyncio.run(da_geracao.associar(_VIAGEM, [_tipada("Da Geracao")]))
    por_texto = {pedido.texto: pedido.com_horario for pedido in google.pedidos}
    assert por_texto == {"Comum": False, "Da Geracao": True}


def test_o_orquestrador_associa_com_horario_e_define_o_orcamento(monkeypatch):
    from app.ia import orquestrador

    visto = {}

    class _Falso:
        async def associar(self, *_a, **_k):
            from app.servicos.identificacao_de_parada import ResultadoDaAssociacao

            return ResultadoDaAssociacao()

    def da_sessao(_sessao, _config, **opcoes):
        visto.update(opcoes)
        return _Falso()

    monkeypatch.setattr(orquestrador.IdentificacaoDeParada, "da_sessao", staticmethod(da_sessao))
    asyncio.run(orquestrador._associar_lugares(None, _configuracao(), uuid.uuid4(), []))
    assert visto == {"sem_transacao_no_google": True, "com_horario": True}

    paradas = [_tipada("A"), _tipada("B"), _tipada("Chegada", "chegada"), _tipada("Hotel", "hospedagem")]
    with orcamento_da_geracao() as orcamento:
        orquestrador._definir_orcamento_do_google(_configuracao(), paradas)
        assert orcamento.maximo == 3 * 4 + OrcamentoDaGeracao.BASE  # a chegada não exige lugar


# --- (6) medição -----------------------------------------------------------------------------------------------------


def test_medicao_conta_por_tipo_e_por_fase_e_ignora_fora_do_bloco():
    medicao.contar("places_texto")  # fora de medição: nada acontece, nada quebra
    with medicao.medindo() as medida:
        medicao.contar("places_texto", 3)
        medicao.contar("places_detalhe")
        medicao.contar_chamada_ia()
        with medicao.fase("associacao"):
            time.sleep(0.01)
        with medicao.fase("associacao"):
            time.sleep(0.01)
    resumo = medida.resumo()
    assert resumo["requisicoes_google"]["places_texto"] == 3
    assert resumo["total_de_requisicoes_google"] == 4
    assert resumo["chamadas_ia"] == 1
    assert resumo["segundos"]["associacao"] >= 0.02 and "total" in resumo["segundos"]


def test_medicao_enxerga_as_tarefas_em_paralelo(monkeypatch):
    google = _Google()
    _ligar(monkeypatch, google)
    servico, _ = _servico()

    async def contando(_c, pedido, **_o):
        medicao.contar("places_texto")
        return await google.busca(_c, pedido)

    monkeypatch.setattr(f"{_MODULO}.pesquisar_no_google", contando)
    with medicao.medindo() as medida:
        asyncio.run(servico.associar(_VIAGEM, [_tipada(f"P{i}") for i in range(8)]))
    assert medida.requisicoes["places_texto"] == 8  # as tarefas filhas herdam a medição
