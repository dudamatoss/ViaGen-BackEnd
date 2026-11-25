"""B3.2: dia coerente no planejamento, pedido recusado guardado, retirada explícita, prazo.

Sem banco, sem OpenAI, sem Google.
"""

import asyncio
import json
import uuid
from datetime import date, time

import pytest

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.servicos import recomendacoes
from app.ia.ferramentas import NOME_PROPOR
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar_varias
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _cenario, _item, _Modelo, _plano_de, _saida, _servico
from tests.test_assistente_b3 import _ctx, _p, _plano, _t
from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _candidato(nome="Casa Azul", g="g1"):
    return recomendacoes.candidatos_da_pesquisa([_resultado(nome, g)])[0]


# ---------- M1: dia coerente no planejamento ----------


def test_dia_ja_sobreposto_mais_incluir_candidato_e_recusado_no_cartao_e_nao_no_botao():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("11:00")), _p("B", 2, _t("10:00"), _t("12:00"))])  # sobrepostas
    candidato = _candidato()

    resultado = _plano(
        contexto,
        dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00"),
        resolver=lambda ref: candidato,
    )

    plano = resultado.plano
    assert plano.codigo == "dia_incoerente" and plano.pode_executar is False and plano.operacoes == []
    assert "dia 1 ficaria com atividades de horários sobrepostos" in plano.pergunta
    # Paridade com a execução: o mesmo dia, com a mesma operação, daria 409 no botão.
    dia = uuid.uuid4()
    dias = [DiaAlvo(id=dia, numero_do_dia=1, data_dia=date(2026, 12, 1), paradas=[
        ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=1, nome_da_parada="A", cidade="Salvador", pais="Brasil", id_lugar=None, hora_de_inicio=_t("09:00"), hora_de_fim=_t("11:00")),
        ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=2, nome_da_parada="B", cidade="Salvador", pais="Brasil", id_lugar=None, hora_de_inicio=_t("10:00"), hora_de_fim=_t("12:00")),
    ])]
    operacao = OperacaoPlanejada(
        referencia="x", tipo="adicionar_parada", entidade="parada", id_do_dia=dia, numero_do_dia=1, ordem_no_dia=3,
        nome_da_parada="Casa Azul", cidade="Salvador", pais="Brasil", hora_de_inicio=_t("20:00"), hora_de_fim=_t("21:00"),
        explicacao="x", valida=True,
    )
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar_varias([operacao], dias)
    assert erro.value.motivo == "horario"


def test_dia_fora_da_ordem_cronologica_tambem_e_recusado_no_planejamento_composto():
    contexto = _ctx([_p("A", 1, _t("15:00"), _t("16:00")), _p("B", 2, _t("09:00"), _t("10:00")), _p("C", 3, _t("18:00"), _t("19:00"))])

    # O dia já estava fora de ordem (A antes de B) e a mudança pedida não o conserta.
    ruim = _plano(
        contexto,
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="C", hora_de_inicio="18:30", hora_de_fim="19:30"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="C"),
        dict(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade="Salvador", pais="Brasil", hora_de_inicio="21:00", hora_de_fim="22:00"),
    ).plano
    assert ruim.codigo == "dia_incoerente" and "fora da ordem cronológica" in ruim.pergunta
    # Uma operação que reposiciona a atividade pelo horário deixa o dia coerente e o plano passa.
    bom = _plano(
        contexto,
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="A", hora_de_inicio="15:30", hora_de_fim="16:30"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="C"),
    ).plano
    assert bom.situacao == "validada"


def test_dia_coerente_com_candidato_continua_validado_e_com_o_texto_do_plano_simples():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00"))])
    candidato = _candidato()

    plano = _plano(
        contexto,
        dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00"),
        resolver=lambda ref: candidato,
    ).plano

    assert plano.situacao == "validada" and plano.tipo_do_plano == "plano_composto" and len(plano.operacoes) == 1
    assert plano.resumo == "Incluir Casa Azul no dia 1, das 20:00 às 22:00." or plano.resumo.startswith("Incluir Casa Azul no dia 1")


