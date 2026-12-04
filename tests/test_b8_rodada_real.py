"""Tarefa 11 / B8: falhas de compreensão da RODADA REAL, reproduzidas offline.

Os dados (dias, horários, mensagens e as chamadas que o modelo real fez) vêm de
`etapas/resultados-C-real/rodada-real-20261120.jsonl`. Sem OpenAI, sem Google, sem banco.
"""

import asyncio
import json
import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.ia.composto.planejamento import planejar_operacoes
from app.ia.composto.tipos import ItemDeOperacao
from app.servicos.contexto_da_viagem import DiaDoContexto
from app.ia.destino_citado import destino_inviavel_citado
from app.ia.ferramentas import NOME_PROPOR, ExecutorDeFerramentas
from app.ia.prompts.saida import LugarEscolhido, SaidaDoTurno
from app.servicos.recomendacoes import Candidato
from app.ia.turno import _lugares_exibidos
from tests.test_assistente_b3 import _ctx, _estado_final, _linhas, _p, _t
from tests.test_assistente_b2 import _Modelo, _cenario, _saida, _servico
from tests.test_ia_assistente import _falar


def _dia1_real():
    """Dia 1 do mundo Lisboa da rodada real (CH1)."""

    return [
        _p("Chegada a Lisboa", 1, _t("09:00"), _t("10:00"), "chegada"),
        _p("Hotel Teste", 2, _t("10:00"), _t("10:30"), "hospedagem"),
        _p("Mosteiro dos Jerónimos", 3, _t("10:30"), _t("12:00"), confirmado=True),
        _p("Torre de Belém", 4, _t("12:15"), _t("13:15"), confirmado=True),
        _p("Almoço no Time Out Market", 5, _t("13:30"), _t("15:00"), "restaurante"),
        _p("Tempo livre", 6, _t("15:00"), _t("17:00"), "livre"),
    ]


def _mundo_lisboa():
    dia2 = [_p("Castelo de São Jorge", 1, _t("10:00"), _t("12:00")), _p("Passeio de bairro", 2, _t("12:30"), _t("14:00")), _p("Jantar em Alfama", 3, _t("19:30"), _t("21:30"), "restaurante")]
    dia3 = [_p("Museu Nacional do Azulejo", 1, _t("10:00"), _t("12:00")), _p("Almoço no Time Out Market", 2, _t("13:00"), _t("14:30"), "restaurante")]
    base = _ctx(_dia1_real(), dia2, dias=3)
    dias = [*base.proposta.dias, DiaDoContexto(id=uuid.uuid4(), numero_do_dia=3, data_dia=date(2026, 12, 3), titulo_do_dia=None, paradas=dia3)]
    viagem = base.viagem.model_copy(update={"data_de_termino": date(2026, 12, 3)})
    return base.model_copy(update={"viagem": viagem, "proposta": base.proposta.model_copy(update={"dias": dias})})


def _vazio():
    return {k: None for k in ItemDeOperacao.model_fields}


def _propor(contexto, mensagem, *itens, anteriores=()):
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=mensagem, recentes=(), pesquisar=None, anteriores=anteriores)
    corpo = json.dumps({"operacoes": [_vazio() | i for i in itens]})
    return executor, json.loads(asyncio.run(executor.executar(NOME_PROPOR, corpo)))


# ---------------------------------------------------------------- R-1


@pytest.mark.parametrize("escolha_do_modelo", [None, "manter", "passar_para_dia", "retirar"])
def test_R1_chego_as_12h_adapta_o_primeiro_dia_prepara_o_cartao_so_do_dia_1(escolha_do_modelo):
    """Rodada real: 2 de 3 vezes o modelo mandou se_nao_couber="manter" e o servidor perguntou "A que horas você consegue
    chegar?". Qualquer escolha que não veio da pessoa é descartada: "adapta" reorganiza o dia citado."""

    contexto = _mundo_lisboa()
    item = dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00", se_nao_couber=escolha_do_modelo)
    if escolha_do_modelo == "passar_para_dia":
        item["numero_do_dia_destino"] = 2

    executor, resposta = _propor(contexto, "Chego às 12h, adapta o primeiro dia.", item)

    assert resposta["preparada"] is True, resposta
    plano = executor.plano
    assert {o.numero_do_dia for o in plano.operacoes} == {1}  # só o dia 1: nada de transferir para o dia 2
    assert not any(o.tipo == "transferir_entre_dias" for o in plano.operacoes)
    assert "A que horas" not in plano.resumo and "A que horas" not in json.dumps(resposta, ensure_ascii=False)
    estruturado = plano.resumo_estruturado
    assert estruturado.entendi == "Você chega no dia 1 às 12:00." and estruturado.motivo == "Não cabem depois da chegada às 12:00."
    assert {a.nome for a in estruturado.afetadas if a.acao == "removida"} == {"Torre de Belém", "Mosteiro dos Jerónimos"}
    dia2 = _linhas(_estado_final(contexto, plano), 2)
    assert [n for n, *_ in dia2] == ["Castelo de São Jorge", "Passeio de bairro", "Jantar em Alfama"]  # dia 2 intacto


def test_R1_adaptar_com_muita_coisa_para_tirar_pergunta_em_vez_de_apagar_o_dia():
    contexto = _mundo_lisboa()
    _executor, resposta = _propor(contexto, "só chego às 19h do primeiro dia, adapta aí", dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00"))

    assert resposta["preparada"] is False and resposta["codigo"] == "chegada_atividade_nao_cabe"
    assert "A que horas" not in resposta["pergunta"]


def test_R1_manter_so_vale_quando_a_pessoa_escolheu():
    contexto = _mundo_lisboa()
    # sem adaptar e sem escolha: o modelo mandou "manter" sozinho ⇒ ignorado ⇒ pergunta das 3 opções (D1), não "a que horas"
    _e, sozinho = _propor(contexto, "Meu voo chega às 19h no dia 1.", dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="manter"))
    assert sozinho["codigo"] == "chegada_atividade_nao_cabe" and "Manter e mudar o horário de chegada" in sozinho["opcoes"]
    assert "A que horas você consegue chegar" not in sozinho["pergunta"]
    # a opção clicada ("Manter e mudar o horário de chegada") é escolha da pessoa
    _e, escolhido = _propor(contexto, "Manter e mudar o horário de chegada", dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="manter"))
    assert escolhido["codigo"] == "chegada_novo_horario"


def test_R1_a_escolha_dita_pela_pessoa_vale():
    contexto = _mundo_lisboa()
    executor, r = _propor(contexto, "Retirar do roteiro", dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="retirar"))
    assert r["preparada"] is True and all(o.numero_do_dia == 1 for o in executor.plano.operacoes)
    executor, r = _propor(contexto, "Passar para o dia 2", dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2))
    assert r["preparada"] is True or r["codigo"] in ("horarios_sobrepostos", "chegada_destino_ocupado")  # o dia 2 pode estar ocupado


def test_R1_o_prompt_nao_deixa_o_modelo_escolher():
    from app.ia.ferramentas import FERRAMENTAS
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "NUNCA preencha se_nao_couber por conta própria" in INSTRUCOES_DO_TURNO
    assert "chego às 12h, adapta o primeiro dia" in INSTRUCOES_DO_TURNO and "nunca pergunte" in INSTRUCOES_DO_TURNO
    propor = next(f for f in FERRAMENTAS if f["name"] == NOME_PROPOR)
    enum = propor["parameters"]["properties"]["operacoes"]["items"]["properties"]["se_nao_couber"]["enum"]
    assert "adaptar" not in enum  # valor interno: o modelo não o recebe


# ---------------------------------------------------------------- R-2


