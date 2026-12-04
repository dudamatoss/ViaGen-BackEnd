"""T18 — correções da revisão do BE (BE-1…BE-13) e disjuntor do Google. Só dublês: sem rede, sem banco, sem OpenAI/Google."""

import asyncio
import time as relogio
import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.ia.ancoras import horarios_dos_pontos
from app.ia.obrigatorios import aplicar_refs_de_pontos, garantir_obrigatorios, pontos_do_contexto
from app.ia.trava_de_inclusao import deve_recusar, pedido_explicito_de_inclusao
from app.mapas import cliente as cliente_de_mapas
from app.mapas import medicao
from app.mapas.erros import GoogleMapsIndisponivel
from app.mapas.uso import OrcamentoDaGeracao, com_prazo, disjuntor_do_google
from app.servicos.contexto_da_viagem import AvisoDoContexto  # noqa: F401
from tests.test_t18_be_a2 import (
    _Memoria,
    _contexto_com_ponto,
    _gerar,
    _identificar,
)
from tests.test_ia_geracao_roteiro import _configuracao, _parada, _saida, _segunda

# --- BE-3: a trava não é furada pelas expressões mais comuns -------------------------------------------------------------


@pytest.mark.parametrize(
    "mensagem",
    [
        "Me indica um café, por favor.",
        "Tem algum restaurante bom por perto do hotel?",
        "Qual o melhor bar por aqui?",
        "Onde posso trocar dinheiro perto do hotel?",
        "Quero um café, por favor, perto do MASP",
        "Sugere um museu",
        "Onde posso trocar a moeda?",
        "Onde posso trocar as moedas perto do hotel?",
        "Vale a pena trocar o hotel?",
    ],
)
def test_be3_frases_de_sugestao_nao_sao_pedido_de_inclusao(mensagem):
    assert pedido_explicito_de_inclusao(mensagem) is False
    from app.ia.composto.tipos import ItemDeOperacao

    incluir = ItemDeOperacao(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1")
    kw = dict(oferta_de_inclusao=False, por_clique=False, pergunta_pendente=False, hotel_escolhido=False, encaixe_automatico=False)
    assert deve_recusar([incluir], mensagem, **kw) is True


@pytest.mark.parametrize(
    "mensagem",
    [
        "Coloca o café no dia 2",
        "Troque o Almoço na Colombo pela Confeitaria Nova.",
        "põe o primeiro",
        "Pôr no roteiro",
        "por no dia 2",
        "Inclui esse café",
        "Adiciona o primeiro no dia 1 ao meio-dia",
        "troca pelo segundo",
        "ponha esse",
        "quero trocar o hotel",
    ],
)
def test_be3_pedidos_explicitos_continuam_valendo(mensagem):
    assert pedido_explicito_de_inclusao(mensagem) is True


# --- BE-2: o ponto obrigatório respeita chegada, saída e troca de cidade ----------------------------------------------------


def _com_dias(saida, *dias_extras):
    candidato = saida.candidato
    return saida.model_copy(update={"candidato": candidato.model_copy(update={"dias": [*candidato.dias, *dias_extras]})})


def _contexto_de(dias=1, **viagem):
    contexto = _contexto_com_ponto()
    base = contexto.viagem.model_copy(update={"quantidade_de_dias": dias, "data_de_termino": date(2026, 12, 1) + timedelta(days=dias - 1), **viagem})
    return contexto.model_copy(update={"viagem": base})


def _p(ordem, nome, ini, fim, tipo="atracao", cidade="Salvador"):
    return _parada(ordem_no_dia=ordem, nome_da_parada=nome, hora_de_inicio=ini, hora_de_fim=fim, tipo_da_parada=tipo, cidade=cidade)


def _garantia(contexto, saida, horarios=None):
    obrigatorios = pontos_do_contexto(contexto)
    return garantir_obrigatorios(contexto, aplicar_refs_de_pontos(saida, obrigatorios), obrigatorios, horarios)


def _janela_do_cristo(garantia):
    dia = garantia.saida.candidato.dias[0]
    cristo = next(p for p in dia.paradas if p.nome_da_parada == "Cristo Redentor")
    return cristo.hora_de_inicio, cristo.hora_de_fim


def test_be2_nao_coloca_o_ponto_antes_da_chegada_das_15h(monkeypatch=None):
    saida = _saida(paradas=[_p(1, "Chegada a Salvador", "15:00:00", "16:00:00", "chegada"), _p(2, "Hotel", "16:00:00", "17:00:00", "hospedagem"),
                            _p(3, "Jantar", "19:00:00", "20:30:00", "restaurante")])
    inicio, fim = _janela_do_cristo(_garantia(_contexto_de(), saida))
    assert inicio >= time(16, 0), f"colocado antes de a pessoa chegar: {inicio}"  # a sonda do Revisor dava 08:00–09:30


def test_be2_hora_de_chegada_da_viagem_vale_mesmo_sem_parada_de_chegada():
    saida = _saida(paradas=[_p(1, "Hotel", "17:00:00", "18:00:00", "hospedagem"), _p(2, "Jantar", "20:00:00", "21:30:00", "restaurante")])
    inicio, _ = _janela_do_cristo(_garantia(_contexto_de(hora_de_chegada=time(15, 0)), saida))
    assert inicio >= time(16, 0)  # chegada 15:00 + 1 h para sair do aeroporto


def test_be2_prefere_dia_inteiro_ao_dia_de_chegada_mesmo_com_menos_paradas():
    chegada = _saida(paradas=[_p(1, "Chegada a Salvador", "15:00:00", "16:00:00", "chegada"), _p(2, "Hotel", "16:00:00", "17:00:00", "hospedagem")])
    inteiro = _saida(paradas=[_p(1, "Museu A", "09:00:00", "11:00:00"), _p(2, "Almoço", "12:00:00", "13:30:00", "restaurante"), _p(3, "Parque B", "15:00:00", "17:00:00")])
    dia_inteiro = inteiro.candidato.dias[0].model_copy(update={"numero_do_dia": 2, "data_dia": date(2026, 12, 2)})
    garantia = _garantia(_contexto_de(2), _com_dias(chegada, dia_inteiro))
    assert garantia.incluidos["p1"][0] == 2  # o dia 2 tem MAIS paradas, mas é inteiro; o dia 1 tem a chegada às 15:00


def test_be2_ultimo_dia_termina_antes_da_saida_menos_antecedencia():
    saida = _saida(paradas=[_p(1, "Museu A", "08:00:00", "10:00:00"), _p(2, "Almoço", "12:00:00", "13:30:00", "restaurante")])
    contexto = _contexto_de(hora_de_saida=time(14, 0))  # voo 14:00, antecedência padrão 3 h => livre só até 11:00
    inicio, fim = _janela_do_cristo(_garantia(contexto, saida))
    assert (inicio, fim) == (time(10, 0), time(11, 0))  # nunca 10:00–11:30


def test_be2_obrigatorio_que_a_ia_pos_antes_da_chegada_e_reencaixado():
    saida = _saida(paradas=[_parada(nome_da_parada="Cristo Redentor", ref_do_ponto="p1", hora_de_inicio="09:00:00", hora_de_fim="10:30:00"),
                            _p(2, "Chegada a Salvador", "15:00:00", "16:00:00", "chegada")])
    garantia = _garantia(_contexto_de(), saida)
    inicio, _fim = _janela_do_cristo(garantia)
    assert inicio >= time(16, 0)


def test_be2_troca_de_cidade_so_depois_do_deslocamento_que_chega_na_cidade_do_ponto():
    saida = _saida(paradas=[_p(1, "Museu em Recife", "09:00:00", "11:00:00", cidade="Recife"),
                            _p(2, "Deslocamento até Salvador", "11:00:00", "13:00:00", "deslocamento", cidade="Recife"),
                            _p(3, "Mercado Modelo", "14:00:00", "16:00:00", cidade="Salvador")])
    inicio, _ = _janela_do_cristo(_garantia(_contexto_de(), saida))
    assert inicio >= time(13, 0)  # havia folga às 08:00–09:00, mas na outra cidade


# --- BE-10: orçamento e horário ------------------------------------------------------------------------------------------


def test_be10_orcamento_reserva_em_cima_do_que_ja_foi_gasto():
    orcamento = OrcamentoDaGeracao()
    orcamento.usadas = 17  # âncoras e horários já gastaram
    assert orcamento.definir(10, 4) == 17 + 10 * 4 + OrcamentoDaGeracao.BASE


@pytest.mark.com_cache_de_resolucao
def test_be10_horario_do_ponto_vem_do_cache_na_geracao_seguinte(monkeypatch):
    lidos = []

    async def lido(_configuracao, id_google):
        lidos.append(id_google)
        return ["segunda-feira: 09:00 – 18:00"]

    monkeypatch.setattr("app.mapas.pesquisa.horarios_do_lugar", lido)
    primeiro = asyncio.run(horarios_dos_pontos(_configuracao(), ["ChIJ-a-000001", "ChIJ-b-000001"]))
    segundo = asyncio.run(horarios_dos_pontos(_configuracao(), ["ChIJ-a-000001", "ChIJ-b-000001"]))
    assert primeiro == segundo and sorted(lidos) == ["ChIJ-a-000001", "ChIJ-b-000001"]  # 2 leituras, não 4


# --- BE-11: a linha da geração nunca fica aberta -------------------------------------------------------------------------


def test_be11_falha_depois_de_gravar_fecha_a_linha_como_bloqueada(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})

    async def quebra(*_a, **_k):
        raise RuntimeError("falha inesperada")

    monkeypatch.setattr("app.ia.orquestrador.GeracaoDeRoteiroServico._recuperar", quebra)
    with pytest.raises(RuntimeError):
        _gerar(monkeypatch, memoria)
    (geracao,) = memoria.geracoes.values()
    assert (geracao.status_geracao, geracao.codigo_erro) == ("bloqueada", "locais_nao_confirmados")
    assert geracao.data_fim is not None


