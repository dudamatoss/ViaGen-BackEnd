"""Tarefa 11 / B1: escopo, chegada com consentimento, viabilidade geográfica, resumo estruturado e fala curta.

Sem banco, sem OpenAI e sem Google: usa o planejador/executor com contexto em memória.
"""

import asyncio
import json
import re
import uuid

import pytest

from app.ia.composto.escopo import guarda_de_escopo, guarda_de_troca
from app.ia.composto.linguagem import dias_citados
from app.ia.composto.planejamento import planejar_operacoes
from app.ia.composto.tipos import ItemDeOperacao
from app.ia.ferramentas import NOME_PROPOR, ExecutorDeFerramentas
from app.servicos.resumo_da_alteracao import MAXIMO_DE_MUDANCAS, montar_resumo_estruturado, resumo_curto
from app.ia.turno import LIMITE_DE_CARACTERES_DA_FALA, LIMITE_DE_ITENS_DA_FALA, LIMITE_DE_LINHAS_DA_FALA, limitar_fala
from app.ia.viabilidade import checar_viabilidade
from tests.test_assistente_b3 import _ctx, _dia1_de_voo, _estado_final, _linhas, _p, _plano, _t
from tests.test_assistente_b33 import _tres_dias


def _itens(*dicts):
    base = {k: None for k in ItemDeOperacao.model_fields}
    return [ItemDeOperacao.model_validate({**base, **d}) for d in dicts]


# ---------- D1: chegada ----------


def test_chegada_as_12h_adapta_so_o_primeiro_dia_e_pergunta_antes_de_mexer_em_outro():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])

    pergunta = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00")).plano

    assert pergunta.codigo == "chegada_atividade_nao_cabe" and pergunta.pode_executar is False
    assert pergunta.operacoes == [] and pergunta.situacao != "validada"
    assert "Passar para o dia 2" in pergunta.opcoes and "Retirar do roteiro" in pergunta.opcoes
    assert "Castelo" not in pergunta.resumo  # o dia 2 nem é citado como atividade


def test_chegada_sem_atividade_que_nao_cabe_so_reajusta_horarios_do_dia_citado():
    contexto = _ctx(
        [_p("Chegada", 1, _t("08:00"), _t("09:00"), "chegada"), _p("Museu", 2, _t("11:00"), _t("14:00")), _p("Jantar", 3, _t("20:00"), _t("21:00"), "restaurante")],
        [_p("Castelo", 1, _t("10:00"), _t("12:00"))],
    )

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00")).plano

    assert plano.situacao == "validada" and {o.numero_do_dia for o in plano.operacoes} == {1}
    assert all(o.tipo in ("alterar_horarios", "definir_aeroporto_chegada") for o in plano.operacoes)  # + hora do voo (D10)
    assert plano.resumo_estruturado.entendi == "Você chega no dia 1 às 12:00."
    assert plano.resumo_estruturado.motivo  # reorganização: o motivo vem junto
    assert not any(a.numero_do_dia == 2 for a in plano.resumo_estruturado.afetadas)
    dia2 = _linhas(_estado_final(contexto, plano), 2)
    assert dia2 == [("Castelo", "10:00", "12:00")]  # o dia 2 ficou como estava


def test_passar_para_dia_so_vai_para_o_dia_escolhido():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])

    plano = _plano(
        contexto,
        dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2),
    ).plano

    assert plano.situacao == "validada"
    assert {o.numero_do_dia_destino for o in plano.operacoes if o.tipo == "transferir_entre_dias"} == {2}
    assert any("vão do dia 1 para o dia 2" in m for m in plano.resumo_estruturado.mudancas)


def test_retirar_sem_dia_seguinte_nao_pergunta_e_diz_o_motivo():
    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("11:00"))], dias=1)

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="14:00")).plano

    assert [o.tipo for o in plano.operacoes] == ["definir_aeroporto_chegada", "remover_atividade"]  # + hora do voo (D10)
    assert plano.resumo_estruturado.motivo == "Não cabe depois da chegada às 14:00."
    assert [(a.nome, a.acao) for a in plano.resumo_estruturado.afetadas] == [("Museu", "removida")]


# ---------- D2: escopo ----------


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        ("vou chegar às 12h, adapte o primeiro dia", {1}),
        ("muda o dia 2 e o dia 3", {2, 3}),
        ("nos dias 1 a 3", {1, 2, 3}),
        ("no 2º dia", {2}),
        ("tira o almoço", set()),
        ("chego no dia 15 de dezembro", set()),
    ],
)
def test_dias_citados(mensagem, esperado):
    contexto = _tres_dias([_p("A", 1, _t("09:00"), _t("10:00"))], [_p("B", 1, _t("09:00"), _t("10:00"))])
    assert dias_citados(contexto, mensagem) == esperado


def test_guarda_de_escopo_pergunta_quando_o_plano_mexe_em_dia_nao_citado():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00"))

    resultado = guarda_de_escopo(contexto, itens, "vou chegar às 12h, adapte o primeiro dia")

    assert resultado is not None and resultado.plano.codigo == "escopo_nao_pedido"
    assert resultado.plano.opcoes == ["Só o dia 1", "Incluir o dia 2"]


def test_guarda_de_escopo_deixa_passar_o_dia_citado_e_a_resposta_curta_sem_dia():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mosteiro", hora_de_inicio="10:30", hora_de_fim="12:00"))
    assert guarda_de_escopo(contexto, itens, "adapte o primeiro dia") is None
    assert guarda_de_escopo(contexto, itens, "pode ser") is None  # sem dia citado: não restringe
    assert guarda_de_escopo(contexto, _itens(dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00")), "refaz tudo do zero") is None


def test_guarda_de_escopo_com_escolha_ja_feita_nao_pede_consentimento_de_novo():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    itens = _itens(dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2))
    assert guarda_de_escopo(contexto, itens, "passa para o dia 2") is None


def test_guarda_de_escopo_pergunta_antes_de_retirar_atividade_nao_citada():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"))

    assert guarda_de_escopo(contexto, itens, "vou chegar às 12h") is not None
    assert guarda_de_escopo(contexto, itens, "tira o Museu") is None
    assert guarda_de_escopo(contexto, itens, "não quero mais ir lá, pode cancelar") is None  # verbo de tirar licencia


def test_guarda_de_troca_segue_ativa_em_pedido_de_chegada():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(
        dict(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", hora_de_inicio="21:00", hora_de_fim="22:00"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"),
    )
    assert guarda_de_troca(contexto, itens, "meu voo atrasou, inclui o Bar X depois") is not None


def test_executor_recusa_dia_fora_do_escopo_com_dica_e_sem_plano():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="adapte o primeiro dia", recentes=(), pesquisar=None)
    corpo = json.dumps({"operacoes": [{k: None for k in ItemDeOperacao.model_fields} | dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00")]})

    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, corpo)))

    assert resposta["preparada"] is False and resposta["codigo"] == "escopo_nao_pedido"
    assert "Não altere nada fora do que ela pediu" in resposta["instrucao"]
    assert executor.plano is None and executor.plano_recusado is not None