def test_R2_almoco_antes_do_museu_prepara_o_cartao_sem_pedir_horarios():
    """Rodada real RO1 0/3: o modelo mandou reorganizar_sequencia e o planejador perguntou "Quer informar os novos
    horários?". Agora a nova ordem vira troca de faixas, mantendo a duração de cada atividade."""

    contexto = _mundo_lisboa()
    executor, resposta = _propor(contexto, "Coloca o almoço antes do museu no dia 3.", dict(operacao="reorganizar_sequencia", numero_do_dia=3, nova_ordem=[2, 1]))

    assert resposta["preparada"] is True, resposta
    plano = executor.plano
    assert {o.numero_do_dia for o in plano.operacoes} == {3} and {o.tipo for o in plano.operacoes} == {"alterar_horarios"}
    final = _linhas(_estado_final(contexto, plano), 3)
    assert [n for n, *_ in final] == ["Almoço no Time Out Market", "Museu Nacional do Azulejo"]  # almoço antes do museu
    (_n1, ini1, fim1), (_n2, ini2, fim2) = final
    assert fim1 <= ini2  # sem sobreposição
    # B14/D21: a refeição não vai para antes do horário comum (11:00); cada um mantém a duração (1h30, 2h)
    assert (ini1, fim1) == ("11:00", "12:30") and (ini2, fim2) == ("13:00", "15:00")
    assert "Quer informar os novos horários" not in json.dumps(resposta, ensure_ascii=False)
    assert plano.resumo_estruturado.motivo.startswith("Reordenar muda os horários")
    # dias 1 e 2 intactos
    assert _linhas(_estado_final(contexto, plano), 1) == _linhas(contexto, 1)


