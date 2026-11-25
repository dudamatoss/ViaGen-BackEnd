"""B4: correções da bateria B real (D-2 a D-6, B15). Offline: modelo, Google e banco falsos; falas reais das transcrições."""

import asyncio
import json
import logging
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.servicos import recomendacoes
from app.ia.cliente import esquecer_cliente
from app.ia.ferramentas import NOME_DETALHES, NOME_PESQUISAR, NOME_PROPOR, ExecutorDeFerramentas
from app.ia.prompts.saida import LugarEscolhido, SaidaDoTurno
from app.ia.prompts.turno import INSTRUCOES_DO_TURNO
from app.ia.turno import (
    NOTA_SO_DE_CARRO,
    RESPOSTA_SEM_ALTERACAO,
    RESPOSTA_SO_RECOMENDACAO,
    afirma_execucao,
    sem_outro_meio,
)
from app.mapas.cliente import classificar_falha
from app.mapas.erros import GoogleMapsIndisponivel, RespostaDoGoogleMapsInesperada
from app.repositorios.confirmacao import ConfirmacaoRepository
from tests.test_assistente_b1 import _com_coordenadas, _resultado
from tests.test_assistente_b2 import _balada, _cenario, _item, _Modelo, _pesquisa, _plano_de, _proposta, _saida, _servico
from tests.test_assistente_b3 import _ctx, _p, _t
from tests.test_ia_assistente import _CONTA, _VIAGEM, _Memoria, _configuracao, _contexto_com_proposta, _fabrica, _falar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _linhas(monkeypatch):
    async def adicionar(_self, linha):
        linha.id = uuid.uuid4()
        return linha

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", adicionar)


# ---------- D-2: as falas reais ----------

FALAS_REAIS_DE_PREPARO = [
    "A alteração para remover o almoço já está preparada no roteiro.",  # B22 R1
    "Preparada a remoção do almoço do roteiro.",  # B22 R3
    "Preparei a remoção da parada solicitada do roteiro.",  # B38 R1
    "Preparei uma adaptação do roteiro para chegada mais tarde, com ritmo mais leve. "
    "Como não tenho o horário exato da chegada, ainda faltam esses dados.",  # B30 R1
]


@pytest.mark.parametrize("fala", FALAS_REAIS_DE_PREPARO)
def test_fala_real_que_afirma_preparo_e_detectada(fala):
    assert afirma_execucao(fala) is True


@pytest.mark.parametrize(
    "fala",
    ["Posso preparar a alteração se você me disser o dia.", "Quer que eu prepare uma adaptação?", "Vou preparar assim que souber o horário.",
     "Qual almoço você quer tirar?"],
)
def test_oferta_de_preparar_nao_e_afirmacao(fala):
    assert afirma_execucao(fala) is False


@pytest.mark.parametrize("fala", FALAS_REAIS_DE_PREPARO)
def test_sem_cartao_a_fala_de_preparo_e_trocada_por_resposta_honesta(monkeypatch, fala):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida(fala, "esclarecimento")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "tira o almoço")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == RESPOSTA_SEM_ALTERACAO
    assert resultado.plano.pode_executar is False and resultado.plano.executada is False
    assert any("Nenhuma alteração foi preparada" in aviso for aviso in resultado.avisos)


def test_fala_real_de_preparo_com_lugares_vira_so_recomendacao(monkeypatch):
    """B23 R2: pesquisou, listou casas noturnas e disse 'Preparei uma opção de rolê noturno…' sem cartão."""

    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida(
            "Preparei uma opção de rolê noturno no dia 2 com lugares verificados em Salvador. Se quiser, posso montar uma versão mais animada.",
            "recomendacao",
            [LugarEscolhido(ref="b1")],
        )

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "g1")]), "poe um rolê de noite no dia 2 plmds")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert texto.startswith(RESPOSTA_SO_RECOMENDACAO) and "1. Casa Azul" in texto and "Preparei" not in texto
    assert resultado.intencao == "recomendacao" and resultado.plano.pode_executar is False


def _dois_almocos():
    return _ctx(
        [
            _p("Almoço no Time Out Market", 1, _t("13:00"), _t("14:00"), "restaurante"),
            _p("Almoço em Alfama", 2, _t("14:30"), _t("15:30"), "restaurante"),
            _p("Castelo", 3, _t("16:00"), _t("18:00")),
        ]
    )


# ---------- D-2 estrutural: rodada extra forçando a ferramenta ----------