# ---------- D4: viabilidade ----------


def _contexto_rio():
    from tests.test_assistente_b2 import _contexto_com_proposta

    return _contexto_com_proposta()


def test_viabilidade_recusa_cidade_fora_da_viagem_com_alternativas_reais():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Coliseu", cidade="Roma", pais="Itália", hora_de_inicio="15:00", hora_de_fim="17:00"))

    recusa, avisos = checar_viabilidade(contexto, itens, lambda _ref: None)

    assert recusa is not None and recusa.plano.codigo == "inviavel_geografico" and recusa.plano.situacao != "validada"
    assert "Roma" in recusa.plano.pergunta and "não faz parte desta viagem" in recusa.plano.pergunta
    assert len(recusa.plano.pergunta) < 400 and recusa.plano.opcoes


def test_viabilidade_deixa_passar_a_cidade_do_dia():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    cidade = next(p.cidade for p in contexto.proposta.dias[1].paradas)
    itens = _itens(dict(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Bar X", cidade=cidade, pais="Portugal", hora_de_inicio="20:00", hora_de_fim="21:00"))

    assert checar_viabilidade(contexto, itens, lambda _ref: None) == (None, [])


def test_viabilidade_nao_chama_nada_externo():
    # A função só lê o contexto: sem sessão, sem rede (não há argumento para isso).
    import inspect

    assert not inspect.iscoroutinefunction(checar_viabilidade)


# ---------- D3: resumo estruturado e fala ----------


def test_resumo_agrupa_e_limita_a_quatro_mudancas():
    contexto = _ctx([_p(f"Atividade {i}", i, _t(f"{8 + i:02d}:00"), _t(f"{8 + i:02d}:30")) for i in range(1, 8)], dias=1)

    plano = _plano(contexto, dict(operacao="deslocar_a_partir_de", numero_do_dia=1, ordem_no_dia=1, minutos=15)).plano

    estruturado = plano.resumo_estruturado
    assert len(estruturado.mudancas) <= MAXIMO_DE_MUDANCAS and len(estruturado.mudancas) == 1
    assert "7 atividades do dia 1 têm o horário ajustado" in estruturado.mudancas[0]
    assert len(estruturado.entendi) <= 160
    assert len(plano.resumo) <= 480 and not re.search(r"(^|\s)\d+\. [A-Z]", plano.resumo.split("Atividade 1")[0])


def test_resumo_mais_mudancas_conta_o_que_nao_coube():
    contexto = _ctx([_p(f"A{i}", i, _t(f"{8 + i:02d}:00"), _t(f"{8 + i:02d}:30")) for i in range(1, 7)], dias=1)
    itens = [dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada=f"A{i}") for i in range(1, 6)]

    plano = _plano(contexto, *itens).plano

    assert len(plano.resumo_estruturado.mudancas) == 1  # as 5 retiradas viram uma linha
    operacoes = plano.operacoes
    muitas = montar_resumo_estruturado(
        [*operacoes[:1], *[o.model_copy(update={"numero_do_dia": d, "tipo": "alterar_horarios"}) for d, o in zip(range(2, 7), operacoes[:5])]]
    )
    assert len(muitas.mudancas) == MAXIMO_DE_MUDANCAS and muitas.mais_mudancas >= 1
    assert "mais" in resumo_curto(muitas)


def test_limitar_fala_respeita_caracteres_linhas_e_itens():
    longo = "Uma frase completa e clara sobre a viagem. " * 30
    assert len(limitar_fala(longo)) <= LIMITE_DE_CARACTERES_DA_FALA and limitar_fala(longo).endswith(".")
    lista = "Veja:\n" + "\n".join(f"{i}. item {i}" for i in range(1, 9))
    assert limitar_fala(lista).count("item") == LIMITE_DE_ITENS_DA_FALA
    assert len(limitar_fala("\n".join(f"linha {i}" for i in range(20))).splitlines()) == LIMITE_DE_LINHAS_DA_FALA
    assert limitar_fala("Oi.") == "Oi."


def test_texto_do_cartao_cabe_em_600_caracteres():
    from app.ia.assistente import texto_de_alteracao_preparada

    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    plano = _plano(
        contexto,
        dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2),
    ).plano

    fala = texto_de_alteracao_preparada(plano.resumo)

    assert len(fala) <= 600 and fala.startswith("Preparei esta alteração") and fala.endswith("Nada foi aplicado ainda.")
    assert not re.search(r"\s2\. ", fala)  # sem lista numerada


def test_plano_da_linha_reconstroi_o_resumo_estruturado():
    from types import SimpleNamespace

    from app.servicos.confirmacao_de_alteracao import plano_da_linha

    contexto = _ctx([_p("Museu", 1, _t("09:00"), _t("11:00"))], dias=1)
    plano = _plano(contexto, dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu")).plano
    operacao = plano.operacoes[0]
    linha = SimpleNamespace(
        operacoes=[operacao.model_dump(mode="json")], situacao="pendente", id=uuid.uuid4(), referencia="x", explicacao=plano.resumo,
        tipo="plano_composto", data_criacao=None,
    )

    reconstruido = plano_da_linha(linha, executada=False)

    assert reconstruido.resumo_estruturado is not None and reconstruido.resumo_estruturado.mudancas == ["Uma atividade sai do roteiro (dia 1)."]
    assert reconstruido.resumo_estruturado.afetadas[0].nome == "Museu"


# =====================================================================================
# B3 (correções da revisão REPROVADA): A1, A2/D-C1, A3, A4, A5, D13, M1–M8, D12, D-C2
# =====================================================================================

from decimal import Decimal

from app.servicos.recomendacoes import Candidato
from app.servicos.resumo_da_alteracao import separar_impactos


def _pergunta_da_guarda(contexto, itens, mensagem):
    resultado = guarda_de_escopo(contexto, itens, mensagem)
    assert resultado is not None
    return resultado.plano.resumo  # é o texto que o assistente publica e que entra no histórico


def test_A1_resposta_a_pergunta_da_guarda_autoriza_o_escopo_oferecido():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Museu", hora_de_inicio="12:30", hora_de_fim="13:30"),
        dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00"),
    )
    original = "vou chegar às 12h, adapte o primeiro dia"
    pergunta = _pergunta_da_guarda(contexto, itens, original)
    anteriores = (original, pergunta)

    # Turno 2: "Incluir o dia 2" cita só o dia 2, mas autoriza os dois dias que a pergunta ofereceu.
    assert guarda_de_escopo(contexto, itens, "Incluir o dia 2", anteriores) is None
    assert guarda_de_escopo(contexto, itens, "pode", anteriores) is None
    # "Só o dia 1" volta ao escopo da mensagem: o plano com o dia 2 continua barrado.
    assert guarda_de_escopo(contexto, itens, "Só o dia 1", anteriores) is not None
    # Sem a pergunta da guarda na fala anterior, a resposta curta não herda nada.
    assert guarda_de_escopo(contexto, itens, "Incluir o dia 2", (original, "Qualquer outra fala.")) is not None