def test_R2_mover_uma_atividade_com_nova_ordem_parcial_tambem_funciona():
    contexto = _mundo_lisboa()
    executor, resposta = _propor(contexto, "Coloca o almoço antes do museu no dia 3.", dict(operacao="reorganizar_sequencia", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", nova_ordem=[1]))
    assert resposta["preparada"] is True
    assert [n for n, *_ in _linhas(_estado_final(contexto, executor.plano), 3)][0] == "Almoço no Time Out Market"


def test_R2_tres_atividades_sem_estacionar_desnecessariamente_e_sem_cruzar_no_meio():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00")), _p("B", 2, _t("11:00"), _t("12:00")), _p("C", 3, _t("14:00"), _t("15:00"))], dias=1)
    resultado = planejar_operacoes(contexto, [ItemDeOperacao.model_validate(_vazio() | dict(operacao="reorganizar_sequencia", numero_do_dia=1, nova_ordem=[3, 2, 1]))], "inverte o dia", lambda _r: None)

    plano = resultado.plano
    assert plano.situacao == "validada"
    final = _linhas(_estado_final(contexto, plano), 1)
    assert [n for n, *_ in final] == ["C", "B", "A"]
    horas = [(i, f) for _, i, f in final]
    assert all(horas[k][1] <= horas[k + 1][0] for k in range(len(horas) - 1))
    assert len(plano.operacoes) <= 8


def test_R2_ordem_ja_cronologica_continua_pelo_planejador_de_sempre():
    contexto = _ctx([_p("A", 1, _t("09:00"), _t("10:00")), _p("B", 2, _t("11:00"), _t("12:00"))], dias=1)
    plano = planejar_operacoes(contexto, [ItemDeOperacao.model_validate(_vazio() | dict(operacao="reorganizar_sequencia", numero_do_dia=1, nova_ordem=[1, 2]))], None, lambda _r: None).plano
    assert plano.situacao != "validada" or all(o.tipo == "reorganizar_sequencia" for o in plano.operacoes)


# ---------------------------------------------------------------- R-3 / R-4 (D18: dica ao modelo, nunca resposta sem modelo)


def _dica_enviada(monkeypatch, mensagem, contexto=None, roteiro=None):
    """Roda o turno com modelo simulado e devolve (dica_do_servidor | None, modelo, resultado)."""

    contexto = contexto or _mundo_lisboa()
    memoria = _cenario(monkeypatch, contexto)

    async def padrao(executar):
        return _saida("Isso não cabe nesta viagem. Posso sugerir algo em Salvador.", "esclarecimento")

    modelo = _Modelo(roteiro or padrao)
    resultado = _falar(_servico(memoria, modelo), mensagem)
    assert len(modelo.chamadas) == 1  # D18: o modelo SEMPRE é chamado
    bloco = modelo.chamadas[0]["entrada"][0]["content"]
    estado = json.loads(bloco.split("\n", 1)[1]).get("estado_da_conversa") or {}
    return estado.get("dica_do_servidor"), modelo, resultado


@pytest.mark.parametrize(
    ("mensagem", "cidade"),
    [
        ("No segundo dia saio do Rio, visito Roma e volto.", "Roma"),  # IN2 real
        ("Muda a viagem pra Roma.", "Roma"),  # IN1 real
        ("Quero ir a Paris no dia 2", "Paris"),
        ("Dá pra ir a Roma no dia 2?", "Roma"),
        ("volto de Londres no dia 3", "Londres"),
        ("vou passar por Paris no dia 2", "Paris"),
        ("quero dar uma ida a Veneza", "Veneza"),
        ("Quero ir a Roma, Tivoli e Pompeia", "Roma"),
    ],
)
def test_D18_casos_reais_de_roma_levam_a_dica_ao_modelo_que_responde(monkeypatch, mensagem, cidade):
    dica, modelo, resultado = _dica_enviada(monkeypatch, mensagem)

    assert dica is not None and dica["cidade_citada_fora_da_viagem"] == cidade
    assert "explique em 1 ou 2 frases" in dica["orientacao"] and dica["destinos_da_viagem"]
    # quem responde é o MODELO (texto dele), não o servidor; nada é alterado
    assert resultado.mensagem_do_assistente.texto_da_mensagem.startswith("Isso não cabe nesta viagem")
    assert resultado.plano.pode_executar is False


@pytest.mark.parametrize(
    "mensagem",
    [
        # falsos positivos apontados pela Revisão (todos devem seguir o fluxo normal, sem dica)
        "Saio de Lisboa às 8h e chego às 12h, adapta o primeiro dia",
        "meu voo de volta passa por Lisboa, quero sair mais cedo do hotel",
        "quero visitar a Fortaleza de São Marcelo",
        "quero conhecer o recife de corais no dia 2",
        "inclui a Cantina Roma no dia 2",
        "quero jantar no Paris 6",
        "coloca uma pizzaria estilo Chicago",
        "restaurante italiano, tipo os de Roma",
        "vou com meu amigo Orlando no passeio do dia 2",
        "quanto tempo de voo até Roma?",
        "e se eu fosse a Roma no dia 2?",
        "vou a Roma Pizzaria",
        "Roma é linda",
        "Vale a pena ir a Roma?",
        "Coloca o almoço antes do museu no dia 3.",
        "tira a Torre de Belém",
        "inclui um bar no dia 2",
    ],
)
def test_D18_falsos_positivos_da_revisao_seguem_o_fluxo_normal_sem_dica(monkeypatch, mensagem):
    dica, _modelo, _resultado = _dica_enviada(monkeypatch, mensagem)
    assert dica is None, mensagem
    assert destino_inviavel_citado(_mundo_lisboa(), mensagem) is None


def test_D18_a_dica_nao_impede_o_pedido_principal_da_mesma_mensagem(monkeypatch):
    """"Saio de Lisboa… adapta" não dispara; e mesmo com destino fora, o pedido de chegada segue para o modelo e vira cartão."""

    async def pede_chegada(executar):
        await executar(NOME_PROPOR, json.dumps({"operacoes": [_vazio() | dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00")]}))
        return _saida("ok", "alteracao")

    from app.persistencia import registrar_modelos  # noqa: F401
    from app.repositorios.confirmacao import ConfirmacaoRepository

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)
    dica, modelo, resultado = _dica_enviada(
        monkeypatch, "Chego às 12h no dia 1, adapta o dia, e na volta eu visito Roma.", roteiro=pede_chegada
    )

    assert dica is not None and dica["cidade_citada_fora_da_viagem"] == "Roma"
    assert resultado.plano.pode_executar is True and {o.numero_do_dia for o in resultado.plano.operacoes} == {1}


def test_D18_o_prompt_ensina_a_usar_a_dica():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "dica_do_servidor" in INSTRUCOES_DO_TURNO and "cidade_citada_fora_da_viagem" in INSTRUCOES_DO_TURNO
    assert "atenda esse pedido normalmente" in INSTRUCOES_DO_TURNO


def test_D18_nao_ha_mais_resposta_do_servidor_sem_modelo():
    import app.ia.destino_citado as modulo

    assert not hasattr(modulo, "resposta_de_destino_inviavel")  # só a dica existe


def test_R3_cidade_do_destino_nao_dispara_mesmo_citada_com_verbo():
    contexto = _mundo_lisboa()
    cidade = contexto.destinos[0].cidade or contexto.destinos[0].nome_destino
    assert destino_inviavel_citado(contexto, f"Quero ir a {cidade} no dia 2") is None


# ---------------------------------------------------------------- B8-M1 (negação do verbo)


@pytest.mark.parametrize(
    ("mensagem", "escolha_do_modelo"),
    [
        ("não precisa adaptar, chego às 12h no dia 1", None),
        ("chego às 12h no dia 1, não adapta nada ainda, só me diz o que muda", None),
        ("chego às 12h no dia 1, não tira nada", "retirar"),
        ("chego às 12h no dia 1, sem retirar nada", "retirar"),
        ("chego às 12h no dia 1, nem pense em adaptar", None),
    ],
)
def test_B8M1_negacao_do_verbo_nao_prepara_retirada(mensagem, escolha_do_modelo):
    contexto = _mundo_lisboa()
    executor, resposta = _propor(contexto, mensagem, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00", se_nao_couber=escolha_do_modelo))

    assert resposta["preparada"] is False, mensagem
    assert not any(o.tipo == "remover_atividade" for o in (executor.plano.operacoes if executor.plano else []))
    assert resposta["codigo"] == "chegada_atividade_nao_cabe"  # volta à pergunta das 3 opções (D1)


def test_B8M1_sem_negacao_continua_adaptando_e_negacao_de_outra_oracao_nao_atrapalha():
    contexto = _mundo_lisboa()
    for mensagem in ("Chego às 12h, adapta o primeiro dia.", "não sei o que fazer: chego às 12h no dia 1, adapta o dia", "adapta o dia 1, não quero perder o jantar do dia 2; chego às 12h"):
        executor, resposta = _propor(contexto, mensagem, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00"))
        assert resposta["preparada"] is True, mensagem


# ---------------------------------------------------------------- R-5


def _museu():
    return Candidato(numero=1, id_google="g1", nome="Museu Nacional do Azulejo", endereco=None, cidade="Salvador", pais="Brasil",
                     categoria=None, latitude=Decimal("-12.97"), longitude=Decimal("-38.5"))


def test_R5_horario_que_cruza_diz_o_que_falta_com_quem_cruza_e_onde_ha_folga():
    """Rodada real IR2 rep 2: "No pedido 2 de 2: O horário pedido cruza outra atividade do dia. Como você prefere
    ajustar o pedido?" (sem opções e sem dizer qual)."""

    contexto = _mundo_lisboa()
    itens = [
        ItemDeOperacao.model_validate(_vazio() | dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro")),
        ItemDeOperacao.model_validate(_vazio() | dict(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1", hora_de_inicio="10:30", hora_de_fim="11:30")),
    ]

    plano = planejar_operacoes(contexto, itens, "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro.", lambda ref: _museu()).plano

    assert plano.situacao != "validada" and plano.codigo == "horarios_sobrepostos" and plano.pode_executar is False
    assert plano.pergunta.startswith("No pedido 2 de 2 (incluir Museu Nacional do Azulejo):")
    assert "cruza “Castelo de São Jorge” (10:00–12:00)" in plano.pergunta and "Qual horário você prefere?" in plano.pergunta
    assert "Como você prefere ajustar o pedido" not in plano.pergunta
    assert plano.opcoes and all("–" in o for o in plano.opcoes)  # horários livres reais do dia


def test_R5_pedido_unico_de_horario_que_cruza_tambem_ganha_folgas():
    contexto = _mundo_lisboa()
    plano = planejar_operacoes(contexto, [ItemDeOperacao.model_validate(_vazio() | dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio="11:00", hora_de_fim="12:30"))], None, lambda _r: None).plano
    assert "cruza “Castelo de São Jorge”" in plano.pergunta and plano.opcoes


# ---------------------------------------------------------------- R-6


def _candidato_com_horario():
    return Candidato(numero=1, id_google="g", nome="Bar Teste", endereco=None, cidade="Salvador", pais="Brasil", categoria="bar",
                     latitude=None, longitude=None, horarios=("segunda-feira: 18:00–23:00", "terça-feira: Fechado"))


@pytest.mark.parametrize(("mensagem", "mostra"), [("Indica um bar bom perto do hotel.", True), ("Indica um bar e diz o horário de funcionamento", True), ("A que horas abre?", True), ("Esse bar fecha tarde?", True)])
# T18: o horário de funcionamento (se o Google trouxe) aparece por padrão em recomendação, mesmo sem a pessoa pedir.
def test_R6_horario_de_funcionamento_so_aparece_se_a_pessoa_pediu(mensagem, mostra):
    contexto = _mundo_lisboa()
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=mensagem, recentes=(), pesquisar=None)
    executor.lugares_do_turno["b1"] = _candidato_com_horario()
    saida = SaidaDoTurno(intencao="recomendacao", texto="Separei uma opção.", lugares=[LugarEscolhido(ref="b1", motivo="Bem avaliado", mostrar_horarios=True)])

    lugares = _lugares_exibidos(saida, executor, contexto, [])

    assert bool(lugares[0].horarios) is mostra


# ---------------------------------------------------------------- B10 (B9-M1)


def _fala_do_modelo(monkeypatch, mensagem, texto_do_modelo, intencao="esclarecimento"):
    async def roteiro(executar):
        return _saida(texto_do_modelo, intencao)

    _dica, _modelo, resultado = _dica_enviada(monkeypatch, mensagem, roteiro=roteiro)
    return resultado.mensagem_do_assistente.texto_da_mensagem


@pytest.mark.parametrize(
    "explicacao",
    [
        "Roma não faz parte desta viagem e não dá para incluí-la no roteiro. Posso sugerir algo em Salvador. O que prefere?",
        "Essa viagem é só em Salvador; ir a Roma não cabe neste roteiro. Posso sugerir algo em Salvador ou ajustar outro dia.",
        "Não consigo preparar uma ida a Roma, ela não está entre os destinos. Quer algo em Salvador?",
        "Roma não está entre os destinos desta viagem, então não consigo encaixá-la. Posso sugerir algo em Salvador.",
        "Ainda não alterei o roteiro: Roma fica fora desta viagem. Prefere algo em Salvador?",
    ],
)
def test_B10_a_explicacao_do_modelo_sobre_a_cidade_fora_da_viagem_chega_a_pessoa(monkeypatch, explicacao):
    texto = _fala_do_modelo(monkeypatch, "No segundo dia saio do Rio, visito Roma e volto.", explicacao)

    assert texto == explicacao  # nem o verificador de nomes nem o de "preparei/incluí" a trocam pela resposta genérica
    assert "Ainda não alterei o seu roteiro. Posso preparar" not in texto and "Não posso citar estabelecimentos" not in texto


def test_B10_estabelecimento_inventado_com_o_nome_da_cidade_continua_barrado(monkeypatch):
    for inventado in ("Recomendo a Cantina Roma, é ótima.", "Que tal o Fasano Roma para o jantar?", "Cantina Roma é a melhor pizzaria."):
        texto = _fala_do_modelo(monkeypatch, "Quero ir a Roma no dia 2", inventado)
        assert "Cantina" not in texto and "Fasano" not in texto, inventado
        assert "Não posso citar estabelecimentos" in texto


def test_B10_sem_a_dica_a_cidade_continua_nao_sendo_conhecida(monkeypatch):
    texto = _fala_do_modelo(monkeypatch, "Roma é linda", "Roma é uma cidade incrível para visitar.")
    assert "Não posso citar estabelecimentos" in texto  # comportamento preexistente: só a dica libera a cidade citada


def test_B10_negacao_nao_e_afirmacao_de_preparo_nem_de_execucao():
    from app.ia.turno import afirma_execucao, afirma_preparo

    negadas = [
        "Roma não faz parte desta viagem e não dá para incluí-la no roteiro.",
        "Não consigo preparar essa alteração.",
        "Não consigo incluir Roma no roteiro.",
        "Nem posso alterar o roteiro para isso.",
        "Ainda não alterei nada.",
        "Não dá para removê-la agora, e eu não removi nada.",
        "Infelizmente não foi possível incluir esse lugar.",
    ]
    for frase in negadas:
        assert not afirma_preparo(frase), frase
        assert not afirma_execucao(frase), frase
    verdadeiras = [
        "Incluí o almoço no dia 2.",
        "Já preparei a remoção do museu.",
        "Removi a Torre do roteiro.",
        "Não sei se ajuda, mas removi o almoço.",  # a negação é de outra oração
        "O almoço foi removido do roteiro.",
    ]
    for frase in verdadeiras:
        assert afirma_execucao(frase), frase
    assert afirma_preparo("Incluí o almoço no dia 2.") and afirma_preparo("Não sei se ajuda, mas removi o almoço.")


def test_B10_as_chaves_da_dica_nao_vazam_no_texto(monkeypatch):
    from app.ia.alteracao import NOMES_INTERNOS

    for chave in ("dica_do_servidor", "cidade_citada_fora_da_viagem", "destinos_da_viagem"):
        assert NOMES_INTERNOS.search(f"Conforme {chave}, Roma não cabe."), chave
        texto = _fala_do_modelo(monkeypatch, "Quero ir a Roma no dia 2", f"Segundo {chave}, Roma não faz parte da viagem.")
        assert chave not in texto  # o texto com o nome interno é descartado e a pessoa recebe a frase segura


# ---------------------------------------------------------------- B11 (B10-M1)


@pytest.mark.parametrize(
    "frase",
    [
        "Não tem problema eu removi o museu.",
        "Não esquenta já incluí o almoço.",
        "Não demorou nada e incluí o bar no dia 2.",
        "Não tem problema, eu removi o museu.",
        "Não se preocupe que já incluí o almoço.",
        "Não sei se ajuda, mas removi o almoço.",
        "Nada de mais: incluí o bar.",
    ],
)
def test_B11_negacao_de_outra_coisa_continua_afirmando_a_execucao(frase):
    from app.ia.turno import afirma_execucao, afirma_preparo

    assert afirma_preparo(frase) and afirma_execucao(frase), frase


@pytest.mark.parametrize(
    "frase",
    [
        "Roma não faz parte desta viagem e não dá para incluí-la no roteiro.",
        "Não consigo preparar essa alteração.",
        "Não consigo incluir Roma no roteiro.",
        "Nem posso alterar o roteiro para isso.",
        "Ainda não alterei nada.",
        "Ainda não incluí o almoço.",
        "Não deu para incluí-la.",
        "Não foi possível incluir esse lugar.",
        "Não posso remover o museu sem você pedir.",
        "Não dá para removê-la agora, e eu não removi nada.",
    ],
)
def test_B11_negacao_de_capacidade_continua_sendo_negacao(frase):
    from app.ia.turno import afirma_execucao, afirma_preparo

    assert not afirma_preparo(frase) and not afirma_execucao(frase), frase


@pytest.mark.parametrize("frase", ["Não tem problema eu removi o museu.", "Não esquenta já incluí o almoço.", "Não demorou nada e incluí o bar no dia 2."])
def test_B11_a_rodada_forcada_dispara_quando_o_modelo_afirma_sem_ter_chamado_a_ferramenta(frase):
    contexto = _mundo_lisboa()
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="tira o museu", recentes=(), pesquisar=None)

    correcao = executor.revisar(SaidaDoTurno(intencao="alteracao", texto=frase))

    assert correcao is not None and correcao[1] == NOME_PROPOR and executor.rodada_forcada is True


def test_B11_a_rodada_forcada_nao_dispara_para_a_explicacao_com_negacao():
    contexto = _mundo_lisboa()
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="visito Roma", recentes=(), pesquisar=None)
    assert executor.revisar(SaidaDoTurno(intencao="esclarecimento", texto="Roma não faz parte desta viagem e não dá para incluí-la no roteiro.")) is None


# ---------------------------------------------------------------- B12


@pytest.mark.parametrize(
    "explicacao",
    [
        "Em Roma, não dá para encaixar isso: ela não faz parte desta viagem. Posso sugerir algo em Salvador.",
        "Para Roma, seria outra viagem; nesta posso sugerir algo em Salvador. O que prefere?",
        "No caso de Roma, ela não está entre os destinos. Quer algo em Salvador?",
    ],
)
def test_B12_em_roma_no_inicio_da_frase_com_a_dica_chega_a_pessoa(monkeypatch, explicacao):
    assert _fala_do_modelo(monkeypatch, "No segundo dia saio do Rio, visito Roma e volto.", explicacao) == explicacao


def test_B12_em_roma_sem_a_dica_e_nomes_inventados_continuam_barrados(monkeypatch):
    sem_dica = _fala_do_modelo(monkeypatch, "Roma é linda", "Em Roma, o Coliseu é imperdível.")
    assert "Não posso citar estabelecimentos" in sem_dica
    for inventado in ("Em Cantina Roma, a massa é ótima.", "Cantina Roma é a melhor pizzaria.", "Em Roma, o Fasano Roma é ótimo."):
        texto = _fala_do_modelo(monkeypatch, "Quero ir a Roma no dia 2", inventado)
        assert "Cantina" not in texto and "Fasano" not in texto, inventado


def _mosteiro_e_torre():
    return _ctx([_p("Mosteiro dos Jerónimos", 1, _t("10:30"), _t("12:00")), _p("Torre de Belém", 2, _t("12:15"), _t("13:15"))], dias=1)


@pytest.mark.parametrize(
    "mensagem",
    ["não tira o mosteiro, tira a torre", "não tira o mosteiro tira a torre", "tira a torre, não tira o mosteiro", "tira a torre e não tira o mosteiro", "não remove o mosteiro, remove a torre"],
)
def test_B12_retirada_negada_com_nome_citado_so_licencia_a_outra(mensagem):
    from app.ia.composto.escopo import guarda_de_escopo

    contexto = _mosteiro_e_torre()

    def itens(nome):
        return [ItemDeOperacao.model_validate(_vazio() | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=nome))]

    assert guarda_de_escopo(contexto, itens("Torre de Belém"), mensagem) is None, mensagem
    assert guarda_de_escopo(contexto, itens("Mosteiro dos Jerónimos"), mensagem) is not None, mensagem
    ambos = itens("Torre de Belém") + itens("Mosteiro dos Jerónimos")
    assert guarda_de_escopo(contexto, ambos, mensagem) is not None


def test_B12_retirada_sem_negacao_continua_licenciando():
    from app.ia.composto.escopo import guarda_de_escopo

    contexto = _mosteiro_e_torre()
    ambos = [ItemDeOperacao.model_validate(_vazio() | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=n)) for n in ("Torre de Belém", "Mosteiro dos Jerónimos")]
    for mensagem in ("tira o mosteiro e a torre", "tira o mosteiro, tira a torre", "não quero ver nada disso: tira o mosteiro e a torre"):
        assert guarda_de_escopo(contexto, ambos, mensagem) is None, mensagem


@pytest.mark.parametrize(
    "frase",
    ["Aprazível no centro para jantar?", "Aprazível tem jantar às 20h?", "Aprazível para o jantar de sábado?", "Fasano em Ipanema para almoçar?", "Aprazível serve jantar até tarde."],
)
def test_B12_resíduo_DC2_nome_de_uma_palavra_com_refeicao_e_barrado(frase):
    from app.ia.verificacao import nomes_proprios_nao_verificados

    assert nomes_proprios_nao_verificados(frase, _mundo_lisboa()), frase


@pytest.mark.parametrize(
    "frase",
    [
        "Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?",
        "Ideias para jantar?",
        "Sábado para jantar?",
        "Hmm, tem dois almoços no dia 2. Qual deles?",
        "Opções para jantar no centro?",
        "Jantar às 20h está bom?",
        "Almoço no dia 2 está bom?",
        "Que tal jantar no centro?",
        "Algo diferente para jantar?",
        "Depois, no jantar, tem folga às 20h.",
        "Ótimo, jantar no centro então.",
    ],
)
def test_B12_residuo_DC2_nao_reabre_falsos_positivos(frase):
    from app.ia.verificacao import nomes_proprios_nao_verificados

    assert nomes_proprios_nao_verificados(frase, _mundo_lisboa()) == [], frase


# ---------------------------------------------------------------- B13 (negação elíptica)


@pytest.mark.parametrize(
    "mensagem",
    [
        "tira a torre e não o mosteiro",
        "tira a torre, o mosteiro não",
        "tira a torre, não o mosteiro",
        "tira a torre mas o mosteiro não",
        "tira a torre e nem o mosteiro",
        "só a torre, o mosteiro fica",
        "tira a torre, o mosteiro fica",
        "remove a torre e o mosteiro não",
    ],
)
def test_B13_negacao_eliptica_so_licencia_a_torre(mensagem):
    from app.ia.composto.escopo import guarda_de_escopo

    contexto = _mosteiro_e_torre()

    def itens(nome):
        return [ItemDeOperacao.model_validate(_vazio() | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=nome))]

    assert guarda_de_escopo(contexto, itens("Torre de Belém"), mensagem) is None, mensagem
    assert guarda_de_escopo(contexto, itens("Mosteiro dos Jerónimos"), mensagem) is not None, mensagem
    assert guarda_de_escopo(contexto, itens("Torre de Belém") + itens("Mosteiro dos Jerónimos"), mensagem) is not None, mensagem


def test_B13_sem_regressao_nos_casos_da_B12_e_nas_afirmacoes():
    from app.ia.composto.escopo import guarda_de_escopo

    contexto = _mosteiro_e_torre()
    ambos = [ItemDeOperacao.model_validate(_vazio() | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=n)) for n in ("Torre de Belém", "Mosteiro dos Jerónimos")]
    for mensagem in ("tira o mosteiro e a torre", "tira o mosteiro, tira a torre", "tira a torre e o mosteiro", "não quero ver nada disso: tira o mosteiro e a torre", "remove os dois, a torre e o mosteiro"):
        assert guarda_de_escopo(contexto, ambos, mensagem) is None, mensagem
    for mensagem in ("não tira o mosteiro, tira a torre", "não tira o mosteiro tira a torre", "tira a torre, não tira o mosteiro", "tira a torre e não tira o mosteiro"):  # B12
        assert guarda_de_escopo(contexto, ambos, mensagem) is not None, mensagem


# ---------------------------------------------------------------- B14 (rodada real pós-B13: R-5b, R-5c, R-2b; D19, D20, D21)

_MSG_IR2 = "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro."


def _item(**campos):
    return ItemDeOperacao.model_validate(_vazio() | campos)


def test_B14_D19_troca_o_passeio_pelo_museu_e_tira_o_passeio_nao_vira_pergunta_confusa():
    """Rodada real IR2 rep 1: substituir_lugar(Passeio→Museu) + remover_atividade(Passeio) ⇒ "No pedido 2 de 2 (tirar Passeio
    de bairro): Qual atividade você quer dizer? 1. Castelo… 2. Museu… 3. Jantar…" (sem o Passeio)."""

    contexto = _mundo_lisboa()
    itens = [
        _item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref="b1"),
        _item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"),
    ]

    plano = planejar_operacoes(contexto, itens, _MSG_IR2, lambda _ref: _museu()).plano

    assert plano.situacao == "validada" and plano.pergunta is None, plano.pergunta
    tipos = [o.tipo for o in plano.operacoes]
    assert tipos.count("substituir_lugar") == 1 and "remover_atividade" not in tipos  # o "tira o Passeio" já foi feito pela troca
    final = _linhas(_estado_final(contexto, plano), 2)
    assert "Museu Nacional do Azulejo" in [n for n, *_ in final] and "Passeio de bairro" not in [n for n, *_ in final]
    assert [n for n, *_ in final].count("Castelo de São Jorge") == 1 and [n for n, *_ in final].count("Jantar em Alfama") == 1  # o resto intacto


def test_B14_D19_a_ordem_inversa_tambem_funciona():
    contexto = _mundo_lisboa()
    itens = [
        _item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"),
        _item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1", hora_de_inicio="12:30", hora_de_fim="14:00"),
    ]
    plano = planejar_operacoes(contexto, itens, "tira o Passeio de bairro e inclui o Museu do Azulejo às 12:30", lambda _ref: _museu()).plano
    assert plano.situacao == "validada"
    assert [o.tipo for o in plano.operacoes] == ["remover_atividade", "adicionar_parada"]


def test_B14_D19_referencia_por_nome_resolve_no_estado_original_mesmo_depois_de_renumerar():
    contexto = _mundo_lisboa()
    itens = [
        _item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Castelo de São Jorge"),
        _item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio="20:00", hora_de_fim="22:00"),
    ]
    plano = planejar_operacoes(contexto, itens, "tira o castelo e passa o jantar para as 20h no dia 2", lambda _r: None).plano
    assert plano.situacao == "validada" and [o.tipo for o in plano.operacoes] == ["remover_atividade", "alterar_horarios"]