def test_be11_rascunho_excluido_durante_o_fechamento_encerra_a_linha(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Mercado Modelo", "Elevador Lacerda"})
    original = __import__("app.ia.orquestrador", fromlist=["x"]).GeracaoDeRoteiroServico._recuperar

    async def apaga_o_rascunho(self, *args, **kw):
        saida = await original(self, *args, **kw)
        memoria.propostas.pop(saida.proposta.id)
        return saida

    monkeypatch.setattr("app.ia.orquestrador.GeracaoDeRoteiroServico._recuperar", apaga_o_rascunho)

    async def bloquear_inexistente(self, identificador):
        return self._sessao.memoria.propostas.get(identificador)

    resultado = _gerar(monkeypatch, memoria)
    assert (resultado.geracao.status_geracao, resultado.geracao.codigo_erro) == ("falhou", "rascunho_removido")
    assert resultado.proposta is None


# --- BE-6: o contexto do assistente não leva estado de geração -------------------------------------------------------------


def test_be6_avisos_de_pendencia_e_conflito_ficam_fora_do_contexto_da_ia():
    from app.servicos.contexto_da_viagem import _avisos

    proposta = uuid.uuid4()

    def aviso(problema):
        return SimpleNamespace(id=uuid.uuid4(), id_proposta=proposta, id_parada=None, conferencia="lugar", decisao="mostrar_com_aviso",
                               problema=problema, mensagem="m", data_criacao=relogio.time())

    linhas = [aviso("pendencia_nao_encontrado"), aviso("conflito_sem_janela_p1"), aviso("horario_incoerente")]
    assert [a.problema for a in _avisos(linhas, proposta, set())] == ["horario_incoerente"]


# --- BE-13: o retry não passa do teto da associação -------------------------------------------------------------------------


class _ClienteQueFalha:
    def __init__(self):
        self.chamadas = 0

    async def post(self, url, **_kw):
        self.chamadas += 1
        raise httpx.ReadTimeout("t")

    get = post


def test_be13_sem_tempo_para_a_espera_nao_repete(monkeypatch):
    dormiu = []

    async def dormir(segundos):
        dormiu.append(segundos)

    monkeypatch.setattr(cliente_de_mapas, "_dormir", dormir)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)
    cliente = _ClienteQueFalha()

    async def caso():
        with com_prazo(relogio.monotonic() + 0.01):  # o teto vence antes de qualquer espera de backoff
            with pytest.raises(httpx.ReadTimeout):
                await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")

    asyncio.run(caso())
    assert cliente.chamadas == 1 and dormiu == []