def test_A2_passa_a_atividade_nomeada_para_o_dia_n_nao_exige_citar_o_dia_de_origem():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"))], [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    mover = _itens(dict(operacao="transferir_entre_dias", numero_do_dia=2, nome_da_parada="Castelo", numero_do_dia_destino=1))

    assert guarda_de_escopo(contexto, mover, "passa o Castelo para o dia 1") is None  # origem (dia 2) não citada
    assert guarda_de_escopo(contexto, mover, "passa isso para o dia 1") is None  # destino citado licencia a origem
    # Destino não citado e a atividade não é nomeada: segue barrado (a pessoa falou só do dia 1).
    para_o_dia_2 = _itens(dict(operacao="transferir_entre_dias", numero_do_dia=1, nome_da_parada="Mirante", numero_do_dia_destino=2))
    assert guarda_de_escopo(contexto, para_o_dia_2, "muda o dia 1") is not None


def test_A2_atividade_nomeada_nao_e_barrada_pelo_dia_dela():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00"))
    assert guarda_de_escopo(contexto, itens, "no dia 1 sobra tempo; o Castelo começa às 11h") is None


def test_A3_manter_e_mudar_a_chegada_tem_caminho_real_e_nao_repete_a_pergunta():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    chegada = dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00")

    primeira = _plano(contexto, chegada).plano
    assert primeira.codigo == "chegada_atividade_nao_cabe"
    manter = _plano(contexto, {**chegada, "se_nao_couber": "manter"}).plano
    assert manter.codigo == "chegada_novo_horario" and manter.codigo != primeira.codigo
    assert "A que horas você consegue chegar?" in manter.pergunta and "até as" in manter.pergunta
    assert manter.operacoes == [] and manter.pode_executar is False
    # Com o novo horário (cedo o bastante), o plano sai sem nova pergunta de "não cabe".
    novo = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="07:00")).plano
    assert novo.codigo not in ("chegada_atividade_nao_cabe", "chegada_novo_horario")


def test_A4_impactos_tecnicos_vao_para_detalhes_e_a_retirada_nao_se_repete():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="retirar")).plano
    assert any("aplicadas juntas" in i for i in plano.impactos)  # antes do filtro do executor

    separado = separar_impactos(plano)

    assert not any("foi gravado" in i or "aplicadas juntas" in i or "não são apagados" in i for i in separado.impactos)
    assert any("foi gravado" in d for d in separado.detalhes) and any("aplicadas juntas" in d for d in separado.detalhes)
    estruturado = separado.resumo_estruturado
    nomes = [a.nome for a in estruturado.afetadas if a.acao == "removida"]
    assert nomes and all(nome not in " ".join(estruturado.mudancas) for nome in nomes)  # mudancas não repete o nome
    assert all(nome not in (estruturado.motivo or "") for nome in nomes)  # nem o motivo
    assert "Saem:" in separado.resumo  # o texto do histórico leva os nomes


def test_A4_executor_entrega_o_plano_ja_separado():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="chego às 15h no dia 1, retira o que não cabe", recentes=(), pesquisar=None)
    item = {k: None for k in ItemDeOperacao.model_fields} | dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="retirar")

    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps({"operacoes": [item]}))))

    assert resposta["preparada"] is True
    assert executor.plano.detalhes and not any("foi gravado" in i for i in executor.plano.impactos)


def test_M1_destino_invalido_vira_pergunta_e_nunca_cai_no_dia_seguinte():
    contexto = _ctx(_dia1_de_voo(), [_p("Praia", 1, _t("08:00"), _t("09:00"))])
    base = dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="passar_para_dia")

    for destino in (5, 1, None):
        plano = _plano(contexto, {**base, "numero_do_dia_destino": destino}).plano
        assert plano.codigo == "dia_inexistente" and plano.operacoes == [], destino
        assert plano.opcoes == ["Passar para o dia 2"]
    assert _plano(contexto, {**base, "numero_do_dia_destino": 2}).plano.situacao == "validada"


def test_M2_ritmo_sem_dia_com_dia_citado_pergunta_e_verbo_generico_nao_libera_remocao():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    ritmo = _itens(dict(operacao="ajustar_ritmo", nivel="tranquilo", numero_do_dia=None))

    pergunta = guarda_de_escopo(contexto, ritmo, "deixa o dia 2 mais tranquilo")
    assert pergunta is not None and pergunta.plano.opcoes == ["Só o dia 2", "Todos os dias"]
    assert guarda_de_escopo(contexto, ritmo, "deixa tudo mais tranquilo") is None
    assert guarda_de_escopo(contexto, ritmo, "deixa o roteiro mais tranquilo") is None  # sem dia citado

    remover_outra = _itens(
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço", hora_de_inicio="13:00", hora_de_fim="14:00"),
        dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"),
    )
    # "muda o horário do almoço" tem o verbo genérico "muda o": não licencia tirar o Museu, que não foi citado.
    assert guarda_de_escopo(contexto, remover_outra, "muda o horário do almoço") is not None
    # Com verbo de tirar sobrando, a retirada pelo tipo continua licenciada.
    assert guarda_de_escopo(contexto, remover_outra[1:], "tira o que for preciso") is None


def test_M3_datas_nao_viram_dia_e_ordinais_coordenados_valem():
    contexto = _tres_dias([_p("A", 1, _t("09:00"), _t("10:00"))], [_p("B", 1, _t("09:00"), _t("10:00"))])
    assert dias_citados(contexto, "no dia 15/12 chego mais tarde") == set()
    assert dias_citados(contexto, "dia 15 de dezembro") == set()
    assert dias_citados(contexto, "no dia 15 chego tarde") == set()  # 15 não existe numa viagem de 3 dias
    assert dias_citados(contexto, "primeiro e segundo dia") == {1, 2}
    assert dias_citados(contexto, "primeiro, segundo e terceiro dias") == {1, 2, 3}
    assert dias_citados(contexto, "dia 2") == {2}


def test_M4_post_e_get_do_calculo_usam_os_mesmos_estados():
    from app.servicos.disponibilidade_de_deslocamento import estado_com_ponto, estado_da_parada
    from tests.test_disponibilidade_deslocamento import _com_lugar, _lugar, _parada

    generica_com_lugar_sem_coordenada = _parada(1, tipo=None, nome="Almoço", lugar=uuid.uuid4())
    sem_coord = _lugar(generica_com_lugar_sem_coordenada.id_lugar, None, None)
    # GET: a genérica antiga com lugar ligado (sem coordenada) é "a identificar", e o POST do cálculo a trata igual.
    assert estado_da_parada(generica_com_lugar_sem_coordenada, {sem_coord.id: sem_coord}) == "a_identificar"
    assert estado_com_ponto(generica_com_lugar_sem_coordenada, False) == "sem_local"  # depois da identificação falhar
    assert estado_com_ponto(generica_com_lugar_sem_coordenada, True) == "localizada"
    chegada = _parada(2, "chegada", nome="Chegada")
    assert estado_com_ponto(chegada, False) == "transparente" == estado_da_parada(chegada, {})
    generica = _parada(3, tipo=None, nome="Almoço")
    assert estado_com_ponto(generica, False) == "sem_estabelecimento" == estado_da_parada(generica, {})