def test_B14_D19_a_pergunta_de_ambiguidade_sempre_inclui_a_atividade_citada():
    from app.ia.composto.planejamento import _com_a_atividade_citada
    from app.ia.esclarecimento import pergunta_de_esclarecimento
    from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao

    contexto = _mundo_lisboa()
    # estado "atual" sem o Passeio (já tratado por outra operação): a lista só teria as outras
    dia2 = contexto.proposta.dias[1]
    sem_passeio = contexto.model_copy(update={"proposta": contexto.proposta.model_copy(update={"dias": [contexto.proposta.dias[0], dia2.model_copy(update={"paradas": [p for p in dia2.paradas if p.nome_da_parada != "Passeio de bairro"]}), contexto.proposta.dias[2]]})})
    saida = SaidaDeAlteracao(texto="x", operacao="remover_atividade", parametros=ParametrosDeAlteracao(numero_do_dia=2, nome_da_parada="Passeio de bairro"))
    pergunta, opcoes = pergunta_de_esclarecimento("parada_inexistente", saida, sem_passeio, sem_passeio.proposta.dias[1])
    from app.ia.alteracao import _plano

    plano = _plano(classificacao="esclarecimento", codigo="parada_inexistente", resumo=pergunta, pergunta=pergunta, opcoes=opcoes)
    assert not any("Passeio" in o for o in plano.opcoes)  # o defeito original

    corrigido = _com_a_atividade_citada(plano, contexto, sem_passeio, _item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"))

    assert "Passeio de bairro" in corrigido.opcoes[0] and "Passeio de bairro" in corrigido.pergunta
    assert len(corrigido.opcoes) >= 2


def test_B14_D20_de_manha_sem_espaco_avisa_no_cartao_em_vez_de_ignorar_em_silencio():
    """Rodada real IR2 rep 2: o museu ficou no horário do passeio (12:30) e o cartão não avisou que "de manhã" foi ignorado."""

    contexto = _mundo_lisboa()
    plano = planejar_operacoes(contexto, [_item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref="b1")], _MSG_IR2, lambda _r: _museu()).plano

    assert plano.situacao == "validada"
    assert any(a.startswith("De manhã não há espaço livre para “Museu Nacional do Azulejo”; ficou às 12:30") for a in plano.avisos)
    assert {o.tipo for o in plano.operacoes} == {"substituir_lugar"}  # nada foi movido sem espaço