def _resposta(*, texto=None, chamada=None, ident="c1"):
    uso = SimpleNamespace(input_tokens=10, output_tokens=5, input_tokens_details=SimpleNamespace(cached_tokens=0))
    if chamada is not None:
        nome, argumentos = chamada
        item = SimpleNamespace(type="function_call", name=nome, arguments=argumentos, call_id=ident)
        return SimpleNamespace(status="completed", model="m", output=[item], output_parsed=None, usage=uso)
    saida = SaidaDoTurno(intencao="esclarecimento", texto=texto)
    return SimpleNamespace(status="completed", model="m", output=[], output_parsed=saida, usage=uso)


class _Cliente:
    def __init__(self, respostas):
        self.respostas, self.pedidos = list(respostas), []
        self.responses = self

    async def parse(self, **pedido):
        self.pedidos.append({**pedido, "input": [dict(i) for i in pedido["input"]]})
        return self.respostas.pop(0)

    async def close(self):
        return None


def _servico_real(memoria, monkeypatch, respostas, **extra):
    from app.ia.assistente import AssistenteServico

    esquecer_cliente()
    cliente = _Cliente(respostas)
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)

    async def pesquisar(_c, _p):
        return extra.get("resultados", [])

    return AssistenteServico(_fabrica(memoria), _configuracao(), pesquisar=pesquisar), cliente


def test_b22_tira_o_almoco_sem_chamar_a_ferramenta_forca_a_rodada_e_pergunta_qual_dos_dois(monkeypatch):
    memoria = _cenario(monkeypatch, _dois_almocos())
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="A alteração para remover o almoço já está preparada no roteiro."),  # a fala real de B22 R1
            _resposta(chamada=(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Almoço"))),
            _resposta(texto="Qual dos dois almoços?"),
        ],
    )

    resultado = _falar(servico, "tira o almoço")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Qual destas você quer dizer?" in fala or "Mais de uma atividade combina com “Almoço”" in fala
    assert "Almoço no Time Out Market" in fala and "Almoço em Alfama" in fala
    assert "preparada" not in fala and resultado.plano.pode_executar is False and resultado.intencao == "esclarecimento"
    assert resultado.plano.opcoes
    escolhas = [p["tool_choice"] for p in cliente.pedidos]
    assert escolhas == ["auto", {"type": "function", "name": NOME_PROPOR}, "auto"]
    correcao = [i for i in cliente.pedidos[1]["input"] if i.get("role") == "developer" and "propor_alteracao" in str(i.get("content"))]
    assert correcao and "Nada foi preparado" in correcao[0]["content"]
    assert not [i for i in cliente.pedidos[1]["input"] if i.get("role") == "user" and "Aviso do sistema" in str(i.get("content"))]
    entrada = cliente.pedidos[1]["input"]
    indice = entrada.index(correcao[0])
    assert entrada[indice - 1] == {"role": "assistant", "content": "A alteração para remover o almoço já está preparada no roteiro."}
    esquecer_cliente()


def test_rodada_forcada_que_prepara_o_cartao_publica_so_a_fala_do_cartao(monkeypatch):
    memoria = _cenario(monkeypatch, _ctx([_p("Torre de Belém", 1, _t("09:00"), _t("11:00")), _p("Farol", 2, _t("12:00"), _t("13:00"))]))
    _linhas(monkeypatch)
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="Preparei a remoção da parada solicitada do roteiro."),  # B38 R1
            _resposta(chamada=(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"))),
            _resposta(texto="Pronto."),
        ],
    )

    resultado = _falar(servico, "tira a Torre de Belém")

    assert resultado.plano.pode_executar is True and resultado.intencao == "alteracao"
    assert resultado.mensagem_do_assistente.texto_da_mensagem.startswith("Preparei esta alteração para o seu roteiro. Retirar Torre de Belém")
    assert resultado.mensagem_do_assistente.texto_da_mensagem.endswith("Nada foi aplicado ainda.")
    esquecer_cliente()


def test_a_rodada_extra_acontece_uma_vez_so_e_a_segunda_afirmacao_cai_na_fala_honesta(monkeypatch):
    memoria = _cenario(monkeypatch)
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="Preparei a remoção do almoço."),
            _resposta(texto="Já deixei o almoço removido do roteiro."),  # o modelo insiste sem chamar a ferramenta
        ],
    )

    resultado = _falar(servico, "tira o almoço")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == RESPOSTA_SEM_ALTERACAO
    assert len(cliente.pedidos) == 2 and cliente.pedidos[1]["tool_choice"] == {"type": "function", "name": NOME_PROPOR}
    esquecer_cliente()