def test_plano_simples_sem_candidato_em_dia_incoerente_segue_como_antes():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("11:00")), _p("B", 2, _t("10:00"), _t("12:00"))])

    plano = _plano(contexto, dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="A")).plano

    assert plano.situacao == "validada" and plano.tipo_do_plano is None  # a execução dele não exige dia coerente


def test_dia_de_destino_de_uma_troca_de_dia_tambem_e_conferido():
    contexto = _ctx(
        [_p("A", 1, _t("09:00"), _t("10:00")), _p("B", 2, _t("13:00"), _t("14:00"))],
        [_p("X", 1, _t("09:00"), _t("11:00")), _p("Y", 2, _t("10:00"), _t("12:00"))],  # dia 2 já incoerente
    )

    plano = _plano(
        contexto,
        dict(operacao="transferir_entre_dias", numero_do_dia=1, nome_da_parada="B", numero_do_dia_destino=2),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="A"),
    ).plano

    assert plano.codigo == "dia_incoerente" and "dia 2" in plano.pergunta


# ---------- M2: pedido recusado guardado e reconstruído ----------


def _tres_pedidos(museu_do_dia="Museu"):
    return [
        _item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Praça", hora_de_inicio="16:00", hora_de_fim="17:00"),
        _item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=museu_do_dia),
        _item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Farol", hora_de_inicio="18:00", hora_de_fim="19:00"),
    ]


def _dia_com_dois_museus():
    return _ctx([
        _p("Museu de Arte", 1, _t("09:00"), _t("10:00")),
        _p("Museu do Mar", 2, _t("10:30"), _t("11:30")),
        _p("Praça", 3, _t("13:00"), _t("14:00")),
        _p("Farol", 4, _t("14:30"), _t("15:30")),
    ])


def test_resposta_a_pergunta_de_um_plano_composto_nao_perde_os_outros_pedidos(monkeypatch):
    memoria = _cenario(monkeypatch, _dia_com_dois_museus())

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def primeiro(executar):
        await executar(NOME_PROPOR, json.dumps({"operacoes": _tres_pedidos()}))
        return _saida("Qual museu?", "esclarecimento")

    r1 = _falar(_servico(memoria, _Modelo(primeiro)), "Tira o museu, passa a praça pra tarde e o farol pro fim do dia.")

    assert r1.plano.pode_executar is False and r1.plano.pergunta.startswith("No pedido 2 de 3 (tirar Museu):")  # B8/R-5
    pendente = recomendacoes.pedido_pendente(_VIAGEM, _CONTA)
    assert pendente is not None and (pendente.posicao, pendente.total) == (2, 3)
    assert [item["operacao"] for item in pendente.itens] == ["alterar_horarios", "remover_atividade", "alterar_horarios"]
    assert "id_" not in json.dumps(pendente.itens)  # nenhum identificador do banco

    visto = {}

    async def segundo(executar):
        visto["modelo"] = True
        await executar(NOME_PROPOR, json.dumps({"operacoes": _tres_pedidos("Museu do Mar")}))
        return _saida("ok")

    modelo = _Modelo(segundo)
    r2 = _falar(_servico(memoria, modelo), "Museu do Mar (10:30)")

    contexto_enviado = modelo.chamadas[0]["entrada"][0]["content"]
    estado = json.loads(contexto_enviado.split("\n", 1)[1])["estado_da_conversa"]["pedido_aguardando_resposta"]
    assert estado["pedido_que_travou"] == 2 and estado["total_de_pedidos"] == 3 and len(estado["pedidos"]) == 3
    assert estado["pergunta"].startswith("No pedido 2 de 3 (tirar Museu):")
    assert r2.plano.pode_executar is True and len(r2.plano.operacoes) == 3
    assert [o.tipo for o in r2.plano.operacoes] == ["alterar_horarios", "remover_atividade", "alterar_horarios"]
    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None  # plano preparado: o pedido pendente sai