def test_B14_D20_com_folga_no_periodo_o_servidor_ajusta_a_troca():
    contexto = _ctx([_p("Passeio de bairro", 1, _t("14:00"), _t("15:30")), _p("Jantar", 2, _t("20:00"), _t("21:00"), "restaurante")], dias=1)
    plano = planejar_operacoes(contexto, [_item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1")], "troca o passeio pelo museu de manhã", lambda _r: _museu()).plano

    assert plano.situacao == "validada" and [o.tipo for o in plano.operacoes] == ["substituir_lugar", "alterar_horarios"]
    final = _linhas(_estado_final(contexto, plano), 1)
    museu = next(l for l in final if l[0] == "Museu Nacional do Azulejo")
    assert "09:00" <= museu[1] < "12:00" and museu[2] <= "12:00"  # cabe na manhã e mantém a duração (1h30)
    assert not any("não há espaço" in a for a in plano.avisos)


def test_B14_D20_inclusao_fora_do_periodo_e_refeita_no_horario_livre():
    contexto = _ctx([_p("Almoço", 1, _t("13:00"), _t("14:30"), "restaurante")], dias=1)
    plano = planejar_operacoes(contexto, [_item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:30")], "inclui o museu de manhã", lambda _r: _museu()).plano

    assert plano.situacao == "validada" and len(plano.operacoes) == 1
    assert plano.operacoes[0].hora_de_inicio.hour < 12  # foi para a manhã


def test_B14_D20_periodos_noite_tarde_e_ambiguidade():
    from app.ia.composto.horarios import periodo_dito

    assert periodo_dito("inclui o bar à noite") == "noite" and periodo_dito("de manhã tem algo?") == "manha"
    assert periodo_dito("coloca o museu à tarde") == "tarde"
    assert periodo_dito("chego mais tarde") is None and periodo_dito("amanhã eu vou") is None
    assert periodo_dito("museu de manhã e bar à noite") is None  # dois períodos: não restringe
    assert periodo_dito("inclui o museu") is None


@pytest.mark.parametrize(
    ("nome", "inicio", "avisa"),
    [("Almoço", "10:00", True), ("Almoço", "11:00", False), ("Almoço no Time Out Market", "15:30", True), ("Jantar em Alfama", "16:00", True),
     ("Jantar em Alfama", "19:30", False), ("Café da manhã no hotel", "11:00", True), ("Café da manhã no hotel", "08:00", False), ("Museu", "10:00", False)],
)
def test_B14_D21_refeicao_em_horario_incomum_avisa(nome, inicio, avisa):
    from app.ia.composto.horarios import aviso_de_refeicao

    hora, minuto = inicio.split(":")
    aviso = aviso_de_refeicao(nome, (int(hora) * 60 + int(minuto), 0))
    assert (aviso is not None) is avisa
    if avisa:
        assert "fora do horário comum" in aviso and len(aviso) < 160


def test_B14_D21_alterar_horario_de_refeicao_para_hora_incomum_avisa_no_cartao_sem_bloquear():
    contexto = _mundo_lisboa()
    plano = planejar_operacoes(contexto, [_item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="16:00", hora_de_fim="17:30")], "muda o almoço do dia 3 para as 16h", lambda _r: None).plano

    assert plano.situacao == "validada"  # não bloqueia
    assert any("Almoço no Time Out Market" in a and "fora do horário comum de almoço" in a for a in plano.avisos)


def test_B14_D21_reordenacao_mantem_o_almoco_em_horario_plausivel_e_sem_aviso():
    """Rodada real RO1: o almoço ficava às 10:00. Agora o servidor o mantém a partir das 11:00 e o museu cede o lugar."""

    contexto = _mundo_lisboa()
    plano = planejar_operacoes(contexto, [_item(operacao="reorganizar_sequencia", numero_do_dia=3, nova_ordem=[2, 1])], "Coloca o almoço antes do museu no dia 3.", lambda _r: None).plano

    final = _linhas(_estado_final(contexto, plano), 3)
    assert final == [("Almoço no Time Out Market", "11:00", "12:30"), ("Museu Nacional do Azulejo", "13:00", "15:00")]
    assert not any("fora do horário comum" in a for a in plano.avisos)


def test_B14_o_prompt_orienta_refeicao_periodo_e_troca_com_retirada():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "almoço 11h–15h" in INSTRUCOES_DO_TURNO and "Período dito" in INSTRUCOES_DO_TURNO and "a troca já retira" in INSTRUCOES_DO_TURNO


# ---------------------------------------------------------------- B15 (B14-A1 e ressalvas D21)


def _taberna():
    return Candidato(numero=2, id_google="g2", nome="Taberna da Rua", endereco=None, cidade="Salvador", pais="Brasil",
                     categoria="restaurante", latitude=Decimal("-12.97"), longitude=Decimal("-38.5"))


def _resolver_b15(ref):
    return {"b1": _taberna(), "b2": _museu()}.get(ref)


def test_B15_A1_troca_do_jantar_e_museu_de_manha_o_periodo_vale_so_para_o_museu():
    """Sonda 1 do Revisor: o período vazava para a Taberna (movida para 09:00–10:00) e recusava o plano inteiro."""

    contexto = _ctx([_p("Passeio de bairro", 1, _t("14:00"), _t("15:30")), _p("Jantar", 2, _t("20:00"), _t("21:00"), "restaurante")], dias=1)
    itens = [
        _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Jantar", lugar_ref="b1"),
        _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b2", hora_de_inicio="15:30", hora_de_fim="17:00"),
    ]

    plano = planejar_operacoes(contexto, itens, "troca o jantar pela Taberna da Rua e inclui o museu de manhã", _resolver_b15).plano

    assert plano.situacao == "validada" and plano.pergunta is None  # não foi recusado por causa disso
    final = {n: (i, f) for n, i, f in _linhas(_estado_final(contexto, plano), 1)}
    assert final["Taberna da Rua"] == ("20:00", "21:00")  # a Taberna mantém o horário do jantar
    assert "09:00" <= final["Museu Nacional do Azulejo"][0] < "12:00"  # o museu foi para a manhã
    assert [o.tipo for o in plano.operacoes].count("alterar_horarios") == 0
    assert not any("Taberna" in a for a in plano.avisos)  # sem aviso falso sobre a Taberna


def test_B15_A1_sem_espaco_de_manha_o_aviso_e_so_do_museu():
    """Sonda 2: aviso falso "De manhã não há espaço livre para “Taberna da Rua”"."""

    contexto = _mundo_lisboa()
    itens = [
        _item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref="b1"),
        _item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b2", hora_de_inicio="14:15", hora_de_fim="15:45"),
    ]

    plano = planejar_operacoes(contexto, itens, "troca o jantar pela Taberna da Rua e inclui o museu de manhã", _resolver_b15).plano

    assert plano.situacao == "validada"
    assert not any("Taberna" in a and "não há espaço" in a for a in plano.avisos)
    final = {n: (i, f) for n, i, f in _linhas(_estado_final(contexto, plano), 2)}
    assert final["Taberna da Rua"] == ("19:30", "21:30")  # manteve o horário do jantar


def test_B15_A1_taberna_a_noite_e_museu_depois_do_almoco_sem_aviso_falso():
    """Sonda 3: aviso falso "À noite não há espaço livre para “Museu…”"."""

    contexto = _ctx([_p("Almoço", 1, _t("12:00"), _t("13:30"), "restaurante")], dias=1)
    itens = [
        _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="20:00", hora_de_fim="21:30"),
        _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b2", hora_de_inicio="14:15", hora_de_fim="15:45"),
    ]

    plano = planejar_operacoes(contexto, itens, "coloca a Taberna à noite e o museu depois do almoço", _resolver_b15).plano

    assert plano.situacao == "validada"
    assert not any("não há espaço" in a for a in plano.avisos)
    final = {n: (i, f) for n, i, f in _linhas(_estado_final(contexto, plano), 1)}
    assert final["Museu Nacional do Azulejo"] == ("14:15", "15:45")  # o museu não foi movido para a noite
    assert final["Taberna da Rua"] == ("20:00", "21:30")


def test_B15_periodo_por_item_unidades():
    from app.ia.composto.horarios import _periodo_do_item

    museu = _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b2")
    taberna = _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Jantar", lugar_ref="b1")
    # B19: como no planejador, recebe os itens e o resolvedor (os lugares escolhidos dos outros itens contam como "outra atividade").
    itens, resolver = [museu, taberna], lambda ref: _museu() if ref == "b2" else _taberna()
    mensagem = "troca o jantar pela Taberna da Rua e inclui o museu de manhã"
    assert _periodo_do_item(mensagem, museu, _museu(), 2, itens, None, resolver) == "manha"
    assert _periodo_do_item(mensagem, taberna, _taberna(), 2, itens, None, resolver) is None
    assert _periodo_do_item("inclui o museu de manhã", museu, _museu(), 1, itens, None, resolver) == "manha"  # único item: é dele
    assert _periodo_do_item("coloca a Taberna à noite e o museu depois do almoço", museu, _museu(), 2, itens, None, resolver) is None
    assert _periodo_do_item("museu de manhã e a Taberna à noite", taberna, _taberna(), 2, itens, None, resolver) == "noite"


@pytest.mark.parametrize(
    ("nome", "inicio", "mensagem"),
    [
        ("Almoço no Time Out Market", "16:00", "quero um almoço tardio"),
        ("Almoço", "15:30", "muda o almoço pra mais tarde, um almoço tardio"),
        ("Jantar em Alfama", "16:30", "faz um jantar cedo, às 16:30"),
        ("Café da manhã no hotel", "11:00", "café tarde no domingo"),
    ],
)
def test_B15_D21_refeicao_pedida_fora_do_comum_nao_avisa(nome, inicio, mensagem):
    from app.ia.composto.horarios import aviso_de_refeicao

    h, m = inicio.split(":")
    assert aviso_de_refeicao(nome, (int(h) * 60 + int(m), 0), mensagem=mensagem) is None
    # o mesmo horário, sem o pedido, avisa
    assert aviso_de_refeicao(nome, (int(h) * 60 + int(m), 0), mensagem="muda o horário") is not None


def test_B15_D21_pedido_de_tardio_so_vale_para_a_refeicao_da_oracao():
    from app.ia.composto.horarios import aviso_de_refeicao

    # "jantar cedo" não desliga o aviso do almoço às 16:00
    assert aviso_de_refeicao("Almoço", (16 * 60, 0), mensagem="almoço às 16h e jantar cedo") is not None
    assert aviso_de_refeicao("Jantar", (16 * 60, 0), mensagem="almoço às 16h e jantar cedo") is None


@pytest.mark.parametrize(("nome", "tipo", "inicio", "avisa"), [
    ("Taberna da Rua", "restaurante", "16:00", True),      # restaurante fora de qualquer janela de refeição
    ("Taberna da Rua", "restaurante", "13:00", False),
    ("Taberna da Rua", "restaurante", "20:00", False),
    ("Taberna da Rua", None, "16:00", False),              # sem tipo e sem nome de refeição: não se sabe
    ("Brunch no Largo", "restaurante", "10:45", False),     # brunch/lanche/café não são refeição
    ("Lanche da tarde", "restaurante", "16:30", False),
    ("Cafeteria Central", "restaurante", "16:00", False),
    ("Padaria Pão Quente", "restaurante", "16:00", False),
    ("Bar do Zé", "restaurante", "16:00", False),
])
def test_B15_D21_reconhece_restaurante_pelo_tipo_e_exclui_lanche_brunch_cafe(nome, tipo, inicio, avisa):
    from app.ia.composto.horarios import aviso_de_refeicao

    h, m = inicio.split(":")
    assert (aviso_de_refeicao(nome, (int(h) * 60 + int(m), 0), tipo=tipo) is not None) is avisa


def test_B15_D21_troca_do_jantar_por_restaurante_herda_a_identidade_de_refeicao():
    """Revisão B14-M1: trocar "Jantar em Alfama" por "Taberna da Rua" às 16:00 não pode perder o aviso de jantar."""

    contexto = _ctx([_p("Jantar em Alfama", 1, _t("16:00"), _t("17:30"), "restaurante")], dias=1)

    plano = planejar_operacoes(contexto, [_item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Jantar em Alfama", lugar_ref="b1")], "troca o jantar pela Taberna da Rua", _resolver_b15).plano

    assert plano.situacao == "validada"
    assert any("fora do horário comum de jantar" in a for a in plano.avisos)


def test_B15_D21_pedido_explicito_de_almoco_tardio_nao_gera_aviso_no_plano():
    contexto = _mundo_lisboa()
    plano = planejar_operacoes(contexto, [_item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="16:00", hora_de_fim="17:30")], "quero um almoço tardio no dia 3, às 16h", lambda _r: None).plano
    assert plano.situacao == "validada" and not any("fora do horário comum" in a for a in plano.avisos)


# ---------------------------------------------------------------- B16 (rodada real pós-B15: R-5c, período no substituir_lugar)


def _propor_com_museu(contexto, mensagem, *itens):
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=mensagem, recentes=(), pesquisar=None, anteriores=())
    executor.resolver = lambda _ref: _museu()
    corpo = json.dumps({"operacoes": [_vazio() | i for i in itens]})
    return executor, json.loads(asyncio.run(executor.executar(NOME_PROPOR, corpo)))


_TROCA_IR2 = dict(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref="b1")


def test_B16_mensagem_real_do_jsonl_manha_sem_espaco_aviso_no_cartao_no_resumo_e_na_fala():
    """JSONL pós-B15 (IR2 reps 2 e 3): Castelo 10:00–12:00, Passeio 12:30–14:00, Jantar 19:30–21:30. A manhã útil começa às 09:00
    (`_JANELA_DO_DIA`); um museu de 90 min + folga de 15 min antes das 10:00 exigiria início às 08:15: não cabe. Mantém a faixa
    herdada e AVISA, em `avisos`, no `motivo` do resumo e no texto do cartão (a fala publicada)."""

    from app.ia.assistente import texto_de_alteracao_preparada

    contexto = _mundo_lisboa()
    executor, resposta = _propor_com_museu(contexto, _MSG_IR2, _TROCA_IR2)

    assert resposta["preparada"] is True
    plano = executor.plano
    aviso = "De manhã não há espaço livre para “Museu Nacional do Azulejo”; ficou às 12:30."
    assert aviso in plano.avisos and aviso in resposta["avisos"]
    assert aviso in (plano.resumo_estruturado.motivo or "")
    assert aviso in plano.resumo and aviso in texto_de_alteracao_preparada(plano.resumo)
    assert [o.tipo for o in plano.operacoes] == ["substituir_lugar"]  # nada movido sem espaço; Castelo e Jantar intactos
    final = _linhas(_estado_final(contexto, plano), 2)
    assert ("Museu Nacional do Azulejo", "12:30", "14:00") in final and ("Castelo de São Jorge", "10:00", "12:00") in final


@pytest.mark.parametrize("campos", [dict(), dict(hora_de_inicio="12:30", hora_de_fim="14:00"), dict(hora_de_inicio="09:00", hora_de_fim="10:30")])
def test_B16_aviso_independe_de_o_modelo_passar_horario(campos):
    executor, resposta = _propor_com_museu(_mundo_lisboa(), _MSG_IR2, _TROCA_IR2 | campos)
    assert resposta["preparada"] is True and any(a.startswith("De manhã não há espaço livre") for a in executor.plano.avisos)


def test_B16_com_espaco_a_troca_vai_para_a_manha_sem_aviso():
    """Castelo às 11:00: 09:00–10:30 + folga 15 min ≤ 11:00 ⇒ cabe; o museu herda a duração do passeio (1h30)."""

    dia2 = [_p("Castelo de São Jorge", 1, _t("11:00"), _t("12:00")), _p("Passeio de bairro", 2, _t("12:30"), _t("14:00")), _p("Jantar em Alfama", 3, _t("19:30"), _t("21:30"), "restaurante")]
    contexto = _ctx(_dia1_real(), dia2, dias=2)
    executor, resposta = _propor_com_museu(contexto, _MSG_IR2, _TROCA_IR2)

    assert resposta["preparada"] is True and not any("não há espaço" in a or "não coube" in a for a in executor.plano.avisos)
    museu = next(l for l in _linhas(_estado_final(contexto, executor.plano), 2) if l[0] == "Museu Nacional do Azulejo")
    assert museu[1] == "09:00" and museu[2] == "10:30"
    assert "não há espaço" not in executor.plano.resumo


def test_B16_sem_periodo_o_comportamento_e_o_de_antes():
    contexto = _mundo_lisboa()
    executor, resposta = _propor_com_museu(contexto, "Troca o Passeio de bairro pelo Museu do Azulejo no dia 2.", _TROCA_IR2)

    assert resposta["preparada"] is True
    assert not any("espaço livre" in a for a in executor.plano.avisos) and "espaço livre" not in executor.plano.resumo
    assert executor.plano.resumo_estruturado.motivo is None
    assert ("Museu Nacional do Azulejo", "12:30", "14:00") in _linhas(_estado_final(contexto, executor.plano), 2)


def test_B16_periodo_de_outra_oracao_nao_contamina_a_troca():
    """"Troca o Passeio pelo museu e coloca o Jantar de manhã": o período é do jantar, não do museu (mesma regra por oração da D20)."""

    contexto = _mundo_lisboa()
    executor, resposta = _propor_com_museu(
        contexto,
        "Troca o Passeio de bairro pelo Museu do Azulejo e coloca o Jantar de manhã.",
        _TROCA_IR2,
        dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio="09:00", hora_de_fim="10:00"),
    )
    # o Jantar pode gerar pergunta/aviso próprio; o museu não herda o "de manhã"
    plano = executor.plano or executor.plano_recusado
    assert not any("Museu Nacional do Azulejo" in a and "espaço livre" in a for a in plano.avisos)
    if resposta["preparada"]:
        assert ("Museu Nacional do Azulejo", "12:30", "14:00") in _linhas(_estado_final(contexto, plano), 2)