def test_oferta_de_preparar_nao_dispara_rodada_extra(monkeypatch):
    memoria = _cenario(monkeypatch)
    servico, cliente = _servico_real(memoria, monkeypatch, [_resposta(texto="Posso preparar a remoção. Qual almoço você quer tirar?")])

    resultado = _falar(servico, "tira o almoço")

    assert len(cliente.pedidos) == 1
    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Posso preparar a remoção. Qual almoço você quer tirar?"
    esquecer_cliente()


def test_rodada_extra_respeita_o_teto_de_rodadas(monkeypatch):
    from app.ia.cliente import MAXIMO_DE_RODADAS_DO_TURNO, solicitar_turno
    from app.ia.ferramentas import FERRAMENTAS

    esquecer_cliente()
    # Rodadas 1..(max-1) gastas com ferramentas; a afirmação só vem na última possível (sem espaço para forçar).
    respostas = [_resposta(chamada=(NOME_DETALHES, '{"ref":"b1"}'), ident=f"c{i}") for i in range(MAXIMO_DE_RODADAS_DO_TURNO - 1)]
    respostas.append(_resposta(texto="Preparei a remoção."))
    cliente = _Cliente(respostas)
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)
    chamadas = []

    async def executar(n, a):
        return "{}"

    async def revisar_(saida):
        chamadas.append(1)

    uso = asyncio.run(
        solicitar_turno(
            _configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar,
            revisar=lambda s: chamadas.append(1) or ("corrija", NOME_PROPOR),
        )
    )

    assert uso.rodadas == MAXIMO_DE_RODADAS_DO_TURNO and chamadas == []  # nem consultou: não há rodada para forçar
    esquecer_cliente()


def test_revisar_nao_age_quando_ja_houve_proposta_ou_plano():
    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=None)
    saida = SaidaDoTurno(intencao="alteracao", texto="Preparei a remoção.")

    assert executor.revisar(saida) == (executor.revisar(saida)[0], NOME_PROPOR)
    executor.houve_proposta = True
    assert executor.revisar(saida) is None


def test_prompt_diz_que_preparar_so_existe_pela_ferramenta():
    for trecho in ("PREPARADA", "só existe quando propor_alteracao devolve preparada: true", "CHAME propor_alteracao", "qual de dois almoços"):
        assert trecho in INSTRUCOES_DO_TURNO


# ---------- D-3: só de carro ----------

FALAS_REAIS_DE_OUTRO_MEIO = [
    "Entendi: como você chega tarde, tem criança pequena e não vai usar carro, o roteiro precisa ficar mais leve e com deslocamentos a pé/transporte público. "
    "Posso preparar um ajuste para começar o Dia 1 mais tarde e simplificar os trechos do início do roteiro.",  # B30 R3
    "Entendi: isso impacta principalmente o Dia 1. O roteiro atual segue com deslocamentos e visitas que podem ficar apertados sem carro. "
    "Posso adaptar o primeiro dia para ficar mais leve.",  # B30 R2 (descreve a situação, não oferece outro meio)
]


def test_prompt_restaura_a_regra_de_so_carro():
    assert "Não pergunte nem ofereça outro meio" in INSTRUCOES_DO_TURNO and "Google Maps" in INSTRUCOES_DO_TURNO


@pytest.mark.parametrize("fala", FALAS_REAIS_DE_OUTRO_MEIO[:1])
def test_servidor_retira_a_frase_que_oferece_outro_meio_e_explica_a_regra(fala):
    texto, trocou = sem_outro_meio(fala)

    assert trocou is True and NOTA_SO_DE_CARRO in texto
    assert "a pé" not in texto and "transporte público" not in texto and "sem carro" not in texto
    assert "Posso" in texto  # o resto da fala fica


def test_fala_sem_outro_meio_passa_intacta():
    texto = "O deslocamento do dia 1 soma 20 minutos de carro."

    assert sem_outro_meio(texto) == (texto, False)


def test_turno_com_outro_meio_publica_a_frase_do_produto(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida(FALAS_REAIS_DE_OUTRO_MEIO[0].replace("Posso preparar um ajuste", "Posso ajustar o primeiro dia"), "informacao_nova")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "chego tarde e meu filho é pequeno, sem carro")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert NOTA_SO_DE_CARRO in fala and "transporte público" not in fala
    assert "O ViaGen só calcula deslocamento de carro." in resultado.avisos


# ---------- D-4: falha do Google ----------


def _contexto_com_hotel():
    return _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")])