def test_M7_limitar_fala_nunca_corta_a_pergunta_final():
    pergunta = "Quer que eu pesquise outra opção para esse dia?"
    longo = "Contexto longo e detalhado sobre o roteiro. " * 30 + pergunta
    assert limitar_fala(longo).endswith(pergunta) and len(limitar_fala(longo)) <= LIMITE_DE_CARACTERES_DA_FALA
    muitas_linhas = "\n".join(f"Linha {i} do assunto." for i in range(12)) + "\n" + pergunta
    cortada = limitar_fala(muitas_linhas)
    assert cortada.endswith(pergunta) and len(cortada.splitlines()) <= LIMITE_DE_LINHAS_DA_FALA
    assert limitar_fala("Tudo certo. Quer ajuda?") == "Tudo certo. Quer ajuda?"  # já cabe: não mexe


def test_M8_retirada_e_troca_de_dia_nunca_viram_outras_mudancas():
    from app.esquemas.alteracao import OperacaoPlanejada

    def op(tipo, dia, nome, **extra):
        return OperacaoPlanejada(referencia="r", tipo=tipo, entidade="parada", numero_do_dia=dia, nome_da_parada=nome, explicacao="x", valida=True, **extra)

    operacoes = [op("alterar_horarios", d, f"H{d}") for d in range(1, 6)] + [op("remover_atividade", 6, "Sai"), op("transferir_entre_dias", 6, "Vai", numero_do_dia_destino=7)]

    resumo = montar_resumo_estruturado(operacoes)

    assert resumo.mudancas[0].startswith("Uma atividade sai") and "Vai" in resumo.mudancas[1] or "vai do dia 6 para o dia 7" in resumo.mudancas[1]
    assert resumo.mais_mudancas >= 1
    texto = resumo_curto(resumo)
    assert "menores" not in texto and "outra(s) mudança(s)" in texto and "Saem: Sai." in texto


# ---------- D-C2 ----------


def test_DC2_pergunta_legitima_nao_vira_nome_proprio_mas_a_brecha_continua_fechada():
    from app.ia.verificacao import nomes_proprios_nao_verificados

    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    assert nomes_proprios_nao_verificados("Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?", contexto) == []
    # Nome inventado continua barrado, em afirmação e em pergunta.
    assert nomes_proprios_nao_verificados("Skye é a melhor balada.", contexto)
    assert nomes_proprios_nao_verificados("Skye é a melhor balada da cidade?", contexto)
    assert nomes_proprios_nao_verificados("Recomendo: Skye.", contexto)
    assert nomes_proprios_nao_verificados("Skye abre às 22h.", contexto)


# ---------- D12: município vizinho ----------


def _candidato(cidade, lat, lon):
    return Candidato(numero=1, id_google="g1", nome="Praia X", endereco=None, cidade=cidade, pais="Brasil", categoria=None,
                     latitude=Decimal(lat), longitude=Decimal(lon))


def test_D12_candidato_em_municipio_vizinho_e_aceito_com_aviso_e_o_distante_e_recusado():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    item = dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", nome_da_parada="Praia X", hora_de_inicio="15:00", hora_de_fim="16:00")

    perto = _candidato("Lauro de Freitas", "-12.90", "-38.32")  # ~25 km do Mirante (-12.97, -38.5)
    recusa, avisos = checar_viabilidade(contexto, _itens(item), lambda _ref: perto)
    assert recusa is None and len(avisos) == 1
    assert "Lauro de Freitas" in avisos[0] and "km em linha reta" in avisos[0] and "tempo de deslocamento não foi medido" in avisos[0]

    longe = _candidato("Manaus", "-3.10", "-60.0")
    recusa, _avisos = checar_viabilidade(contexto, _itens(item), lambda _ref: longe)
    assert recusa is not None and recusa.plano.codigo == "inviavel_geografico" and "Manaus" in recusa.plano.pergunta

    sem_coordenada = Candidato(numero=1, id_google="g1", nome="Praia X", endereco=None, cidade="Manaus", pais="Brasil", categoria=None, latitude=None, longitude=None)
    recusa, _avisos = checar_viabilidade(contexto, _itens(item), lambda _ref: sem_coordenada)
    assert recusa is not None  # sem coordenada vale a regra de cidade


def test_D12_o_plano_valida_o_vizinho_e_a_execucao_usa_a_mesma_regra():
    from app.ia.validacao import lugar_proximo_da_viagem

    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    perto = _candidato("Lauro de Freitas", "-12.90", "-38.32")

    plano = planejar_operacoes(
        contexto,
        _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00")),
        None,
        lambda _ref: perto,
    ).plano

    assert plano.situacao == "validada" and plano.operacoes[0].cidade == "Lauro de Freitas"
    assert lugar_proximo_da_viagem(contexto, perto.latitude, perto.longitude) is True
    assert lugar_proximo_da_viagem(contexto, Decimal("-3.1"), Decimal("-60.0")) is False
    assert lugar_proximo_da_viagem(contexto, None, None) is False


def test_D12_dia_sem_cidade_conhecida_nao_gera_aviso_de_outro_lugar():
    vazio = _ctx([_p("Chegada", 1, _t("08:00"), _t("09:00"), "chegada")], dias=1)
    cidade = vazio.destinos[0].cidade if vazio.destinos and vazio.destinos[0].cidade else "Salvador"
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Bar X", cidade=cidade, pais="Brasil", hora_de_inicio="20:00", hora_de_fim="21:00"))
    assert checar_viabilidade(vazio, item, lambda _ref: None) == (None, [])


def test_B1_prompt_diz_no_maximo_4_lugares_e_ensina_manter():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "no máximo 4, na ordem" in INSTRUCOES_DO_TURNO and "no máximo 5" not in INSTRUCOES_DO_TURNO


def test_A1_dois_turnos_pelo_executor_pergunta_resposta_e_cartao():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    vazio = {k: None for k in ItemDeOperacao.model_fields}
    corpo = json.dumps({"operacoes": [
        vazio | dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Museu", hora_de_inicio="22:00", hora_de_fim="23:00"),
        vazio | dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00"),
    ]})
    original = "vou chegar às 12h, adapte o primeiro dia"

    turno1 = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=original, recentes=(), pesquisar=None)
    r1 = json.loads(asyncio.run(turno1.executar(NOME_PROPOR, corpo)))
    assert r1["preparada"] is False and r1["codigo"] == "escopo_nao_pedido"

    anteriores = (original, turno1.plano_recusado.resumo)
    turno2 = ExecutorDeFerramentas(
        configuracao=None, contexto=contexto, mensagem="Incluir o dia 2", recentes=(), pesquisar=None, anteriores=anteriores
    )
    r2 = json.loads(asyncio.run(turno2.executar(NOME_PROPOR, corpo)))
    assert r2["preparada"] is True and turno2.plano is not None
    assert {o.numero_do_dia for o in turno2.plano.operacoes} == {1, 2}