def test_B16_duas_inclusoes_o_periodo_vale_so_para_a_oracao_do_museu():
    contexto = _mundo_lisboa()
    plano = planejar_operacoes(
        contexto,
        [_TROCA_ITEM(), _item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b2", hora_de_inicio="15:00", hora_de_fim="16:00")],
        "Troca o Passeio de bairro pelo Museu do Azulejo de manhã e inclui o Mercado às 15:00.",
        lambda ref: _museu() if ref == "b1" else Candidato(numero=2, id_google="g2", nome="Mercado", endereco=None, cidade="Salvador", pais="Brasil", categoria=None, latitude=Decimal("-12.97"), longitude=Decimal("-38.5")),
    ).plano

    assert plano.situacao == "validada", plano.pergunta
    assert any("Museu Nacional do Azulejo" in a and "espaço livre" in a for a in plano.avisos)
    assert not any("Mercado" in a and "espaço livre" in a for a in plano.avisos)
    assert ("Mercado", "15:00", "16:00") in _linhas(_estado_final(contexto, plano), 2)


def _TROCA_ITEM():
    return _item(**_TROCA_IR2)


# ---------------------------------------------------------------- B18 (Conferência B16–B17: B16-M1, B17-B1/B2/B3, B16-B1)


def _mundo_com_folga():
    """Dia 1 com espaço em toda a manhã, tarde e noite: o período dito só é recusado por falta de espaço, nunca por regra."""
    dia = [_p("Castelo de São Jorge", 1, _t("13:00"), _t("14:00")), _p("Passeio de bairro", 2, _t("15:00"), _t("16:30")), _p("Jantar em Alfama", 3, _t("21:00"), _t("22:00"), "restaurante")]
    return _ctx(dia, dias=1)


@pytest.mark.parametrize(
    "mensagem",
    [
        "Troca o Passeio de bairro pelo Museu do Azulejo e o jantar fica de noite.",
        "Troca o Passeio de bairro pelo Museu do Azulejo e o Castelo continua de manhã.",
        "Troca o Passeio de bairro pelo Museu do Azulejo; chego de manhã.",
        "Troca o Passeio de bairro pelo Museu do Azulejo, chegamos à noite.",
    ],
)
def test_B18_M1_periodo_de_oracao_sobre_outra_atividade_ou_chegada_nao_contamina(mensagem):
    contexto = _mundo_com_folga()
    plano = planejar_operacoes(contexto, [_item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1")], mensagem, lambda _r: _museu()).plano

    assert plano.situacao == "validada", plano.pergunta
    assert [o.tipo for o in plano.operacoes] == ["substituir_lugar"]  # nada de alterar_horarios extra: o museu não foi movido
    assert not any("espaço livre" in a or "não coube" in a for a in plano.avisos)
    assert ("Museu Nacional do Azulejo", "15:00", "16:30") in _linhas(_estado_final(contexto, plano), 1)


def test_B18_M1_periodo_do_proprio_lugar_continua_valendo_com_outras_atividades_citadas():
    contexto = _mundo_com_folga()
    plano = planejar_operacoes(contexto, [_item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1")], "Troca o Passeio de bairro pelo Museu do Azulejo de manhã, o jantar fica como está.", lambda _r: _museu()).plano

    museu = next(l for l in _linhas(_estado_final(contexto, plano), 1) if l[0] == "Museu Nacional do Azulejo")
    assert "09:00" <= museu[1] < "12:00"


def test_B18_B16B1_motivo_ja_existente_nao_e_concatenado_com_o_aviso():
    from app.ia.composto.horarios import _destacar_periodo
    from app.esquemas.alteracao import ResumoEstruturado

    plano = planejar_operacoes(_mundo_com_folga(), [_item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1")], "Troca o Passeio de bairro pelo Museu do Azulejo.", lambda _r: _museu()).plano
    com_motivo = plano.model_copy(update={"resumo_estruturado": plano.resumo_estruturado.model_copy(update={"motivo": "Porque sim."})})
    aviso = "De manhã não há espaço livre para “X”; ficou às 12:30."

    depois = _destacar_periodo(com_motivo, [aviso])

    assert depois.resumo_estruturado.motivo == "Porque sim."  # sem duplicar o aviso no cartão (ele segue em avisos e no resumo)
    assert aviso in depois.resumo


# ---------------------------------------------------------------- B19 (Conferência B18: B18-M1 regressão; "voo é à noite")


def _plano_do_museu(mensagem, operacao="substituir_lugar"):
    contexto = _mundo_com_folga()
    item = (
        _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1")
        if operacao == "substituir_lugar"
        else _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="19:00", hora_de_fim="20:00")
    )
    return contexto, planejar_operacoes(contexto, [item], mensagem, lambda _r: _museu()).plano


def _inicio_do_museu(contexto, plano):
    return next(l for l in _linhas(_estado_final(contexto, plano), 1) if l[0] == "Museu Nacional do Azulejo")[1]


@pytest.mark.parametrize(
    "mensagem,operacao,faixa",
    [
        ("Inclui o museu, de manhã antes do Castelo.", "adicionar_parada", ("09:00", "12:00")),
        ("Troca o Passeio de bairro pelo Museu do Azulejo, de manhã antes do Castelo.", "substituir_lugar", ("09:00", "12:00")),
        ("Troca o Passeio de bairro pelo Museu do Azulejo e põe ele de manhã antes do Castelo.", "substituir_lugar", ("09:00", "12:00")),
        ("Troca o Passeio de bairro pelo Museu do Azulejo, à noite depois do jantar.", "substituir_lugar", ("18:00", "24:00")),
    ],
)
def test_B19_M1_referencia_de_horario_nao_e_outra_atividade_e_o_periodo_e_aplicado(mensagem, operacao, faixa):
    contexto, plano = _plano_do_museu(mensagem, operacao)

    assert plano.situacao == "validada", plano.pergunta
    inicio = _inicio_do_museu(contexto, plano)
    assert faixa[0] <= inicio < faixa[1], (mensagem, inicio, plano.avisos)  # ou foi aplicado, ou há aviso (abaixo)


@pytest.mark.parametrize(
    "mensagem",
    [
        "Troca o Passeio de bairro pelo Museu do Azulejo e o jantar fica de noite.",
        "Troca o Passeio de bairro pelo Museu do Azulejo e o Castelo continua de manhã.",
        "Troca o Passeio de bairro pelo Museu do Azulejo; chego de manhã.",
        "Troca o Passeio de bairro pelo Museu do Azulejo, o voo é à noite.",
        "Troca o Passeio de bairro pelo Museu do Azulejo e o voo chega à noite.",
    ],
)
def test_B19_M1_b16_continua_resolvido_outras_atividades_chegada_e_voo_nao_contaminam(mensagem):
    contexto, plano = _plano_do_museu(mensagem)

    assert [o.tipo for o in plano.operacoes] == ["substituir_lugar"]
    assert _inicio_do_museu(contexto, plano) == "15:00" and not any("espaço livre" in a for a in plano.avisos)


def test_B19_dois_itens_pronome_herda_o_item_da_oracao_anterior():
    contexto = _mundo_com_folga()
    mercado = Candidato(numero=2, id_google="g2", nome="Mercado", endereco=None, cidade="Salvador", pais="Brasil", categoria=None, latitude=Decimal("-12.97"), longitude=Decimal("-38.5"))
    itens = [
        _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Passeio de bairro", lugar_ref="b1"),
        _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b2", hora_de_inicio="17:00", hora_de_fim="18:00"),
    ]
    plano = planejar_operacoes(contexto, itens, "Inclui o Mercado às 17:00 e troca o Passeio de bairro pelo Museu do Azulejo, põe ele de manhã antes do Castelo.", lambda ref: _museu() if ref == "b1" else mercado).plano

    assert plano.situacao == "validada", plano.pergunta
    linhas = _linhas(_estado_final(contexto, plano), 1)
    assert "09:00" <= next(l for l in linhas if l[0] == "Museu Nacional do Azulejo")[1] < "12:00"  # o "ele" é o museu
    assert ("Mercado", "17:00", "18:00") in linhas  # o período não vai para o mercado


# ---------------------------------------------------------------- B20 (Conferência B19: referência com o nome do próprio item; "porém" sem vírgula)


def test_B20_nome_do_item_dentro_da_referencia_nao_e_dono_do_periodo():
    from app.ia.composto.horarios import _periodo_do_item

    museu = _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b2")
    taberna = _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1")
    itens, resolver = [museu, taberna], lambda ref: _museu() if ref == "b2" else _taberna()
    mensagem = "Inclui a Taberna à noite depois do museu e o Museu de manhã"

    assert _periodo_do_item(mensagem, museu, _museu(), 2, itens, None, resolver) == "manha"
    assert _periodo_do_item(mensagem, taberna, _taberna(), 2, itens, None, resolver) == "noite"


@pytest.mark.parametrize("mensagem", ["inclui o museu de manhã porém o jantar fica de noite", "inclui o museu de manhã, porém o jantar fica de noite", "inclui o museu de manhã mas o jantar fica de noite"])
def test_B20_porem_com_ou_sem_virgula_divide_a_oracao(mensagem):
    from app.ia.composto.horarios import _periodo_do_item

    contexto = _mundo_com_folga()
    museu = _item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1")

    assert _periodo_do_item(mensagem, museu, _museu(), 1, [museu], contexto, lambda _r: _museu()) == "manha"