def test_be13_com_folga_ainda_repete(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(cliente_de_mapas, "_dormir", dormir)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)
    cliente = _ClienteQueFalha()

    async def caso():
        with com_prazo(relogio.monotonic() + 600):
            with pytest.raises(httpx.ReadTimeout):
                await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")

    asyncio.run(caso())
    assert cliente.chamadas == 3


# --- disjuntor do Google ------------------------------------------------------------------------------------------------------


def test_disjuntor_abre_depois_de_k_falhas_consecutivas_e_recusa_sem_requisicao(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(cliente_de_mapas, "_dormir", dormir)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 0)
    cliente = _ClienteQueFalha()

    async def caso():
        with medicao.medindo() as medida, disjuntor_do_google(8) as disjuntor:
            erros = []
            for _ in range(30):
                try:
                    await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")
                except (httpx.ReadTimeout, GoogleMapsIndisponivel) as erro:
                    erros.append(type(erro).__name__)
            return disjuntor.aberto, erros, medida

    aberto, erros, medida = asyncio.run(caso())
    assert aberto is True
    assert cliente.chamadas == 8  # as 8 que abriram o disjuntor; as outras 22 nem saíram
    assert erros.count("GoogleMapsIndisponivel") == 22 and medida.requisicoes["places_texto"] == 8
    assert medida.recusadas_pelo_disjuntor == 22


def test_disjuntor_conta_as_repeticoes_como_falhas_e_para_no_meio_do_retry(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(cliente_de_mapas, "_dormir", dormir)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)
    cliente = _ClienteQueFalha()

    async def caso():
        with disjuntor_do_google(4):
            for _ in range(10):
                try:
                    await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")
                except (httpx.ReadTimeout, GoogleMapsIndisponivel):
                    pass

    asyncio.run(caso())
    assert cliente.chamadas == 4  # 3 tentativas da 1ª requisição + 1 da 2ª, que abre o disjuntor e não repete mais


class _ClienteIntermitente:
    """10% das requisições falham (timeout), o resto devolve um lugar. Determinístico: toda 10ª."""

    def __init__(self, resposta):
        self.chamadas = 0
        self.resposta = resposta

    async def post(self, url, **_kw):
        self.chamadas += 1
        if self.chamadas % 10 == 0:
            raise httpx.ReadTimeout("t")
        return self.resposta

    get = post


def test_disjuntor_nao_dispara_com_10_por_cento_de_falhas_intermitentes(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(cliente_de_mapas, "_dormir", dormir)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)
    cliente = _ClienteIntermitente(httpx.Response(200, request=httpx.Request("POST", "https://x"), json={}))

    async def caso():
        with disjuntor_do_google(8) as disjuntor:
            for _ in range(200):
                await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")  # a repetição absorve cada falha
            return disjuntor.aberto, disjuntor.consecutivas

    aberto, consecutivas = asyncio.run(caso())
    assert aberto is False and consecutivas <= 1
    assert cliente.chamadas > 200  # as repetições aconteceram


def test_disjuntor_zero_desliga(monkeypatch):
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 0)
    cliente = _ClienteQueFalha()

    async def caso():
        with disjuntor_do_google(0) as disjuntor:
            for _ in range(20):
                try:
                    await cliente_de_mapas.enviar(cliente, "post", "u", tipo="places_texto")
                except httpx.ReadTimeout:
                    pass
            return disjuntor.aberto

    assert asyncio.run(caso()) is False and cliente.chamadas == 20


# --- disjuntor na geração: Google 100% fora e 10% intermitente ---------------------------------------------------------------


def _paradas_do_dia(n):
    return [
        _parada(ordem_no_dia=i, nome_da_parada=f"Lugar {i:02d}", hora_de_inicio=f"{8 + (i - 1) // 2:02d}:{((i - 1) % 2) * 30:02d}:00",
                hora_de_fim=f"{8 + (i - 1) // 2:02d}:{((i - 1) % 2) * 30 + 25:02d}:00")
        for i in range(1, n + 1)
    ]