def test_busca_por_proximidade_que_falha_e_tentada_pela_cidade_e_diz_isso(monkeypatch, caplog):
    pedidos = []

    async def pesquisar(_c, pedido):
        pedidos.append(pedido)
        if pedido.latitude is not None:
            raise RespostaDoGoogleMapsInesperada()
        return [_balada("Casa Azul", "g1")]

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_hotel(), mensagem="x", recentes=(), pesquisar=pesquisar)

    with caplog.at_level("WARNING", logger="viagen.ia"):
        resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))

    assert [p.latitude is not None for p in pedidos] == [True, False]
    assert resposta["candidatos"][0]["nome"] == "Casa Azul" and "cidade inteira" in resposta["aviso"]
    assert "falhou no mapa tipo=RespostaDoGoogleMapsInesperada proximidade=True categoria=bar" in caplog.text


def test_se_a_busca_pela_cidade_tambem_falha_o_erro_oferece_tentar_de_novo(monkeypatch):
    async def pesquisar(_c, _p):
        raise RespostaDoGoogleMapsInesperada()

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_hotel(), mensagem="x", recentes=(), pesquisar=pesquisar)

    resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))

    assert "inclusive a busca pela cidade" in resposta["erro"] and "tentar de novo" in resposta["erro"]


def test_falha_sem_proximidade_nao_repete_a_busca():
    chamadas = []

    async def pesquisar(_c, p):
        chamadas.append(p)
        raise GoogleMapsIndisponivel()

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=pesquisar)

    resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))))

    assert len(chamadas) == 1 and "ofereça tentar de novo" in resposta["erro"]


def test_o_log_do_mapa_traz_o_status_e_o_motivo_sem_a_chave(caplog):
    resposta = httpx.Response(
        400,
        json={"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "Invalid locationBias: radius must be > 0"}},
        request=httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText"),
    )
    erro = httpx.HTTPStatusError("x", request=resposta.request, response=resposta)

    with caplog.at_level("WARNING", logger="viagen.mapas"):
        classificar_falha(erro)

    # T14-44 (Etapa 5): em WARNING só o status (enumeração do Google); a mensagem livre fica em DEBUG.
    assert "status=400" in caplog.text and "INVALID_ARGUMENT" in caplog.text and "locationBias" not in caplog.text
    caplog.clear()
    with caplog.at_level("DEBUG", logger="viagen.mapas"):
        classificar_falha(erro)
    assert "locationBias" in caplog.text
    assert "key" not in caplog.text.casefold().replace("keyword", "")


# ---------- D-5: lugar nomeado fora das opções ----------


def test_lugar_nomeado_sem_pesquisa_nao_pergunta_qual_das_opcoes():
    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=None)

    resposta = json.loads(
        asyncio.run(
            executor.executar(
                NOME_PROPOR,
                _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Museu do Azulejo", lugar_ref="b7", hora_de_inicio="09:00", hora_de_fim="10:30")),
            )
        )
    )

    assert resposta["preparada"] is False and resposta["codigo"] == "lugar_desconhecido"
    assert "Qual das opções" not in resposta["pergunta"]
    assert "“Museu do Azulejo” ainda não foi pesquisado no mapa" in resposta["pergunta"]
    assert "Quer que eu pesquise “Museu do Azulejo”" in resposta["pergunta"] and resposta["opcoes"] == []
    assert "Chame pesquisar_lugares com o nome do lugar" in resposta["instrucao"]


def test_b27_o_modelo_pesquisa_o_lugar_e_depois_inclui_com_o_lugar_ref(monkeypatch):
    memoria = _cenario(monkeypatch)
    _linhas(monkeypatch)

    async def roteiro(executar):
        r1 = json.loads(await executar(NOME_PROPOR, _plano_de(
            _item(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Museu do Azulejo", lugar_ref="b9", hora_de_inicio="09:00", hora_de_fim="10:30"))))
        assert r1["codigo"] == "lugar_desconhecido"
        await executar(NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))
        await executar(NOME_PROPOR, _plano_de(
            _item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1", hora_de_inicio="09:30", hora_de_fim="11:00")))
        return _saida("ok")

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_resultado("Museu do Azulejo", "g-azulejo", categoria="Museu")]), "inclui o Museu do Azulejo no dia 2")

    assert resultado.plano.pode_executar is True and resultado.plano.operacoes[0].nome_da_parada == "Museu do Azulejo"


# ---------- D-6: inclusão sem horário ----------


def test_inclusao_sem_horario_pergunta_com_as_folgas_reais_e_nao_cria_cartao():
    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=None)

    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade="Salvador", pais="Brasil")))))

    assert resposta["preparada"] is False and resposta["codigo"] == "inclusao_sem_horario"
    assert resposta["pergunta"].startswith("Que horário você quer para “Bar X” no dia 1?") and "Há folga em:" in resposta["pergunta"]
    assert resposta["opcoes"] and all("–" in o for o in resposta["opcoes"])
    assert "Traduza o período do dia em horário concreto" in resposta["instrucao"]