# =====================================================================================
# B4 (Revisão 2): R2-A1, R2-A2, R2-A3, R2-M1, R2-M2 (D14), R2-M3
# =====================================================================================


@pytest.mark.parametrize(
    "frase",
    [
        "Fasano com vista para o restaurante?",
        "Aprazível ou outro restaurante?",
        "Skye de noite, que tal essa balada?",
        "Fasano em Ipanema, o restaurante?",
        "Skye é a melhor balada.",
        "Skye abre às 22h.",
    ],
)
def test_R2A1_nome_inventado_de_uma_palavra_em_pergunta_continua_barrado(frase):
    from app.ia.verificacao import nomes_proprios_nao_verificados

    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    assert nomes_proprios_nao_verificados(frase, contexto), frase


@pytest.mark.parametrize(
    "frase",
    [
        "Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?",
        "Diferente em que sentido: restaurantes, museus ou passeios?",
        "Mais tranquilo em quê: os restaurantes ou os passeios?",
    ],
)
def test_R2A1_pergunta_de_esclarecimento_com_abertura_comum_segue_liberada(frase):
    from app.ia.verificacao import nomes_proprios_nao_verificados

    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    assert nomes_proprios_nao_verificados(frase, contexto) == []


def _contexto_com_jantares():
    return _tres_dias(
        [_p("Jantar", 1, _t("19:00"), _t("20:00"), "restaurante")],
        [_p("Jantar", 1, _t("19:30"), _t("20:30"), "restaurante")],
    )


def test_R2A2_nome_generico_repetido_nao_libera_outro_dia():
    contexto = _contexto_com_jantares()
    # o "Jantar" do dia 1 tem horário; o modelo também mexe no Jantar do dia 3 (alterar) ou o retira
    muda_dia3 = _itens(dict(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Jantar", hora_de_inicio="21:00", hora_de_fim="22:00"))
    tira_dia3 = _itens(dict(operacao="remover_atividade", numero_do_dia=3, nome_da_parada="Jantar"))

    assert guarda_de_escopo(contexto, muda_dia3, "muda o jantar do dia 1 para as 21h") is not None
    assert guarda_de_escopo(contexto, tira_dia3, "tira o jantar do dia 1") is not None
    # No dia citado, a mesma operação segue livre.
    muda_dia1 = _itens(dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Jantar", hora_de_inicio="21:00", hora_de_fim="22:00"))
    assert guarda_de_escopo(contexto, muda_dia1, "muda o jantar do dia 1 para as 21h") is None
    # Citando o dia 3 explicitamente, o dia 3 é autorizado.
    assert guarda_de_escopo(contexto, muda_dia3, "muda o jantar do dia 3 para as 21h") is None


def test_R2A2_nome_unico_continua_liberando_a_origem_da_transferencia():
    contexto = _tres_dias([_p("Mirante", 1, _t("09:00"), _t("10:00"))], [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    mover = _itens(dict(operacao="transferir_entre_dias", numero_do_dia=2, nome_da_parada="Castelo", numero_do_dia_destino=1))
    assert guarda_de_escopo(contexto, mover, "passa o Castelo para o dia 1") is None
    # transferência de nome repetido, destino não citado e origem não citada: pergunta
    repetido = _itens(dict(operacao="transferir_entre_dias", numero_do_dia=3, nome_da_parada="Jantar", numero_do_dia_destino=2))
    assert guarda_de_escopo(_contexto_com_jantares(), repetido, "muda o dia 1") is not None


def _anteriores_da_guarda():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(
        dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Museu", hora_de_inicio="22:00", hora_de_fim="23:00"),
        dict(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo", hora_de_inicio="11:00", hora_de_fim="12:00"),
    )
    original = "vou chegar às 12h, adapte o primeiro dia"
    return contexto, itens, (original, _pergunta_da_guarda(contexto, itens, original))


@pytest.mark.parametrize("resposta", ["não", "não quero mexer no dia 2", "nao, deixa o dia 2 como esta", "mantém o dia 2", "hum", "talvez outro dia"])
def test_R2A3_resposta_negativa_ou_neutra_nao_autoriza_o_dia(resposta):
    contexto, itens, anteriores = _anteriores_da_guarda()
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is not None, resposta


@pytest.mark.parametrize("resposta", ["Incluir o dia 2", "sim, pode incluir", "pode", "isso mesmo", "inclui o dia 2 também"])
def test_R2A3_consentimento_afirmativo_ou_opcao_clicada_autoriza(resposta):
    contexto, itens, anteriores = _anteriores_da_guarda()
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is None, resposta


def test_R2M1_resposta_digitada_a_pergunta_de_atividade_nao_repete_a_pergunta():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"))
    original = "vou chegar às 12h"
    pergunta = _pergunta_da_guarda(contexto, itens, original)
    assert "não pediu para retirar Museu" in pergunta
    anteriores = (original, pergunta)

    assert guarda_de_escopo(contexto, itens, "pode", anteriores) is None
    assert guarda_de_escopo(contexto, itens, "isso mesmo", anteriores) is None
    assert guarda_de_escopo(contexto, itens, "Sim, retirar Museu", anteriores) is None
    # negativa ou neutra não autoriza
    assert guarda_de_escopo(contexto, itens, "não", anteriores) is not None
    assert guarda_de_escopo(contexto, itens, "hum", anteriores) is not None
    # a permissão é só da atividade perguntada
    outra = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Parque"))
    assert guarda_de_escopo(contexto, outra, "pode", anteriores) is not None


# ---------- D14 (R2-M2) e R2-M3 ----------


def _candidato_sem_cidade(lat, lon):
    return Candidato(numero=1, id_google="g1", nome="Coliseu", endereco=None, cidade=None, pais=None, categoria=None,
                     latitude=Decimal(lat), longitude=Decimal(lon))


def test_D14_cidade_declarada_pelo_modelo_nao_completa_a_do_candidato():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    coliseu = _candidato_sem_cidade("41.89", "12.49")  # Roma; o modelo declara "Salvador"
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", cidade="Salvador", pais="Brasil", hora_de_inicio="15:00", hora_de_fim="16:00"))

    recusa, _avisos = checar_viabilidade(contexto, item, lambda _ref: coliseu)

    assert recusa is not None and recusa.plano.codigo == "inviavel_geografico"
    assert "km em linha reta" in recusa.plano.pergunta
    # o planejador também não aceita (plano e execução usam a mesma regra)
    plano = planejar_operacoes(contexto, item, None, lambda _ref: coliseu).plano
    assert plano.situacao != "validada" and plano.codigo == "destino_extra"


def test_D14_candidato_sem_cidade_e_sem_ponto_de_referencia_vira_pergunta():
    sem_pontos = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"))], dias=1)  # nenhuma parada localizada
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", cidade="Salvador", hora_de_inicio="15:00", hora_de_fim="16:00"))

    recusa, _avisos = checar_viabilidade(sem_pontos, item, lambda _ref: _candidato_sem_cidade("41.89", "12.49"))

    # R3-M3: recusa curta COM saída (não pede cidade que não poderia ser gravada como verificada)
    assert recusa is not None and recusa.plano.codigo == "cidade_nao_confirmada"
    assert recusa.plano.opcoes == ["Procurar outro lugar", "Cancelar"] and "não posso incluí-lo" in recusa.plano.pergunta


def test_D14_candidato_sem_cidade_mas_perto_e_aceito_com_aviso():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))

    recusa, avisos = checar_viabilidade(contexto, item, lambda _ref: _candidato_sem_cidade("-12.90", "-38.32"))

    assert recusa is None and len(avisos) == 1 and "km em linha reta" in avisos[0]


def test_D14_homonimo_com_nome_compativel_e_pais_diferente_e_recusado_R3M2():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    homonimo = Candidato(numero=1, id_google="g1", nome="Praça", endereco=None, cidade="Salvador", pais="El Salvador", categoria=None,
                         latitude=Decimal("13.69"), longitude=Decimal("-89.19"))  # ~6300 km do Brasil
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))

    recusa, _avisos = checar_viabilidade(contexto, item, lambda _ref: homonimo)

    assert recusa is not None and recusa.plano.codigo == "inviavel_geografico" and "km em linha reta" in recusa.plano.pergunta
    # planejador e execução usam a mesma regra
    from app.ia.validacao import lugar_homonimo_distante, lugar_verificado_aceito

    assert lugar_homonimo_distante(contexto, "El Salvador", Decimal("13.69"), Decimal("-89.19")) is True
    assert lugar_verificado_aceito(contexto, "Salvador", "El Salvador", Decimal("13.69"), Decimal("-89.19")) is False
    assert planejar_operacoes(contexto, item, None, lambda _ref: homonimo).plano.situacao != "validada"


def test_D14_mesmo_pais_e_longe_continua_so_aviso_e_pais_desconhecido_nao_recusa():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))
    mesmo_pais = Candidato(numero=1, id_google="g1", nome="Praça", endereco=None, cidade="Salvador", pais="Brasil", categoria=None,
                           latitude=Decimal("-3.1"), longitude=Decimal("-60.0"))  # Manaus: longe, mas Brasil
    recusa, avisos = checar_viabilidade(contexto, item, lambda _ref: mesmo_pais)
    assert recusa is None and len(avisos) == 1 and "confira se é o lugar certo" in avisos[0]
    sem_pais = Candidato(numero=1, id_google="g1", nome="Praça", endereco=None, cidade="Salvador", pais=None, categoria=None,
                         latitude=Decimal("13.69"), longitude=Decimal("-89.19"))
    recusa, avisos = checar_viabilidade(contexto, item, lambda _ref: sem_pais)
    assert recusa is None and len(avisos) == 1


