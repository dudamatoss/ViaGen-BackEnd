"""B3.3: menos falsos positivos na checagem de nomes, confirmação solta ampliada, chegada tardia em vários dias."""

import json

import pytest

from app.servicos import recomendacoes
from app.ia.alteracao import confirmacao_solta
from app.ia.verificacao import nomes_proprios_nao_verificados
from tests.test_assistente_b2 import _cenario, _Modelo, _saida, _servico
from tests.test_assistente_b3 import _ctx, _p, _plano, _t
from tests.test_ia_alteracao import _contexto as contexto_de_alteracao
from tests.test_ia_assistente import _falar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


# ---------- D-1 ----------


@pytest.mark.parametrize(
    "frase",
    [
        "Diferente como: mais tranquilo, mais movimentado ou outro tipo de passeio?",
        "Ótimo! Me diga o horário de chegada para eu preparar a alteração.",
        "Ah, entendi. Você prefere manhã ou tarde?",
        "Nesse caso, posso mover as atividades da manhã para o dia 2. Confirma o horário?",
        "Hmm, tem dois almoços no Mercado. Qual deles?",
        "Tudo bem! Estou aqui para ajudar com o seu planejamento.",
        "Voos que chegam à noite costumam exigir um dia 1 mais leve.",
        "Perfeito. Então vamos deixar o dia 1 mais leve?",
        "Entendi, você chega às 18h. Quer que eu tire a manhã?",
        "Hum, não achei esse horário. Pode repetir?",
    ],
)
def test_interjeicoes_e_inicios_de_frase_sem_sinal_de_estabelecimento_passam(frase):
    assert nomes_proprios_nao_verificados(frase, contexto_de_alteracao()) == []


@pytest.mark.parametrize(
    "frase,esperado",
    [
        ("Recomendo o Bar Salvador Noite.", ["Bar Salvador Noite"]),
        ("Recomendo: Skye.", ["Skye"]),
        ("Fulano é a melhor balada.", ["Fulano"]),
        ("Pesquisei os melhores. Skye é ótimo.", ["Skye"]),
        ("Skye abre às 22h e fica no centro.", ["Skye"]),
        ("Fasano serve jantar até tarde.", ["Fasano"]),
        ("Que tal o Fasano?", ["Fasano"]),
        ("Sugestões: Fasano, Figueira e Skye.", ["Fasano", "Figueira e Skye"]),
        ("Vá ao Clube Zé hoje.", ["Clube Zé"]),
        ("Ah, entendi. Recomendo o Skye.", ["Skye"]),  # a interjeição não esconde o nome
        ("Ótimo! Skye é a melhor casa noturna.", ["Skye"]),  # nem um elogio antes
        ("Claro. Skye tem a melhor balada da cidade.", ["Skye"]),
    ],
)
def test_nomes_inventados_continuam_barrados(frase, esperado):
    assert nomes_proprios_nao_verificados(frase, contexto_de_alteracao()) == esperado