def _usar_o_caminho_real_do_google(monkeypatch, cliente):
    """`pesquisar_no_google` → `enviar` de verdade (retry, cobrança, disjuntor), só o cliente HTTP é falso."""

    from app.mapas import pesquisa

    async def viewport(*_a, **_k):
        return (-13.2, -38.8, -12.7, -38.2)

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", pesquisa.pesquisar_no_google)
    monkeypatch.setattr(pesquisa, "obter_cliente", lambda _c: cliente)
    monkeypatch.setattr(cliente_de_mapas, "_tentativas_extras", 2)


class _Fora:
    """Google 100% fora: toda requisição dá timeout."""

    def __init__(self):
        self.chamadas = 0

    async def post(self, url, **_kw):
        self.chamadas += 1
        raise httpx.ReadTimeout("fora do ar")


class _Intermitente:
    """Responde um lugar válido para cada nome, mas toda 10ª requisição (10%) dá timeout."""

    def __init__(self):
        self.chamadas = 0
        self.indice: dict[str, int] = {}

    async def post(self, url, **kw):
        self.chamadas += 1
        if self.chamadas % 10 == 0:
            raise httpx.ReadTimeout("falha passageira")
        nome = kw["json"]["textQuery"].split(" em ")[0]
        n = self.indice.setdefault(nome, len(self.indice) + 1)
        corpo = {"places": [{
            "id": f"t14p-intermitente-{n:04d}",
            "displayName": {"text": nome},
            "formattedAddress": f"Rua {n}, Salvador - BA, Brasil",
            "addressComponents": [
                {"longText": "Salvador", "shortText": "Salvador", "types": ["locality", "political"]},
                {"longText": "Brasil", "shortText": "BR", "types": ["country", "political"]},
            ],
            "location": {"latitude": -12.97 - n / 1000, "longitude": -38.5},
            "types": ["tourist_attraction", "point_of_interest"],
            "primaryType": "tourist_attraction",
        }]}
        return httpx.Response(200, request=httpx.Request("POST", url), json=corpo)


def test_google_100_por_cento_fora_nao_gasta_o_orcamento_inteiro_e_termina_bloqueada_honesta(monkeypatch):
    memoria = _Memoria()
    cliente = _Fora()
    saida = _saida(paradas=_paradas_do_dia(12))
    resultado = _gerar(monkeypatch, memoria, saida=saida, depois_de_ligar=lambda: _usar_o_caminho_real_do_google(monkeypatch, cliente))

    orcamento = 12 * 4 + 20
    assert cliente.chamadas <= 8 + 4, cliente.chamadas  # K=8 consecutivas + as já em voo (concorrência 5); nunca o orçamento
    assert cliente.chamadas < orcamento // 4
    assert resultado.geracao.status_geracao == "bloqueada" and resultado.geracao.codigo_erro == "locais_nao_confirmados"
    assert resultado.completa is False and len(resultado.pendencias) == 12
    assert {p.motivo for p in resultado.pendencias} == {"google_indisponivel"}  # não consultadas: a retomada pode tentar de novo
    assert resultado.diagnostico.disjuntor_do_google_aberto is True
    assert "INCOMPLETO" in resultado.avisos[0]


def test_google_fora_nao_dispara_a_ia_de_recuperacao_nem_novas_rodadas(monkeypatch):
    from tests.test_t18_be_a2 import _substituidor

    memoria = _Memoria()
    cliente = _Fora()
    substituir = _substituidor([])
    _gerar(monkeypatch, memoria, saida=_saida(paradas=_paradas_do_dia(6)), substituir=substituir,
           depois_de_ligar=lambda: _usar_o_caminho_real_do_google(monkeypatch, cliente))
    assert substituir.chamadas == []  # pedir outra sugestão à IA com o Google fora só gastaria
    assert cliente.chamadas <= 8 + 4


# --- R1: troca de cidade com "Chegada a <cidade>" não inverte a janela do ponto da cidade de origem ------------------------------


def _dia_rio_paraty():
    return [
        _p(1, "Café da Manhã", "08:00:00", "09:00:00", "restaurante", cidade="Rio de Janeiro"),
        _p(2, "Cristo Redentor", "09:30:00", "11:00:00", cidade="Rio de Janeiro"),
        _p(3, "Deslocamento até Paraty", "11:30:00", "15:00:00", "deslocamento", cidade="Rio de Janeiro"),
        _p(4, "Chegada a Paraty", "15:00:00", "15:30:00", "chegada", cidade="Paraty"),
        _p(5, "Jantar em Paraty", "19:00:00", "20:30:00", "restaurante", cidade="Paraty"),
    ]


def _ponto_em(contexto, cidade):
    destino = contexto.destinos[0]
    ponto = destino.pontos[0].model_copy(update={"cidade": cidade})
    return contexto.model_copy(update={"destinos": [destino.model_copy(update={"pontos": [ponto]})]})


def test_r1_cristo_do_rio_as_09h30_permanece_no_dia_da_troca_para_paraty():
    contexto = _ponto_em(_contexto_de(), "Rio de Janeiro")
    saida = _saida(paradas=[{**_dia_rio_paraty()[0]}, {**_dia_rio_paraty()[1], "ref_do_ponto": "p1"}, *_dia_rio_paraty()[2:]])
    garantia = _garantia(contexto, saida)
    cristo = next(p for p in garantia.saida.candidato.dias[0].paradas if p.nome_da_parada == "Cristo Redentor")
    assert (cristo.hora_de_inicio, cristo.hora_de_fim) == (time(9, 30), time(11, 0))  # não foi retirado nem movido
    assert garantia.ajustes == [] and garantia.conflitos == [] and garantia.sem_janela == []