def test_R3M3_cidade_nao_confirmada_tem_saida_e_a_dica_manda_nao_repetir_o_lugar():
    sem_pontos = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"))], dias=1)
    executor = ExecutorDeFerramentas(configuracao=None, contexto=sem_pontos, mensagem="inclui o Coliseu no dia 1 às 15h", recentes=(), pesquisar=None)
    executor.lugares_do_turno["b1"] = _candidato_sem_cidade("41.89", "12.49")
    item = {k: None for k in ItemDeOperacao.model_fields} | dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00")

    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps({"operacoes": [item]}))))

    assert resposta["codigo"] == "cidade_nao_confirmada" and resposta["opcoes"] == ["Procurar outro lugar", "Cancelar"]
    assert "Não chame propor_alteracao de novo para esse pedido" in resposta["instrucao"]
    # Mesmo que o modelo repita o lugar com a cidade "que a pessoa disse", a cidade declarada não completa a verificada
    item_repetido = item | dict(cidade="Salvador", pais="Brasil")
    again = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps({"operacoes": [item_repetido]}))))
    assert again["preparada"] is False


@pytest.mark.parametrize(
    "resposta",
    ["sim, sem problema", "pode incluir, não tem problema", "sim, pode sem medo", "claro, sem problemas", "pode ser, sem stress", "ok, sem problema nenhum"],
)
def test_R3B1_afirmativa_com_complemento_nao_repete_a_pergunta(resposta):
    contexto, itens, anteriores = _anteriores_da_guarda()
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is None, resposta


@pytest.mark.parametrize("resposta", ["sim, não", "sim, mas não no dia 2", "pode, mas não mexe no dia 2", "não, sem problema deixar", "sem problema, mas o dia 2 não"])
def test_R3B1_negacao_real_continua_negando(resposta):
    contexto, itens, anteriores = _anteriores_da_guarda()
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is not None, resposta


def test_R3B1_afirmativa_com_complemento_tambem_consente_a_atividade_perguntada():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"))
    original = "vou chegar às 12h"
    anteriores = (original, _pergunta_da_guarda(contexto, itens, original))
    assert guarda_de_escopo(contexto, itens, "sim, sem problema", anteriores) is None
    assert guarda_de_escopo(contexto, itens, "sim, não", anteriores) is not None


def test_R3M1_nome_unico_com_palavra_generica_nao_libera_outro_dia():
    contexto = _tres_dias(
        [_p("Jantar", 1, _t("19:00"), _t("20:00"), "restaurante")],
        [_p("Jantar na Lapa", 1, _t("19:30"), _t("20:30"), "restaurante")],
    )
    muda_dia3 = _itens(dict(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Jantar na Lapa", hora_de_inicio="21:00", hora_de_fim="22:00"))
    tira_dia3 = _itens(dict(operacao="remover_atividade", numero_do_dia=3, nome_da_parada="Jantar na Lapa"))

    assert guarda_de_escopo(contexto, muda_dia3, "muda o jantar do dia 1 para as 21h") is not None
    assert guarda_de_escopo(contexto, tira_dia3, "tira o jantar do dia 1") is not None
    # Sem dia citado a guarda de dia não restringe; citando o dia 3, ele é autorizado.
    assert guarda_de_escopo(contexto, muda_dia3, "muda o jantar na Lapa para as 21h") is None
    assert guarda_de_escopo(contexto, muda_dia3, "muda o jantar do dia 3 para as 21h") is None


def test_R2M3_o_aviso_diz_se_mediu_o_dia_ou_a_viagem():
    # dia 2 sem paradas localizadas; o dia 1 tem uma: a distância é medida até a viagem e o aviso diz "da viagem"
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], [_p("Sem lugar", 1, _t("09:00"), _t("10:00"))], dias=2)
    perto = _candidato("Lauro de Freitas", "-12.90", "-38.32")
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))

    _recusa, avisos = checar_viabilidade(contexto, item, lambda _ref: perto)
    assert len(avisos) == 1 and "paradas da viagem" in avisos[0] and "paradas do dia" not in avisos[0]

    com_dia = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    item_dia = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))
    _recusa, avisos = checar_viabilidade(com_dia, item_dia, lambda _ref: perto)
    assert len(avisos) == 1 and "paradas do dia" in avisos[0]