def test_fala_inofensiva_chega_inteira_e_a_inventada_e_trocada_no_turno(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def inofensiva(_e):
        return _saida("Ah, entendi. Você prefere manhã ou tarde?", "esclarecimento")

    async def inventada(_e):
        return _saida("Ótimo! Skye é a melhor balada.", "recomendacao")

    ok = _falar(_servico(memoria, _Modelo(inofensiva)), "Quero algo diferente.")
    assert ok.mensagem_do_assistente.texto_da_mensagem == "Ah, entendi. Você prefere manhã ou tarde?"
    barrada = _falar(_servico(memoria, _Modelo(inventada)), "Onde dançar?")
    assert "Skye" not in barrada.mensagem_do_assistente.texto_da_mensagem
    assert barrada.mensagem_do_assistente.texto_da_mensagem.startswith("Não posso citar estabelecimentos")


# ---------- O-1 ----------


@pytest.mark.parametrize(
    "texto",
    ["ok, pode aplicar", "sim, pode fazer", "pode sim", "sim por favor", "pode confirmar", "claro", "beleza",
     "isso mesmo", "aplica aí", "yes", "Sim!", "Ok.", "pode", "tá bom, pode confirmar", "com certeza, confirmo"],
)
def test_confirmacoes_naturais_sao_reconhecidas_sem_o_modelo(texto):
    assert confirmacao_solta(texto) is True


@pytest.mark.parametrize(
    "texto",
    ["não", "não, pode aplicar", "ok mas muda o horário", "claro que não", "sim, mas às 15h", "tudo bem",
     "pode me dizer o horário", "sim, e inclui o museu", "confirma o museu no dia 2", "ok pode aplicar tudo isso e mais uma coisa agora"],
)
def test_pedido_com_conteudo_ou_negacao_nao_e_confirmacao_solta(texto):
    assert confirmacao_solta(texto) is False


def test_confirmacao_natural_sem_cartao_e_conversa_e_nunca_executa(monkeypatch):
    """Tarefa 16 (C2): sem cartão aguardando a frase vai ao modelo como conversa; nunca executa nem cria cartão."""

    from tests.test_assistente_b2 import _saida

    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida("Certo.", "pergunta")

    modelo = _Modelo(roteiro)
    textos = ("ok, pode aplicar", "sim por favor", "claro", "pode confirmar")
    for texto in textos:
        r = _falar(_servico(memoria, modelo), texto)
        assert r.plano.pode_executar is False and r.plano.executada is False
    assert len(modelo.chamadas) == len(textos)


# ---------- O-2 ----------


def _dia1_de_voo():
    return [
        _p("Chegada", 1, _t("08:00"), _t("09:00"), "chegada"),
        _p("Mosteiro", 2, _t("10:00"), _t("12:00")),
        _p("Torre", 3, _t("14:00"), _t("16:00")),
        _p("Jantar", 4, _t("20:00"), _t("21:00"), "restaurante"),
    ]


def _tres_dias(dia2, dia3):
    from datetime import date

    from app.servicos.contexto_da_viagem import DiaDoContexto
    import uuid

    base = _ctx(_dia1_de_voo(), dia2, dias=3)
    dias = [
        *base.proposta.dias,
        DiaDoContexto(id=uuid.uuid4(), numero_do_dia=3, data_dia=date(2026, 12, 3), titulo_do_dia=None, paradas=dia3),
    ]
    viagem = base.viagem.model_copy(update={"data_de_termino": date(2026, 12, 3)})
    return base.model_copy(update={"viagem": viagem, "proposta": base.proposta.model_copy(update={"dias": dias})})


def test_chegada_tardia_passa_para_o_dia_escolhido_e_nunca_tenta_outros_dias_sozinha():
    # Tarefa 11 / D1: antes o servidor tentava o dia 2, depois o 3, depois retirava. Agora só o dia que a pessoa
    # escolheu; se não couber lá, pergunta (não cai para outro dia nem retira por conta própria).
    contexto = _tres_dias(
        [_p("Castelo", 1, _t("09:30"), _t("12:30")), _p("Bairro", 2, _t("13:30"), _t("16:30"))],
        [_p("Praia", 1, _t("07:00"), _t("08:00"))],
    )
    chegada = dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00")

    pergunta = _plano(contexto, chegada).plano
    assert pergunta.codigo == "chegada_atividade_nao_cabe" and "Passar para o dia 2" in pergunta.opcoes

    escolhido_3 = _plano(contexto, {**chegada, "se_nao_couber": "passar_para_dia", "numero_do_dia_destino": 3}).plano
    movimentos = {o.nome_da_parada: o.numero_do_dia_destino for o in escolhido_3.operacoes if o.tipo == "transferir_entre_dias"}
    assert movimentos == {"Mosteiro": 3, "Torre": 3}  # o dia 3 estava livre; foram no mesmo horário
    assert not [o for o in escolhido_3.operacoes if o.tipo == "remover_atividade"]
    assert all("passa para o dia 3 no mesmo horário" in o.explicacao for o in escolhido_3.operacoes if o.tipo == "transferir_entre_dias")

    escolhido_2 = _plano(contexto, {**chegada, "se_nao_couber": "passar_para_dia", "numero_do_dia_destino": 2})
    assert escolhido_2.plano.situacao != "validada" and escolhido_2.plano.pode_executar is False  # o dia 2 está ocupado
    assert escolhido_2.plano.codigo == "chegada_destino_ocupado" and "Retirar do roteiro" in escolhido_2.plano.opcoes


def test_chegada_tardia_retira_so_quando_a_pessoa_escolhe_retirar():
    contexto = _tres_dias(
        [_p("Castelo", 1, _t("09:30"), _t("12:30")), _p("Bairro", 2, _t("13:30"), _t("16:30"))],
        [_p("Praia", 1, _t("09:00"), _t("12:00")), _p("Parque", 2, _t("13:00"), _t("17:00"))],
    )

    plano = _plano(contexto, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="retirar")).plano

    retiradas = [o for o in plano.operacoes if o.tipo == "remover_atividade"]
    assert sorted(o.nome_da_parada for o in retiradas) == ["Mosteiro", "Torre"]
    assert all("você escolheu retirar; será RETIRADA do roteiro" in o.explicacao for o in retiradas)
    assert not [o for o in plano.operacoes if o.tipo == "transferir_entre_dias"]