def test_pedido_pendente_expira_some_ao_excluir_e_nao_vaza_entre_contas():
    pedido = recomendacoes.PedidoPendente(pergunta="Qual?", itens=({"operacao": "remover_atividade"},), posicao=1, total=2)
    outra_viagem = uuid.uuid4()
    recomendacoes.guardar_pedido(_VIAGEM, _CONTA, pedido)
    recomendacoes.guardar_pedido(outra_viagem, _CONTA, pedido)

    assert recomendacoes.pedido_pendente(_VIAGEM, uuid.uuid4()) is None
    recomendacoes.esquecer_da_viagem(_VIAGEM)
    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None
    assert recomendacoes.pedido_pendente(outra_viagem, _CONTA) == pedido


def test_pedido_pendente_vence_com_o_tempo(monkeypatch):
    pedido = recomendacoes.PedidoPendente(pergunta="Qual?", itens=(), posicao=1, total=1)
    recomendacoes.guardar_pedido(_VIAGEM, _CONTA, pedido)
    agora = recomendacoes.time.monotonic()
    monkeypatch.setattr(recomendacoes.time, "monotonic", lambda: agora + recomendacoes.VALIDADE_EM_SEGUNDOS + 1)

    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None


def test_prompt_manda_reaproveitar_todos_os_pedidos():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "pedido_aguardando_resposta" in INSTRUCOES_DO_TURNO and "Reaproveite TODOS os pedidos" in INSTRUCOES_DO_TURNO


# ---------- B3: a retirada na chegada é explícita ----------


def test_chegada_tardia_so_retira_com_o_motivo_no_cartao_e_o_cabecalho_diz_quais():
    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("11:00")), _p("Jantar", 2, _t("19:00"), _t("20:00"), "restaurante")], dias=1)

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="14:00")).plano

    assert [o.tipo for o in plano.operacoes] == ["definir_aeroporto_chegada", "remover_atividade"]  # D10: a hora do voo é guardada
    assert "será RETIRADA do roteiro" in plano.operacoes[1].explicacao and "não há dia seguinte" in plano.operacoes[1].explicacao
    assert plano.resumo_estruturado.mudancas == ["Uma atividade sai do roteiro (dia 1).", "Voo de chegada às 14:00."]
    assert [(a.nome, a.acao) for a in plano.resumo_estruturado.afetadas] == [("Museu", "removida")]
    assert plano.resumo_estruturado.motivo == "Não cabe depois da chegada às 14:00."  # B3/A4: sem repetir o nome
    assert not any("serão retiradas" in i for i in plano.impactos)
    assert plano.pode_executar is False  # só o botão do cartão aplica


# ---------- B1: prazo ----------


def test_rodada_final_comeca_com_folga_para_as_ferramentas(monkeypatch):
    from types import SimpleNamespace

    from app.ia.cliente import esquecer_cliente, solicitar_turno
    from app.ia.ferramentas import FERRAMENTAS, NOME_DETALHES
    from app.ia.prompts.saida import SaidaDoTurno
    from tests.test_ia_assistente import _configuracao

    uso = SimpleNamespace(input_tokens=1, output_tokens=1, input_tokens_details=SimpleNamespace(cached_tokens=0))
    ferramenta = SimpleNamespace(
        status="completed", model="m", output_parsed=None, usage=uso,
        output=[SimpleNamespace(type="function_call", name=NOME_DETALHES, arguments="{}", call_id="c1")],
    )
    final = SimpleNamespace(status="completed", model="m", output=[], usage=uso, output_parsed=SaidaDoTurno(intencao="pergunta", texto="Ok."))

    class _Cliente:
        def __init__(self):
            self.respostas, self.pedidos = [ferramenta, final], []
            self.responses = self

        async def parse(self, **pedido):
            self.pedidos.append(pedido)
            return self.respostas.pop(0)

        async def close(self):
            return None

    esquecer_cliente()
    cliente = _Cliente()
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)
    relogio = iter([0.0, 0.0, 75.0, 75.0, 75.0])  # restam 15 s: menos que a folga de 20 s

    async def executar(_n, _a):
        return "{}"

    resultado = asyncio.run(
        solicitar_turno(_configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar, relogio=lambda: next(relogio))
    )

    assert [p["tool_choice"] for p in cliente.pedidos] == ["auto", "none"] and resultado.rodadas == 2
    esquecer_cliente()