# =====================================================================================
# B6: F-1, D-F1, D-F2 e grafia de país
# =====================================================================================


@pytest.mark.parametrize(
    "resposta",
    ["pode deixar", "pode deixar o dia 2 como está", "ok, deixa o dia 2 como está", "pode manter o dia 2", "ok, mantém o Castelo", "deixa quieto", "o dia 2 fica como está", "cancela"],
)
def test_F1_pode_deixar_e_variacoes_negam_a_pergunta_de_dia(resposta):
    contexto, itens, anteriores = _anteriores_da_guarda()
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is not None, resposta


@pytest.mark.parametrize("resposta", ["pode deixar", "ok, mantém o Museu", "deixa pra lá", "o Museu fica", "pode manter"])
def test_F1_pode_deixar_e_variacoes_negam_a_pergunta_de_atividade(resposta):
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    itens = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"))
    original = "vou chegar às 12h"
    anteriores = (original, _pergunta_da_guarda(contexto, itens, original))
    assert guarda_de_escopo(contexto, itens, resposta, anteriores) is not None, resposta


def test_F1_as_afirmativas_com_complemento_continuam_consentindo():
    contexto, itens, anteriores = _anteriores_da_guarda()
    for resposta in ("sim, sem problema", "pode incluir, não tem problema", "Incluir o dia 2", "pode", "isso mesmo"):
        assert guarda_de_escopo(contexto, itens, resposta, anteriores) is None, resposta


def test_DF2_citar_a_atividade_para_dizer_que_ela_fica_nao_licencia_retirar():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    tira_museu = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu"))
    for fala in ("Nem pensar, o museu fica", "o museu fica no roteiro", "deixa o museu como está", "mantém o museu"):
        assert guarda_de_escopo(contexto, tira_museu, fala) is not None, fala
    # com verbo de retirar a citação continua licenciando
    for fala in ("tira o museu", "o museu pode sair", "remove o museu e deixa o resto", "tira o museu, o resto fica"):
        assert guarda_de_escopo(contexto, tira_museu, fala) is None, fala


def test_pais_canonico_ignora_grafia_idioma_maiuscula_e_acento():
    from app.ia.validacao import pais_canonico

    assert {pais_canonico(x) for x in ("Brasil", "Brazil", "BRASIL", "brasil", "  Brasil ")} == {"BR"}
    assert pais_canonico("México") == pais_canonico("Mexico") == "MX"
    assert pais_canonico("United States") == pais_canonico("Estados Unidos") == pais_canonico("EUA") == "US"
    assert pais_canonico("qualquer", "br") == "BR"  # a sigla, quando há, manda
    assert pais_canonico("Brasil") != pais_canonico("El Salvador")
    assert pais_canonico(None) == pais_canonico("") == ""


def test_lugar_do_mesmo_pais_com_outra_grafia_nao_e_recusado_e_o_homonimo_continua_sendo():
    contexto = _ctx([_p("Mirante", 1, _t("09:00"), _t("10:00"), confirmado=True)], dias=1)
    item = _itens(dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="15:00", hora_de_fim="16:00"))
    manaus = lambda pais, sigla=None: Candidato(  # noqa: E731
        numero=1, id_google="g1", nome="Praça", endereco=None, cidade="Salvador", pais=pais, categoria=None,
        latitude=Decimal("-3.1"), longitude=Decimal("-60.0"), sigla_do_pais=sigla,
    )
    for grafia, sigla in (("Brazil", None), ("BRASIL", None), ("brasil", None), ("Qualquer", "BR")):
        recusa, avisos = checar_viabilidade(contexto, item, lambda _ref, g=grafia, s=sigla: manaus(g, s))
        assert recusa is None, grafia  # mesmo país (>100 km): só aviso
        assert len(avisos) == 1
        assert planejar_operacoes(contexto, item, None, lambda _ref, g=grafia, s=sigla: manaus(g, s)).plano.situacao == "validada"
    recusa, _a = checar_viabilidade(contexto, item, lambda _ref: manaus("El Salvador"))
    assert recusa is not None and recusa.plano.codigo == "inviavel_geografico"