def test_r1_ponto_de_paraty_no_mesmo_dia_so_depois_da_chegada_a_paraty():
    contexto = _ponto_em(_contexto_de(), "Paraty")
    saida = _saida(paradas=[p for p in _dia_rio_paraty() if p["nome_da_parada"] != "Cristo Redentor"])  # o ponto (Paraty) foi omitido
    garantia = _garantia(contexto, saida)
    cristo = next(p for p in garantia.saida.candidato.dias[0].paradas if p.nome_da_parada == "Cristo Redentor")
    assert cristo.hora_de_inicio >= time(15, 30)


def test_r1_ultimo_dia_do_rio_nao_vira_sem_janela_por_causa_da_chegada_a_paraty():
    contexto = _ponto_em(_contexto_de(), "Rio de Janeiro")
    saida = _saida(paradas=[_dia_rio_paraty()[0], _dia_rio_paraty()[2], *_dia_rio_paraty()[3:]])  # o Cristo foi omitido pela IA
    garantia = _garantia(contexto, saida)
    assert garantia.sem_janela == [] and "p1" in garantia.incluidos
    cristo = next(p for p in garantia.saida.candidato.dias[0].paradas if p.nome_da_parada == "Cristo Redentor")
    assert cristo.hora_de_fim <= time(11, 30)  # antes do deslocamento para Paraty


# --- Rodada final do Tester -------------------------------------------------------------------------------------------------


_NOMES_DA_BAHIA = [
    "Elevador Lacerda", "Mercado Modelo", "Pelourinho", "Farol da Barra", "Igreja do Bonfim", "Museu de Arte Moderna da Bahia",
    "Forte de São Marcelo", "Solar do Unhão", "Dique do Tororó", "Passeio Público", "Parque da Cidade", "Praça Castro Alves",
]


@pytest.mark.parametrize("n", [5, 7, 10, 12])
def test_dia_com_muitos_obrigatorios_ignorados_pela_ia_nunca_vira_ponto_omitido(monkeypatch, n):
    """O Tester: ≥7 obrigatórios ignorados pela IA terminavam `ponto_omitido` SEM rascunho. Agora: rascunho + conflito."""

    from decimal import Decimal
    from uuid import uuid4

    from app.servicos.contexto_da_viagem import LugarDoContexto, PontoDoContexto
    from tests.test_ia_geracao_roteiro import _parada
    from tests.test_t18_be_a2 import _Memoria, _contexto_com_ponto, _gerar, _identificar

    base = _contexto_com_ponto()
    pontos = [
        PontoDoContexto(
            ordem=i, nome=_NOMES_DA_BAHIA[i - 1], place_id=f"t18-{i:08d}", texto=None, local="Salvador, BA", cidade="Salvador", pais="Brasil",
            lugar=LugarDoContexto(id=uuid4(), nome_do_lugar=_NOMES_DA_BAHIA[i - 1], endereco_completo="Rua", cidade="Salvador", pais="Brasil",
                                  sigla_do_pais="BR", latitude=Decimal("-12.97"), longitude=Decimal("-38.50")),
        )
        for i in range(1, n + 1)
    ]
    contexto = base.model_copy(update={"destinos": [base.destinos[0].model_copy(update={"pontos": pontos})]})
    sugestoes = []
    for i in range(1, 8):
        inicio = 480 + (i - 1) * 120
        sugestoes.append(_parada(ordem_no_dia=i, nome_da_parada=f"Sugestao {i}", tipo_da_parada="restaurante" if i % 3 == 0 else "atracao",
                                 hora_de_inicio=f"{inicio // 60:02d}:{inicio % 60:02d}:00", hora_de_fim=f"{(inicio + 105) // 60:02d}:{(inicio + 105) % 60:02d}:00"))
    _identificar(monkeypatch, {f"Sugestao {i}" for i in range(1, 8)} | set(_NOMES_DA_BAHIA))
    resultado = _gerar(monkeypatch, _Memoria(), contexto=contexto, saida=_saida(paradas=sugestoes))
    assert resultado.geracao.codigo_erro != "ponto_omitido"
    assert resultado.proposta is not None and resultado.geracao.id_proposta_gerada is not None  # a geração paga NÃO se perde
    incluidos = [o for o in resultado.obrigatorios if o.situacao == "incluido"]
    em_conflito = [o for o in resultado.obrigatorios if o.situacao == "em_conflito"]
    assert len(incluidos) + len(em_conflito) == n  # todo obrigatório aparece: incluído ou em conflito
    if em_conflito:
        assert resultado.geracao.status_geracao == "bloqueada" and resultado.geracao.codigo_erro == "ponto_obrigatorio_sem_janela"
        assert {c.ref for c in resultado.conflitos if c.codigo == "sem_janela"} == {o.ref for o in em_conflito}
        assert all(c.alternativas for c in resultado.conflitos if c.codigo == "sem_janela")
    else:
        assert resultado.geracao.status_geracao == "concluida"