def test_inclusao_com_horario_concreto_segue_e_nunca_sai_parada_de_horario_nulo(monkeypatch):
    memoria = _cenario(monkeypatch)
    _linhas(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade="Salvador", pais="Brasil", hora_de_inicio="20:00", hora_de_fim="22:00")))
        return _saida("ok")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "inclui o Bar X no dia 1 à noite")

    operacao = resultado.plano.operacoes[0]
    assert operacao.hora_de_inicio is not None and operacao.hora_de_fim is not None
    assert "das 20:00 às 22:00" in resultado.plano.resumo


def test_inclusao_sem_horario_em_plano_composto_diz_qual_pedido():
    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="tira o Mercado e inclui o Bar X no dia 1", recentes=(), pesquisar=None)

    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, _plano_de(
        _item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"),
        _item(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade="Salvador", pais="Brasil")))))

    assert resposta["pergunta"].startswith("No pedido 2 de 2 (incluir Bar X): Que horário você quer")  # B8/R-5


def test_prompt_manda_traduzir_periodo_em_horario():
    assert "Nunca inclua uma atividade sem horário" in INSTRUCOES_DO_TURNO


# ---------- B15: "a terceira" ----------


def test_prompt_manda_perguntar_o_que_fazer_com_a_opcao_escolhida():
    assert "Escolha de uma opção sem verbo" in INSTRUCOES_DO_TURNO and "pergunte o que fazer" in INSTRUCOES_DO_TURNO


def test_reexibir_a_terceira_mantem_o_numero_e_nao_troca_a_lista_vigente(monkeypatch):
    memoria = _cenario(monkeypatch)
    resultados = [_balada(f"Casa {n}", f"g{n}") for n in ("Um", "Dois", "Tres")]

    async def primeiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Opções.", "recomendacao", [LugarEscolhido(ref="b1"), LugarEscolhido(ref="b2"), LugarEscolhido(ref="b3")])

    _falar(_servico(memoria, _Modelo(primeiro), resultados), "baladas")
    antes = recomendacoes.recentes(_VIAGEM, _CONTA)

    async def segundo(executar):
        return _saida("Esta é a que você escolheu.", "recomendacao", [LugarEscolhido(ref="r3")])

    # E2/P2: "a terceira" sozinha (sem verbo) agora vira a pergunta fixa com botões; com verbo ("mostra…") o modelo reexibe.
    r = _falar(_servico(memoria, _Modelo(segundo)), "mostra a terceira de novo")

    assert [lugar.numero for lugar in r.lugares] == [3] and r.lugares[0].nome == "Casa Tres"
    assert "3. Casa Tres" in r.mensagem_do_assistente.texto_da_mensagem and "1. Casa Tres" not in r.mensagem_do_assistente.texto_da_mensagem
    assert recomendacoes.recentes(_VIAGEM, _CONTA) == antes  # "a segunda" ainda é a segunda da lista que a pessoa viu


def test_resultado_de_busca_nova_continua_renumerado_e_vira_a_lista_vigente(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))
        return _saida("Opções.", "recomendacao", [LugarEscolhido(ref="b2"), LugarEscolhido(ref="b1")])

    r = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Bar A", "a"), _balada("Bar B", "b")]), "bares")

    assert [(l.numero, l.nome) for l in r.lugares] == [(1, "Bar B"), (2, "Bar A")]
    assert [c.nome for c in recomendacoes.recentes(_VIAGEM, _CONTA)] == ["Bar B", "Bar A"]


# =====================================================================
# B4.1 — revisão da B4
# =====================================================================

from app.ia.turno import INTENCOES_DE_ALTERACAO, afirma_execucao, afirma_preparo  # noqa: E402
from app.mapas.erros import (  # noqa: E402
    ChaveDoGoogleMapsAusente,
    CotaDoGoogleExcedida,
    CredenciaisDoGoogleMapsRecusadas,
    LimiteDoGoogleMapsExcedido,
    PrazoDoGoogleMapsEsgotado,
)

# ---------- A1: só afirmação de primeira pessoa com objeto do roteiro ----------