def test_DF1_sim_digitado_com_pergunta_pendente_vai_a_pergunta_e_sem_pergunta_continua_solta(monkeypatch):
    from app.servicos import recomendacoes
    from tests.test_assistente_b2 import _cenario, _item as _item_b2, _Modelo, _plano_de as _plano_b2, _saida
    from tests.test_assistente_b3 import _linha_capturada
    from tests.test_ia_assistente import _falar

    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    for resposta in ("Sim", "Pode", "Isso mesmo", "Sim, pode"):
        recomendacoes.esquecer_todos()
        memoria = _cenario(monkeypatch, contexto)
        _linha_capturada(monkeypatch)

        async def roteiro(executar):
            await executar(NOME_PROPOR, _plano_b2(_item_b2(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu")))
            return _saida("ok", "alteracao")

        modelo = _Modelo(roteiro)
        from tests.test_assistente_b2 import _servico as _servico_b2

        servico = _servico_b2(memoria, modelo)
        primeiro = _falar(servico, "vou chegar às 12h")
        assert primeiro.plano.codigo == "escopo_nao_pedido" and "não pediu para retirar Museu" in primeiro.mensagem_do_assistente.texto_da_mensagem
        chamadas_antes = len(modelo.chamadas)

        segundo = _falar(servico, resposta)

        assert len(modelo.chamadas) == chamadas_antes + 1, resposta  # a resposta foi ao modelo, não à confirmação solta
        assert "Não há nenhuma alteração aguardando" not in segundo.mensagem_do_assistente.texto_da_mensagem, resposta
        assert segundo.plano.pode_executar is True and segundo.plano.operacoes[0].tipo == "remover_atividade", resposta

    # Tarefa 16 (C2): sem pergunta pendente nem cartão, "sim" é conversa: vai ao modelo e não executa nada.
    recomendacoes.esquecer_todos()
    memoria = _cenario(monkeypatch, contexto)

    async def neutro(_executar):
        return _saida("Certo.", "pergunta")

    modelo = _Modelo(neutro)
    from tests.test_assistente_b2 import _servico as _servico_b2

    solta = _falar(_servico_b2(memoria, modelo), "Sim")
    assert len(modelo.chamadas) == 1 and solta.plano.pode_executar is False


def test_DF1_negativa_digitada_a_pergunta_pendente_nao_prepara_cartao(monkeypatch):
    from app.servicos import recomendacoes
    from tests.test_assistente_b2 import _cenario, _item as _item_b2, _Modelo, _plano_de as _plano_b2, _saida, _servico as _servico_b2
    from tests.test_ia_assistente import _falar

    recomendacoes.esquecer_todos()
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    memoria = _cenario(monkeypatch, contexto)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_b2(_item_b2(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu")))
        return _saida("ok", "alteracao")

    servico = _servico_b2(memoria, _Modelo(roteiro))
    _falar(servico, "vou chegar às 12h")
    segundo = _falar(servico, "pode deixar")
    assert segundo.plano.pode_executar is False and segundo.plano.codigo == "escopo_nao_pedido"


# =====================================================================================
# B7: F-B6 (cartão pendente prevalece sobre pergunta antiga) e D-F2 por atividade
# =====================================================================================


def test_FB6_executor_limpa_a_pergunta_quando_uma_chamada_posterior_do_turno_prepara_o_cartao():
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="tira o museu", recentes=(), pesquisar=None)
    vazio = {k: None for k in ItemDeOperacao.model_fields}
    errada = {"operacoes": [vazio | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Inexistente")]}
    certa = {"operacoes": [vazio | dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu")]}

    primeira = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps(errada))))
    assert primeira["preparada"] is False and executor.pedido_recusado is not None

    segunda = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps(certa))))

    assert segunda["preparada"] is True and executor.plano is not None
    assert executor.pedido_recusado is None and executor.plano_recusado is None


def test_FB6_dois_turnos_pergunta_e_cartao_no_mesmo_turno_depois_sim_confirma_o_cartao(monkeypatch):
    from app.servicos import recomendacoes
    from app.esquemas.alteracao import PlanoDeAlteracao
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao
    from tests.test_assistente_b2 import _cenario, _item as _item_b2, _Modelo, _plano_de as _plano_b2, _saida, _servico as _servico_b2
    from tests.test_assistente_b3 import _linha_capturada
    from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar

    recomendacoes.esquecer_todos()
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    memoria = _cenario(monkeypatch, contexto)
    _linha_capturada(monkeypatch)

    async def erra_e_corrige(executar):
        await executar(NOME_PROPOR, _plano_b2(_item_b2(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Inexistente")))
        await executar(NOME_PROPOR, _plano_b2(_item_b2(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Museu")))
        return _saida("ok", "alteracao")

    servico = _servico_b2(memoria, _Modelo(erra_e_corrige))
    primeiro = _falar(servico, "tira o museu")

    assert primeiro.plano.pode_executar is True and primeiro.plano.operacoes[0].nome_da_parada == "Museu"
    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None  # a pergunta velha NÃO ficou guardada

    cartao = PlanoDeAlteracao(
        classificacao="alteracao", situacao="validada", exige_confirmacao=True, pode_executar=True,
        id_da_confirmacao=uuid.uuid4(), resumo="Retirar Museu do dia 1.",
    )

    async def listar(_self, _usuario, _viagem):
        return [cartao]

    monkeypatch.setattr(ExecucaoDeAlteracao, "listar_pendentes", listar)

    async def nao_deveria_chamar(executar):
        raise AssertionError("o 'sim' que confirma o cartão não pode ir ao modelo")

    modelo = _Modelo(nao_deveria_chamar)
    segundo = _falar(_servico_b2(memoria, modelo), "sim")

    assert modelo.chamadas == []
    assert "botão" in segundo.mensagem_do_assistente.texto_da_mensagem  # "use o botão Confirmar…": cartão intacto
    assert segundo.plano.pode_executar is False


def test_B12_pergunta_mais_recente_que_o_cartao_recebe_o_sim_e_nao_o_use_o_botao(monkeypatch):
    """B12: a pergunta pendente é sempre mais recente que qualquer cartão (preparar cartão a apaga). Mesmo que um cartão
    anterior ainda exista no banco (rodada forçada recusada não o cancela), "sim" responde à PERGUNTA."""

    from app.servicos import recomendacoes
    from app.esquemas.alteracao import PlanoDeAlteracao
    from app.servicos.recomendacoes import PedidoPendente
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao
    from tests.test_assistente_b2 import _cenario, _item as _item_b2, _Modelo, _plano_de as _plano_b2, _saida, _servico as _servico_b2
    from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar

    recomendacoes.esquecer_todos()
    contexto = _ctx(_dia1_de_voo(), [_p("Castelo", 1, _t("10:00"), _t("12:00"))])
    memoria = _cenario(monkeypatch, contexto)
    cartao_anterior = PlanoDeAlteracao(
        classificacao="alteracao", situacao="validada", exige_confirmacao=True, pode_executar=True,
        id_da_confirmacao=uuid.uuid4(), resumo="Retirar Museu do dia 1.",
    )

    async def listar(_self, _usuario, _viagem):
        return [cartao_anterior]

    monkeypatch.setattr(ExecucaoDeAlteracao, "listar_pendentes", listar)
    recomendacoes.guardar_pedido(_VIAGEM, _CONTA, PedidoPendente(pergunta="Qual dos dois?", itens=(), posicao=1, total=1))

    async def responde(executar):
        return _saida("Entendi. Qual dos dois almoços?", "esclarecimento")

    modelo = _Modelo(responde)
    resposta = _falar(_servico_b2(memoria, modelo), "Pode")

    assert len(modelo.chamadas) == 1  # foi à pergunta pendente
    assert "botão" not in resposta.mensagem_do_assistente.texto_da_mensagem


def test_DF2_por_atividade_tira_a_torre_e_deixa_o_mosteiro_so_autoriza_a_torre():
    contexto = _tres_dias([_p("Teste", 1, _t("09:00"), _t("10:00"))], [_p("Teste 2", 1, _t("09:00"), _t("10:00"))])
    # fixture do b33: dia 1 = Chegada, Mosteiro, Torre, Jantar
    tira_torre = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre"))
    tira_mosteiro = _itens(dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mosteiro"))
    ambos = tira_torre + tira_mosteiro
    frase = "tira a torre e deixa o mosteiro"

    assert guarda_de_escopo(contexto, tira_torre, frase) is None
    assert guarda_de_escopo(contexto, tira_mosteiro, frase) is not None
    assert guarda_de_escopo(contexto, ambos, frase) is not None  # o Mosteiro não está licenciado
    # variações
    assert guarda_de_escopo(contexto, tira_mosteiro, "tira a torre, mantém o mosteiro") is not None
    assert guarda_de_escopo(contexto, tira_torre, "tira a torre, mantém o mosteiro") is None
    assert guarda_de_escopo(contexto, tira_mosteiro, "tira o mosteiro e a torre") is None
    assert guarda_de_escopo(contexto, ambos, "tira a torre e o mosteiro, o resto fica") is None
    assert guarda_de_escopo(contexto, tira_mosteiro, "o mosteiro fica, tira a torre") is not None