def test_tipo_cru_do_google_nao_aparece_no_texto_e_horarios_saem_em_uma_linha():
    from app.ia.turno import LugarExibido, linhas_do_lugar
    from app.mapas.pesquisa import rotulo_do_tipo
    assert rotulo_do_tipo("tourist_attraction") == "ponto turístico" and rotulo_do_tipo("tipo_desconhecido_xyz") is None
    from app.servicos.recomendacoes import Candidato

    candidato = Candidato(numero=1, id_google="ChIJ-cafe-ouro-0001", nome="Cafe Ouro", endereco="Rua A, 1", cidade="Salvador", pais="Brasil",
                          categoria="tourist_attraction", latitude=None, longitude=None, avaliacao=4.5, quantidade_de_avaliacoes=10)
    semanas = tuple(f"{d}: 09:00 – 18:00" for d in ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"))
    linhas = linhas_do_lugar(LugarExibido(numero=1, candidato=candidato, horarios=semanas))
    texto = "\n".join(linhas)
    assert "tourist_attraction" not in texto and "ponto turístico" in texto
    assert len(linhas) == 3 and "todos os dias: 09:00 – 18:00" in texto  # título, nota, UMA linha de horário (não 7)


def test_lugar_do_ponto_de_outra_cidade_nao_e_ligado_a_parada():
    """Um critério só (POST = GET): o lugar que `lugar_valido_para_parada` recusaria não é ligado na gravação."""

    from decimal import Decimal
    from types import SimpleNamespace
    from uuid import uuid4

    from app.ia.orquestrador import _lugar_do_ponto_serve
    from app.servicos.contexto_da_viagem import LugarDoContexto

    contexto = _contexto_de()
    atividade = SimpleNamespace(cidade="Salvador", pais="Brasil", nome_da_parada="Farol da Barra", tipo_da_parada="atracao")
    longe = LugarDoContexto(id=uuid4(), nome_do_lugar="Farol da Barra", endereco_completo="Rua", cidade="Lauro de Freitas", pais="Brasil",
                            sigla_do_pais="BR", latitude=Decimal("-12.90"), longitude=Decimal("-38.32"))
    perto = longe.model_copy(update={"cidade": "Salvador", "latitude": Decimal("-13.01"), "longitude": Decimal("-38.53")})
    assert _lugar_do_ponto_serve(contexto, longe, atividade) is False
    assert _lugar_do_ponto_serve(contexto, perto, atividade) is True


def test_cf4_tipo_do_google_fora_do_dicionario_nao_aparece_em_ingles():
    from app.mapas.pesquisa import rotulo_do_tipo

    for cru in ("library", "stadium", "winery", "tipo_x"):
        assert rotulo_do_tipo(cru, estrito=True) is None
    assert rotulo_do_tipo("museum", estrito=True) == "museu"
    assert rotulo_do_tipo("Casa noturna") == "Casa noturna" and rotulo_do_tipo("tourist_attraction") == "ponto turístico"
    assert rotulo_do_tipo("library") is None


@pytest.mark.parametrize("n", [6, 7, 8, 9, 10, 12])
def test_ia_que_repete_pontos_como_parada_comum_nunca_os_perde_e_todo_em_conflito_tem_conflito(monkeypatch, n):
    """Achado A do Tester: a IA põe o ponto escolhido como parada comum (sem ref_do_ponto). Ela É o obrigatório: não cede,
    não é retirada como sugestão; e todo obrigatório `em_conflito` tem exatamente um conflito `sem_janela` com alternativas."""

    from decimal import Decimal
    from uuid import uuid4

    from app.servicos.contexto_da_viagem import LugarDoContexto, PontoDoContexto
    from tests.test_ia_geracao_roteiro import _parada
    from tests.test_t18_be_a2 import _Memoria, _contexto_com_ponto, _gerar, _identificar

    base = _contexto_com_ponto()
    pontos = [
        PontoDoContexto(
            ordem=i, nome=_NOMES_DA_BAHIA[i - 1], place_id=f"t18-{i:08d}", texto=None, local="Salvador, BA", cidade="Salvador", pais="Brasil",
            lugar=LugarDoContexto(id=uuid4(), nome_do_lugar=_NOMES_DA_BAHIA[i - 1], endereco_completo="Rua", cidade="Salvador", pais="Brasil",
                                  sigla_do_pais="BR", latitude=Decimal("-12.97"), longitude=Decimal("-38.50")),
        )
        for i in range(1, n + 1)
    ]
    contexto = base.model_copy(update={"destinos": [base.destinos[0].model_copy(update={"pontos": pontos})]})
    # 7 paradas: as 3 primeiras repetem pontos (sem ref); as outras são sugestões do ViaGen
    nomes = [_NOMES_DA_BAHIA[0], _NOMES_DA_BAHIA[1], _NOMES_DA_BAHIA[2], "Sugestao 4", "Sugestao 5", "Sugestao 6", "Sugestao 7"]
    sugestoes = []
    for i, nome in enumerate(nomes, start=1):
        inicio = 480 + (i - 1) * 120
        sugestoes.append(_parada(ordem_no_dia=i, nome_da_parada=nome, tipo_da_parada="restaurante" if i == 6 else "atracao",
                                 hora_de_inicio=f"{inicio // 60:02d}:{inicio % 60:02d}:00", hora_de_fim=f"{(inicio + 105) // 60:02d}:{(inicio + 105) % 60:02d}:00"))
    _identificar(monkeypatch, set(nomes) | set(_NOMES_DA_BAHIA))
    resultado = _gerar(monkeypatch, _Memoria(), contexto=contexto, saida=_saida(paradas=sugestoes))
    assert resultado.proposta is not None
    em_conflito = [o for o in resultado.obrigatorios if o.situacao == "em_conflito"]
    incluidos = [o for o in resultado.obrigatorios if o.situacao == "incluido"]
    assert len(incluidos) + len(em_conflito) == n
    sem_janela = [c for c in resultado.conflitos if c.codigo == "sem_janela"]
    assert len(em_conflito) == len(sem_janela) and {c.ref for c in sem_janela} == {o.ref for o in em_conflito}
    assert all(c.alternativas and c.ponto for c in sem_janela)
    # os três pontos que a IA já tinha posto continuam no roteiro e nenhum foi retirado como sugestão
    nomes_no_roteiro = {p.nome_da_parada for d in resultado.dias for p in d.paradas}
    assert set(_NOMES_DA_BAHIA[:3]) <= nomes_no_roteiro
    assert not any(a.nome in _NOMES_DA_BAHIA[:n] for a in resultado.ajustes)


def test_coordenada_do_ponto_vem_do_detalhe_do_google_quando_nao_ha_lugar_persistido():
    """B do Tester: viagem nova (ponto sem `Lugar`): a coordenada lida no detalhe do horário alimenta o conflito `distancia`."""

    from types import SimpleNamespace

    from app.ia.orquestrador import _Apoio, _coordenadas_conhecidas
    from app.mapas.cache import cache_de_coordenadas, limpar_caches_de_resolucao
    from app.mapas.pesquisa import _guardar_coordenada
    from app.servicos.pendencias import PontoObrigatorio

    limpar_caches_de_resolucao()
    try:
        _guardar_coordenada(SimpleNamespace(viagen_google_cache_segundos=60), "t18-ponto-1", {"latitude": -12.97, "longitude": -38.5})
        _guardar_coordenada(SimpleNamespace(viagen_google_cache_segundos=60), "t18-ponto-2", {"latitude": 200, "longitude": 0})  # inválida
        assert cache_de_coordenadas.obter("t18-ponto-1") == (-12.97, -38.5) and cache_de_coordenadas.obter("t18-ponto-2") is None
        ponto = PontoObrigatorio(ref="p1", nome="Farol da Barra", id_google="t18-ponto-1", id_do_destino=None, cidade="Salvador", pais="Brasil",
                                 latitude=None, longitude=None)
        saida = _saida(paradas=[_p(1, "Farol da Barra", "09:00:00", "11:00:00")])
        saida.candidato.dias[0].paradas[0] = saida.candidato.dias[0].paradas[0].model_copy(update={"ref_do_ponto": "p1"})
        conhecidas = _coordenadas_conhecidas(saida, _Apoio(), [ponto])
        assert conhecidas == {(1, "farol da barra"): (-12.97, -38.5)}
    finally:
        limpar_caches_de_resolucao()


# --- 5-1 (Revisor): ref espúria da IA não pode impedir o reconhecimento do ponto verdadeiro ----------------------------------


def _contexto_com_dois_pontos():
    from app.servicos.contexto_da_viagem import PontoDoContexto

    contexto = _contexto_de()
    destino = contexto.destinos[0]
    primeiro = destino.pontos[0]
    segundo = PontoDoContexto(ordem=2, nome="Museu do Amanhã", place_id="t18-museu-0002", texto=None, local="Salvador, BA", cidade="Salvador",
                              pais="Brasil", lugar=None)
    return contexto.model_copy(update={"destinos": [destino.model_copy(update={"pontos": [primeiro, segundo]})]})


def _dia_cheio(refs_espurias):
    paradas = [
        _p(1, "Cristo Redentor", "08:00:00", "10:00:00"),
        _p(2, "Escadaria Selarón", "10:00:00", "12:00:00"),
        _p(3, "Almoço no Aprazível", "12:00:00", "14:00:00", "restaurante"),
        _p(4, "Parque Lage", "14:00:00", "22:00:00"),
    ]
    for indice, ref in refs_espurias.items():
        paradas[indice] = {**paradas[indice], "ref_do_ponto": ref} if isinstance(paradas[indice], dict) else paradas[indice].model_copy(update={"ref_do_ponto": ref})
    return paradas


@pytest.mark.parametrize("espurias", [{2: "p1"}, {2: "p1", 3: "p2"}])
def test_5_1_ref_espuria_nao_faz_o_ponto_verdadeiro_virar_cedente(espurias):
    contexto = _contexto_com_dois_pontos()
    garantia = _garantia(contexto, _saida(paradas=_dia_cheio(espurias)))
    paradas = garantia.saida.candidato.dias[0].paradas
    cristo = next(p for p in paradas if p.nome_da_parada == "Cristo Redentor")
    assert cristo.ref_do_ponto == "p1"  # reconhecido como o ponto, mesmo com a ref espúria noutra parada
    assert "Cristo Redentor" not in [a.nome for a in garantia.ajustes]
    assert "p1" in garantia.incluidos
    if garantia.ajustes:  # quem cede é uma sugestão do ViaGen
        assert garantia.ajustes[0].nome in {"Escadaria Selarón", "Parque Lage"}
    # o almoço (ref espúria) continua no roteiro
    assert any(p.nome_da_parada == "Almoço no Aprazível" for p in paradas)


def test_5_1_cedente_nunca_e_parada_com_nome_de_ponto_mesmo_sem_ref():
    from app.ia.obrigatorios import _escolher_cedente

    saida = _saida(paradas=[_p(1, "Cristo Redentor", "08:00:00", "10:00:00"), _p(2, "Escadaria Selarón", "10:00:00", "12:00:00")])
    dia = saida.candidato.dias[0]
    assert _escolher_cedente(dia, protegidos={"cristo redentor"}).nome_da_parada == "Escadaria Selarón"
    assert _escolher_cedente(dia, protegidos={"cristo redentor", "escadaria selaron"}) is None


# --- 5-2: coerência de nome ignora palavras de categoria -------------------------------------------------------------------


@pytest.mark.parametrize("ia,lugar", [
    ("Parque Lage", "Parque do Flamengo"),
    ("Praia de Ipanema", "Praia de Copacabana"),
    ("Museu Nacional", "Museu do Amanhã"),
    ("Museu", "Museu do Amanhã"),
])
def test_5_2_so_a_categoria_em_comum_nao_e_coerente(ia, lugar):
    from app.ia.obrigatorios import nome_coerente

    assert nome_coerente(ia, lugar) is False and nome_coerente(ia, lugar, 0.8) is False


@pytest.mark.parametrize("ia,lugar,minimo", [
    ("Almoço no Aprazível", "Restaurante Aprazível", 0.8),
    ("Visita ao Cristo Redentor", "Cristo Redentor", 0.5),
    ("Cristo Redentor e Corcovado", "Cristo Redentor", 0.5),
    ("Museu de Arte Moderna", "Museu de Arte Moderna da Bahia", 0.5),
])
def test_5_2_nomes_que_designam_o_mesmo_lugar_sao_coerentes(ia, lugar, minimo):
    from app.ia.obrigatorios import nome_coerente

    assert nome_coerente(ia, lugar, minimo) is True


def test_5_2_nome_exato_do_ponto_tem_prioridade_sobre_ref_fraca():
    contexto = _contexto_de()
    saida = _saida(paradas=[
        _parada(ordem_no_dia=1, nome_da_parada="Cristo Redentor", hora_de_inicio="09:00:00", hora_de_fim="11:00:00", tipo_da_parada="atracao", cidade="Salvador"),
        _parada(ordem_no_dia=2, nome_da_parada="Visita ao Cristo Redentor", hora_de_inicio="14:00:00", hora_de_fim="15:00:00", tipo_da_parada="atracao",
                cidade="Salvador", ref_do_ponto="p1"),
    ])
    obrigatorios = pontos_do_contexto(contexto)
    paradas = aplicar_refs_de_pontos(saida, obrigatorios).candidato.dias[0].paradas
    assert [p.ref_do_ponto for p in paradas] == ["p1", None]


def test_viagem_de_um_dia_nao_oferece_mover_para_o_proprio_dia():
    contexto = _contexto_de()
    cheio = _saida(paradas=[_p(1, "Almoço A", "07:00:00", "13:00:00", "restaurante"), _p(2, "Jantar B", "13:00:00", "22:00:00", "restaurante")])
    garantia = _garantia(_contexto_com_dois_pontos(), cheio)
    conflitos = [c for c in garantia.conflitos if c.codigo == "sem_janela"]
    assert conflitos  # o dia cheio de sugestões e pontos que não cabem produz conflito
    for conflito in conflitos:
        tipos = [a.tipo for a in conflito.alternativas]
        assert "mover_para_dia" not in tipos and "escolher_pontos" in tipos
        assert tipos.count("aumentar_dias") == 1 and conflito.alternativas


# --- R6-1/2/3: alternativas só do destino do ponto, texto coerente, sem parada com nome de ponto -----------------------------


def test_r6_1_2_um_dia_no_destino_com_outra_cidade_oferece_so_o_que_se_aplica():
    from app.ia.obrigatorios import _conflito_sem_janela

    rio = _saida(paradas=[_p(1, "Almoço", "07:00:00", "13:00:00", "restaurante"), _p(2, "Jantar", "13:00:00", "22:00:00", "restaurante")])
    paraty = _saida(paradas=[_p(1, "Trilha", "09:00:00", "11:00:00", cidade="Paraty")]).candidato.dias[0].model_copy(update={"numero_do_dia": 2})
    saida = rio.model_copy(update={"candidato": rio.candidato.model_copy(update={"dias": [*rio.candidato.dias, paraty]})})
    ponto = pontos_do_contexto(_contexto_de())[0]
    conflito = _conflito_sem_janela(ponto, [saida.candidato.dias[0]], saida)  # o destino do ponto só tem o dia 1
    tipos = [a.tipo for a in conflito.alternativas]
    assert "mover_para_dia" not in tipos and set(tipos) == {"aumentar_dias", "escolher_pontos"}
    assert "em qual dia" not in conflito.explicacao and "sugestão" not in conflito.explicacao and "ampliar a viagem" in conflito.explicacao


def test_r6_2_texto_com_varios_dias_cita_dia_e_sugestao():
    from app.ia.obrigatorios import _conflito_sem_janela

    saida = _saida(paradas=[_p(1, "Sugestão A", "08:00:00", "12:00:00")])
    dias = [saida.candidato.dias[0], saida.candidato.dias[0].model_copy(update={"numero_do_dia": 2})]
    ponto = pontos_do_contexto(_contexto_de())[0]
    conflito = _conflito_sem_janela(ponto, dias, saida)
    assert {"mover_para_dia", "trocar_sugestao", "escolher_pontos"} <= {a.tipo for a in conflito.alternativas}
    assert "em qual dia" in conflito.explicacao and "qual sugestão" in conflito.explicacao


def test_r6_3_trocar_sugestao_nunca_lista_parada_com_nome_de_ponto():
    from app.ia.obrigatorios import _conflito_sem_janela

    saida = _saida(paradas=[_p(1, "Cristo Redentor", "08:00:00", "12:00:00"), _p(2, "Sugestão B", "12:00:00", "15:00:00")])
    ponto = pontos_do_contexto(_contexto_com_dois_pontos())[1]
    conflito = _conflito_sem_janela(ponto, [saida.candidato.dias[0]], saida, {"cristo redentor", "museu do amanha"})
    nomes = [a.nome_da_parada for a in conflito.alternativas if a.tipo == "trocar_sugestao"]
    assert nomes == ["Sugestão B"]