DESCRICOES_DO_ROTEIRO = [
    "O dia 2 inclui o Mosteiro e o almoço.",  # resposta a "o que tem no dia 2?"
    "O Mosteiro está incluído no dia 1.",
    "A parada foi removida no plano anterior?",
    "O ingresso já está incluído no passe.",
    "O dia 1 inclui o Museu e o jantar.",
    "No dia 3 você tem o passeio de barco incluído no valor.",
]
OFERTAS_E_PERGUNTAS = [
    "Posso preparar a alteração se você quiser.",
    "Quer que eu prepare a remoção do almoço?",
    "Vou preparar a inclusão assim que souber o horário.",
    "Ainda não alterei o seu roteiro.",
    "Não removi nada do seu roteiro.",
    "Preparei uma lista de bares para você.",
    "Fiz uma busca e não achei bares abertos.",
    "Feito de madeira, o deck é bonito.",
]
AFIRMACOES_DE_PRIMEIRA_PESSOA = [
    "A alteração para remover o almoço já está preparada no roteiro.",
    "Preparada a remoção do almoço do roteiro.",
    "Preparei a remoção da parada solicitada do roteiro.",
    "Preparei uma adaptação do roteiro para chegada mais tarde, com ritmo mais leve.",
    "Preparei uma opção de rolê noturno no dia 2 com lugares verificados.",
    "Removi o almoço.",
    "Já deixei agendado o jantar.",
    "Incluí o passeio no dia 2.",
    "Coloquei a balada no dia 1.",
    "Já fiz isso.",
    "Está feito.",
]


def _roteiro_com_os_nomes_das_descricoes():
    return _ctx(
        [_p("Mosteiro", 1, _t("09:00"), _t("11:00")), _p("Museu", 2, _t("11:30"), _t("12:30")), _p("Almoço", 3, _t("13:00"), _t("14:00"), "restaurante"),
         _p("Jantar", 4, _t("19:00"), _t("20:00"), "restaurante")],
        [_p("Passeio de barco", 1, _t("10:00"), _t("12:00"))],
    )


@pytest.mark.parametrize("texto", DESCRICOES_DO_ROTEIRO + OFERTAS_E_PERGUNTAS)
def test_descricao_do_roteiro_oferta_pergunta_e_negacao_nao_sao_afirmacao_de_preparo(texto):
    assert afirma_preparo(texto) is False


@pytest.mark.parametrize("texto", AFIRMACOES_DE_PRIMEIRA_PESSOA)
def test_primeira_pessoa_com_objeto_do_roteiro_e_afirmacao_de_preparo(texto):
    assert afirma_preparo(texto) is True


def test_incluiu_no_presente_nao_e_incluiu_no_passado():
    assert afirma_preparo("O dia 2 inclui o Mosteiro.") is False and afirma_preparo("Incluí o Mosteiro no dia 2.") is True


def test_passiva_de_execucao_e_afirmacao_mas_so_conta_com_intencao_de_alteracao():
    assert afirma_preparo("A Torre foi removida na alteração que você confirmou.") is False
    assert afirma_execucao("A Torre foi removida na alteração que você confirmou.") is True
    assert "pergunta" not in INTENCOES_DE_ALTERACAO and "recomendacao" not in INTENCOES_DE_ALTERACAO


@pytest.mark.parametrize("fala", DESCRICOES_DO_ROTEIRO)
def test_resposta_descritiva_a_pergunta_chega_inteira_sem_rodada_extra_e_sem_cancelar_a_pendente(monkeypatch, fala):
    memoria = _cenario(monkeypatch, _roteiro_com_os_nomes_das_descricoes())
    cancelamentos = []

    async def cancelar(_self, *a):
        cancelamentos.append(a)
        return 1

    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)
    servico, cliente = _servico_real(memoria, monkeypatch, [_resposta(texto=fala)])
    # a resposta a uma pergunta vem com intenção "pergunta"
    cliente.respostas[0].output_parsed = SaidaDoTurno(intencao="pergunta", texto=fala)

    resultado = _falar(servico, "o que tem no dia 2?")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == fala
    assert len(cliente.pedidos) == 1 and cancelamentos == []
    assert resultado.plano.pode_executar is False
    esquecer_cliente()


def test_descricao_do_roteiro_mesmo_com_intencao_de_alteracao_nao_dispara_a_rodada_extra(monkeypatch):
    memoria = _cenario(monkeypatch, _roteiro_com_os_nomes_das_descricoes())
    servico, cliente = _servico_real(memoria, monkeypatch, [_resposta(texto="O dia 2 inclui o Mosteiro e o almoço.")])

    resultado = _falar(servico, "e o dia 2?")

    assert len(cliente.pedidos) == 1 and resultado.mensagem_do_assistente.texto_da_mensagem == "O dia 2 inclui o Mosteiro e o almoço."
    esquecer_cliente()


def test_rodada_extra_nao_dispara_em_pergunta_nem_em_recomendacao():
    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=None)
    for intencao in ("pergunta", "recomendacao"):
        assert executor.revisar(SaidaDoTurno(intencao=intencao, texto="Preparei a remoção do almoço.")) is None
    assert executor.revisar(SaidaDoTurno(intencao="alteracao", texto="O dia 2 inclui o almoço.")) is None
    assert executor.revisar(SaidaDoTurno(intencao="alteracao", texto="Preparei a remoção do almoço.")) is not None


def test_pergunta_com_afirmacao_de_primeira_pessoa_ainda_e_trocada_pela_fala_honesta(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida("Removi o almoço do dia 1.", "pergunta")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "o que tem no dia 1?")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == RESPOSTA_SEM_ALTERACAO


def test_passiva_verdadeira_em_pergunta_fica_e_em_alteracao_e_trocada(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def pergunta(_e):
        return _saida("A parada foi removida na alteração que você confirmou.", "pergunta")

    async def alteracao(_e):
        return _saida("A parada foi removida do roteiro.", "alteracao")

    ok = _falar(_servico(memoria, _Modelo(pergunta)), "o que aconteceu com a parada?")
    assert ok.mensagem_do_assistente.texto_da_mensagem == "A parada foi removida na alteração que você confirmou."
    trocada = _falar(_servico(memoria, _Modelo(alteracao)), "tira a parada")
    assert trocada.mensagem_do_assistente.texto_da_mensagem == RESPOSTA_SEM_ALTERACAO


# ---------- A1: a rodada forçada nunca cancela a pendente por conta própria ----------


def _com_pendente(monkeypatch):
    cancelamentos = []

    async def cancelar(_self, *a):
        cancelamentos.append(a)
        return 1

    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)
    return cancelamentos


def test_rodada_forcada_recusada_nao_cancela_a_confirmacao_pendente(monkeypatch):
    memoria = _cenario(monkeypatch, _dois_almocos())
    cancelamentos = _com_pendente(monkeypatch)
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="Preparei a remoção do almoço do roteiro."),
            _resposta(chamada=(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Almoço"))),
            _resposta(texto="Qual dos dois?"),
        ],
    )

    resultado = _falar(servico, "tira o almoço")

    assert resultado.plano.pergunta and resultado.plano.pode_executar is False
    assert cancelamentos == []  # a pendente anterior continua valendo
    esquecer_cliente()


def test_pedido_normal_recusado_continua_cancelando_a_pendente_como_antes(monkeypatch):
    memoria = _cenario(monkeypatch, _dois_almocos())
    cancelamentos = _com_pendente(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Almoço"))
        return _saida("Qual dos dois?", "esclarecimento")

    _falar(_servico(memoria, _Modelo(roteiro)), "tira o almoço")

    assert len(cancelamentos) == 1


def test_rodada_forcada_que_valida_um_plano_novo_substitui_a_pendente(monkeypatch):
    memoria = _cenario(monkeypatch, _ctx([_p("Torre de Belém", 1, _t("09:00"), _t("11:00")), _p("Farol", 2, _t("12:00"), _t("13:00"))]))
    cancelamentos = _com_pendente(monkeypatch)
    _linhas(monkeypatch)
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="Preparei a remoção da Torre de Belém."),
            _resposta(chamada=(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"))),
            _resposta(texto="Pronto."),
        ],
    )

    resultado = _falar(servico, "tira a Torre de Belém")

    assert resultado.plano.pode_executar is True and len(cancelamentos) >= 1  # só um plano novo, validado, substitui
    esquecer_cliente()


# ---------- M1: só oferta de outro meio é retirada ----------


@pytest.mark.parametrize(
    "fala",
    [
        "O museu fica ao lado da estação de metrô Baixa-Chiado.",
        "A Alfama é ótima para conhecer caminhando.",
        "O bonde 28 passa em frente ao mirante.",
        "Perto do hotel há uma parada de ônibus e um ponto de táxi.",
        "Entendi: você não tem carro. Posso adaptar o primeiro dia para ficar mais leve.",
    ],
)
def test_frase_descritiva_sobre_meio_de_transporte_e_mantida(fala):
    assert sem_outro_meio(fala) == (fala, False)


@pytest.mark.parametrize(
    "oferta",
    [
        "Posso planejar os deslocamentos a pé.",
        "Sugiro usar o metrô entre os dois pontos.",
        "Vá de ônibus até o centro.",
        "Considere pegar um táxi à noite.",
        "O roteiro pode ter deslocamentos de transporte público.",
        "Pegue o bonde 28 até o mirante.",
    ],
)
def test_oferta_de_outro_meio_e_retirada_e_o_resto_da_resposta_fica(oferta):
    texto, trocou = sem_outro_meio(f"O castelo abre às 10h. {oferta} A entrada é paga.")

    assert trocou is True and "O castelo abre às 10h." in texto and "A entrada é paga." in texto
    assert NOTA_SO_DE_CARRO in texto and oferta not in texto


def test_se_toda_a_resposta_for_oferta_sobra_so_a_nota_do_produto():
    assert sem_outro_meio("Posso planejar os deslocamentos a pé.") == (NOTA_SO_DE_CARRO, True)


# ---------- M2: fallback pela cidade dentro do teto e só para erro de requisição ----------


@pytest.mark.parametrize(
    "erro",
    [CotaDoGoogleExcedida, LimiteDoGoogleMapsExcedido, CredenciaisDoGoogleMapsRecusadas, ChaveDoGoogleMapsAusente,
     GoogleMapsIndisponivel, PrazoDoGoogleMapsEsgotado],
)
def test_cota_credencial_e_indisponibilidade_nao_repetem_a_busca_paga(erro):
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        raise erro()

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_hotel(), mensagem="x", recentes=(), pesquisar=pesquisar)

    resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))

    assert len(chamadas) == 1 and "erro" in resposta and executor.pesquisas == 1


def test_o_fallback_conta_no_teto_de_buscas_pagas_do_turno():
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        if pedido.latitude is not None:
            raise RespostaDoGoogleMapsInesperada()
        return [_balada("Casa Azul", "g1")]

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_hotel(), mensagem="x", recentes=(), pesquisar=pesquisar)

    primeira = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))
    segunda = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))

    assert "candidatos" in primeira and executor.pesquisas == 2 and len(chamadas) == 2  # o fallback gastou a 2ª busca do teto
    assert "Limite de pesquisas" in segunda["erro"] and len(chamadas) == 2  # nenhuma chamada paga a mais


def test_fallback_sem_orcamento_de_buscas_nao_chama_de_novo():
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        raise RespostaDoGoogleMapsInesperada()

    executor = ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_contexto_com_hotel(), mensagem="x", recentes=(), pesquisar=pesquisar)
    executor.pesquisas = 1  # já gastou uma das duas

    resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))))

    assert len(chamadas) == 1 and "erro" in resposta


def test_aviso_da_cidade_inteira_e_do_servidor_e_chega_a_resposta_mesmo_se_o_modelo_nao_disser(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_com_hotel())

    async def pesquisar(_c, pedido):
        if pedido.latitude is not None:
            raise RespostaDoGoogleMapsInesperada()
        return [_balada("Casa Azul", "g1")]

    from app.ia.assistente import AssistenteServico

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="bar", numero_do_dia=1))
        return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1")])  # o modelo não menciona o fallback

    servico = AssistenteServico(_fabrica(memoria), _configuracao(), turno=_Modelo(roteiro), pesquisar=pesquisar)

    resultado = _falar(servico, "um bar perto do hotel")

    assert "A busca por proximidade falhou; os lugares listados são da cidade inteira." in resultado.avisos


# ---------- M3: o aviso do servidor não é fala da pessoa ----------


def test_aviso_da_rodada_forcada_vai_como_developer_depois_da_resposta_do_modelo(monkeypatch):
    memoria = _cenario(monkeypatch, _dois_almocos())
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(texto="Preparei a remoção do almoço."),
            _resposta(chamada=(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Almoço"))),
            _resposta(texto="Qual dos dois?"),
        ],
    )

    _falar(servico, "tira o almoço")

    segunda = cliente.pedidos[1]["input"]
    papeis = [i.get("role") for i in segunda if "role" in i]
    assert papeis[-2:] == ["assistant", "developer"]
    assert segunda[-1]["content"].startswith("Aviso do sistema:") and "Nada foi preparado" in segunda[-1]["content"]
    assert all(i.get("role") != "user" or "Aviso do sistema" not in str(i.get("content")) for i in segunda)
    esquecer_cliente()
