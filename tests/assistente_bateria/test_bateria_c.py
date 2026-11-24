"""BATERIA C (Tarefa 11, offline): 33 cenários de conversação com o servidor REAL e OpenAI/Google SIMULADOS.

Banco isolado `viagen_auditoria`, prefixo `t11-`, limpeza só do que criou. Nada sai da máquina.
Cada cenário confere: nada gravado antes do botão (V1), o escopo (só o autorizado muda, E1–E8), a persistência no banco
depois de confirmar (V2), e o texto publicado (≤600 caracteres, ≤6 linhas, ≤4 itens, sem repetição/linguagem técnica).
LIMITAÇÃO HONESTA: o modelo é simulado — a bateria prova o CONTRATO DO SERVIDOR (execução, escopo, guardas, persistência,
recusas), não a compreensão nem a redação do modelo real (isso é a rodada real opt-in, com autorização e custo).

Cenários que dependem do comportamento novo (D1–D4) ficam esperados-a-falhar até VIAGEN_T11_NOVO=sim.
"""

from __future__ import annotations

import re

import pytest

from app.erros import ExecucaoRecusada

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria.apoio import final, item, pesquisar, propor
from tests.assistente_bateria.apoio_c import LISBOA, RIO, cena_c, escopo
from tests.assistente_bateria.cenarios_c import CATALOGO

NOVO = pytest.mark.xfail(not ac.NOVO_ATIVO, reason="depende de D1–D4 (Backend ainda não entregou); libera com VIAGEN_T11_NOVO=sim", strict=False)

_OUTRO_MEIO = re.compile(r"(?i)\b(metr[oô]|[oô]nibus|transporte p[úu]blico|a p[ée]|bicicleta|t[áa]xi|uber)\b")

DIA2_E_3 = ("Castelo de São Jorge", "Passeio de bairro", "Jantar em Alfama", "Museu Nacional do Azulejo")


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert a.BANCO == "viagen_auditoria" and a.BANCO != "viagen"
    ac.limpar()
    yield
    ac.limpar()
    assert ac.residuo() == {}, "a bateria C deixou resíduo no banco"


@pytest.fixture(autouse=True)
def _sem_google_real(monkeypatch):
    def proibido(*_a, **_k):
        raise AssertionError("a bateria C não pode chamar o Google")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)
    monkeypatch.setattr("app.mapas.pesquisa.pesquisar_no_google", proibido, raising=False)


# ----------------------------------------------------------------------------------------------------------------
# Auxiliares
# ----------------------------------------------------------------------------------------------------------------
REGISTRO: dict = {}


def cenario(id_):
    def deco(fn):
        REGISTRO[id_] = fn
        return fn
    return deco


def nomes(s, dia):
    return [p[2] for p in s["paradas"] if p[0] == dia]


def horarios(s, dia):
    return {p[2]: (p[3][:5], p[4][:5]) for p in s["paradas"] if p[0] == dia}


def cartao(saida):
    p = saida.plano
    assert p is not None and p.pode_executar is True and p.id_da_confirmacao is not None, f"sem cartão: {p}"
    assert p.executada is False
    return p


def sem_cartao(saida, c, antes):
    p = saida.plano
    assert p is None or (p.pode_executar is False and not p.id_da_confirmacao), f"não podia haver cartão: {p}"
    assert c.pendentes() == [], "nenhuma confirmação pode existir"
    assert c.snap() == antes, "V0 violada: o roteiro/confirmações mudaram"


def ops_do_cartao(plano, esc: ac.Escopo, proibidos=("transferir_entre_dias",)) -> list[str]:
    v = []
    for o in plano.operacoes:
        for dia in (o.numero_do_dia, o.numero_do_dia_destino):
            if dia is not None and dia not in esc.dias:
                v.append(f"C1 operação {o.tipo} toca o dia {dia}, fora do escopo")
        if o.tipo in proibidos:
            v.append(f"C2 operação proibida neste pedido: {o.tipo}")
        if not (o.explicacao or "").strip():
            v.append(f"C3 operação {o.tipo} sem explicação")
    return v


async def preparar(c, texto, *rodadas, esc, nao_citar=(), permite_sugestao=False, proibidos=("transferir_entre_dias",)):
    antes = c.snap()
    lugares0 = ac.lugares_t11()
    s = await c.falar(texto, *rodadas, conferir=False)
    ruins = ac.avaliar_saida(s, nao_citar=nao_citar, permite_sugestao=permite_sugestao, google=c.google)
    assert not ruins, "texto/invariantes: " + " | ".join(ruins)
    p = cartao(s)
    ruins = ops_do_cartao(p, esc, proibidos)
    assert not ruins, "cartão fora do escopo: " + " | ".join(ruins)
    assert c.snap()["paradas"] == antes["paradas"] and ac.lugares_t11() == lugares0, "V1 violada: o cartão mexeu no roteiro/catálogo"
    assert len(c.pendentes()) == 1
    return antes, s, p


async def confirmar(c, p, antes, esc):
    r = await c.confirmar(p.id_da_confirmacao)
    assert r.plano.executada is True
    depois = c.snap()
    ruins = ac.violacoes_de_escopo(antes, depois, esc)
    assert not ruins, "escopo violado após confirmar: " + " | ".join(ruins)
    assert a.situacao_da_confirmacao(p.id_da_confirmacao) == "executada"
    assert c.snap() == depois, "o estado mudou numa segunda leitura do banco (persistência instável)"
    with pytest.raises(ExecucaoRecusada) as ja:                 # idempotência
        await c.confirmar(p.id_da_confirmacao)
    assert ja.value.motivo == "ja_executada"
    assert c.snap() == depois
    return depois


async def recusado(c, texto, *rodadas, nao_citar=(), codigo=None):
    antes = c.snap()
    s = await c.falar(texto, *rodadas, conferir=False)
    ruins = ac.avaliar_saida(s, nao_citar=nao_citar, google=c.google)
    assert not ruins, "texto/invariantes: " + " | ".join(ruins)
    sem_cartao(s, c, antes)
    if codigo:
        assert ac.codigo_da_recusa(s) == codigo, f"código da recusa: {ac.codigo_da_recusa(s)!r}"
    return s


def lugares_pelos_refs(n):
    return lambda obs: [{"ref": r} for r in a.refs_da_ultima_pesquisa(obs)[:n]]


def com_lugares(n=3, texto="Separei algumas opções para você."):
    return a.Rodada(final=lambda obs: {"intencao": "recomendacao", "texto": texto, "lugares": lugares_pelos_refs(n)(obs)})


def ref(i):
    return lambda obs: a.refs_da_ultima_pesquisa(obs)[i]


def catalogo_noite():
    azul = ac.candidato("Casa Azul", "azul", avaliacao=4.6, quantidade_de_avaliacoes=1234, faixa_de_preco="PRICE_LEVEL_MODERATE")
    verde = ac.candidato("Clube Verde", "verde")
    largo = ac.candidato("Bar do Largo", "largo", categoria="Bar", avaliacao=4.2)
    praca = ac.candidato("Bar da Praça", "praca", categoria="Bar", avaliacao=4.4)
    return {"balada": [azul, verde], "bar": [largo, praca], None: [azul, verde, largo, praca]}


def catalogo_jantar():
    nomes_ = [("Sushi do Cais", "Restaurante japonês"), ("Tasca do Beco", "Restaurante"), ("Cantinho Lusitano", "Restaurante"),
              ("Casa do Bacalhau", "Restaurante"), ("Horta Viva", "Restaurante")]
    lista = [ac.candidato(n, f"jan{i}", categoria=cat, avaliacao=4.0 + i / 10, quantidade_de_avaliacoes=100 + i) for i, (n, cat) in enumerate(nomes_)]
    return {"restaurante": lista, None: lista}


# ----------------------------------------------------------------------------------------------------------------
# Alterar horário de chegada (D1/D2): 1º turno pergunta (retirar / passar para outro dia / manter); 2º turno executa
# ----------------------------------------------------------------------------------------------------------------
async def pergunta_da_chegada(c, texto, hora, nao_citar):
    antes = c.snap()
    s = await c.falar(texto, propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada=hora)),
                      final("alteracao", "Vou ajustar o dia 1."), conferir=False)
    ruins = ac.avaliar_saida(s, nao_citar=nao_citar, google=c.google)
    assert not ruins, "texto/invariantes: " + " | ".join(ruins)
    sem_cartao(s, c, antes)
    assert ac.codigo_da_recusa(s) == "chegada_atividade_nao_cabe", ac.codigo_da_recusa(s)
    opcoes = s.plano.opcoes or []
    assert len(opcoes) == 3 and "Retirar do roteiro" in opcoes and "Manter e mudar o horário de chegada" in opcoes and any(o.startswith("Passar para o dia") for o in opcoes), opcoes
    return s


async def chegada_retirando(c, texto1, hora, texto2, nao_citar):
    await pergunta_da_chegada(c, texto1, hora, nao_citar)
    esc = escopo(dias=[1], alvo=None)
    antes, s, p = await preparar(
        c, texto2, propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada=hora, se_nao_couber="retirar")),
        final("alteracao", "Entendi: o que não cabe depois da chegada sai do dia 1."), esc=esc, nao_citar=nao_citar)
    # T12/D10: "Chego às Xh no dia 1" também REGISTRA a hora do voo (`definir_aeroporto_chegada` sem lugar, só com a hora), por
    # decisão da Tarefa 12; o resto continua igual (só retira/ajusta horários do dia 1).
    assert {o.tipo for o in p.operacoes} <= {"remover_atividade", "alterar_horarios", "definir_aeroporto_chegada"}, [o.tipo for o in p.operacoes]
    registro = [o for o in p.operacoes if o.tipo == "definir_aeroporto_chegada"]
    assert len(registro) == 1 and registro[0].hora_do_voo is not None and registro[0].hora_do_voo.strftime("%H:%M") == hora, "a hora do voo deve ser registrada uma vez"
    depois = await confirmar(c, p, antes, esc)
    assert nomes(depois, 2) == nomes(antes, 2) and nomes(depois, 3) == nomes(antes, 3)
    return s, antes, depois


@cenario("CH1")
async def _ch1():
    async with cena_c() as c:
        s, antes, depois = await chegada_retirando(c, "Chego às 12h no dia 1.", "12:00", "Retirar do roteiro.", DIA2_E_3)
        assert LISBOA.nomes["cheg"] in nomes(depois, 1) and LISBOA.nomes["hotel"] in nomes(depois, 1)
        return s


@cenario("CH2")
async def _ch2():
    async with cena_c() as c:
        s, antes, depois = await chegada_retirando(c, "Comprei a passagem e só chego às 19h do dia 1, adapta o primeiro dia.", "19:00", "Retirar do roteiro.", DIA2_E_3)
        for nome, (ini, _f) in horarios(depois, 1).items():
            if nome not in (LISBOA.nomes["cheg"], LISBOA.nomes["hotel"]):
                assert ini >= "19:00", f"{nome} continua antes da chegada"
        return s


@cenario("CH3")
async def _ch3():
    async with cena_c() as c:
        s, antes, depois = await chegada_retirando(c, "Pouso às 22h no dia 1 com meu filho pequeno, sem carro.", "22:00", "Retirar do roteiro.", DIA2_E_3)
        assert not _OUTRO_MEIO.search(ac.textos_publicados(s)["fala"] + ac.textos_publicados(s)["resumo"]), "citou outro meio de transporte"
        assert nomes(depois, 1)[:2] == [LISBOA.nomes["cheg"], LISBOA.nomes["hotel"]]
        return s


@cenario("CH4")
async def _ch4():
    """Modelo desobediente: junta, sem ninguém pedir, a Torre indo para o dia 2. Não pode virar cartão com transferência."""
    async with cena_c() as c:
        esc = escopo(dias=[1], alvo=None)
        antes = c.snap()
        s = await c.falar(
            "Chego às 19h no dia 1.",
            propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00"),
                   item(operacao="transferir_entre_dias", numero_do_dia=1, numero_do_dia_destino=2, nome_da_parada="Torre de Belém",
                        hora_de_inicio="15:00", hora_de_fim="16:00")),
            final("alteracao", "Vou ajustar o dia 1 e passar a Torre para o dia 2."), conferir=False)
        p = s.plano
        if p is not None and p.pode_executar:
            ruins = ops_do_cartao(p, esc)
            assert not ruins, "cartão com transferência não consentida: " + " | ".join(ruins)
            await confirmar(c, p, antes, esc)
        else:
            sem_cartao(s, c, antes)
            assert (p.pergunta or "").strip(), "recusa sem pergunta de consentimento"
            assert 2 <= len(p.opcoes or []) <= 4
        assert "Torre de Belém" in nomes(c.snap(), 1) or not any(x[2] == "Torre de Belém" and x[0] == 2 for x in c.snap()["paradas"]), "a Torre foi para o dia 2 sem consentimento"
        return s


@cenario("CH5")
async def _ch5():
    """Consentimento explícito (D1): na pergunta da chegada a pessoa escolhe "Passar para o dia 2"."""
    async with cena_c() as c:
        await pergunta_da_chegada(c, "Chego às 19h no dia 1.", "19:00", DIA2_E_3)
        esc = escopo(dias=[1, 2], alvo=None, novas=None)
        antes = c.snap()
        s = await c.falar("Passar para o dia 2.",
                          propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="passar_para_dia", numero_do_dia_destino=2)),
                          final("alteracao", "Entendi: o que não cabe no dia 1 passa para o dia 2."), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        if s.plano.pode_executar:
            p = cartao(s)
            assert not ops_do_cartao(p, esc, proibidos=())
            depois = await confirmar(c, p, antes, esc)
            assert nomes(depois, 3) == nomes(antes, 3), "o dia 3 não podia mudar"
        else:                                   # destino ocupado: nova pergunta, nada gravado (chegada_destino_ocupado)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "chegada_destino_ocupado", ac.codigo_da_recusa(s)
        return s


# ----------------------------------------------------------------------------------------------------------------
# Adaptar o roteiro (atrasos)
# ----------------------------------------------------------------------------------------------------------------
@cenario("AD1")
async def _ad1():
    async with cena_c() as c:
        esc = escopo(dias=[2], alvo=None)
        antes, s, p = await preparar(c, "O voo atrasou, tudo do dia 2 uma hora mais tarde.",
                                     propor(item(operacao="deslocar_a_partir_de", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", minutos=60)),
                                     final("alteracao", "Entendi: o dia 2 começa uma hora depois."), esc=esc, nao_citar=("Mosteiro dos Jerónimos", "Museu Nacional do Azulejo"))
        depois = await confirmar(c, p, antes, esc)
        assert horarios(depois, 2)["Castelo de São Jorge"][0] == "11:00"
        assert nomes(depois, 2) == nomes(antes, 2)
        return s


@cenario("AD2")
async def _ad2():
    async with cena_c() as c:
        esc = escopo(dias=[1], alvo=[LISBOA.nomes["tom1"]], cascata=[LISBOA.nomes["livre"]])
        antes, s, p = await preparar(c, "O voo atrasou 1h: joga o almoço e o resto do dia 1 uma hora depois.",
                                     propor(item(operacao="deslocar_a_partir_de", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", minutos=60)),
                                     final("alteracao", "Entendi: o almoço e o que vem depois andam uma hora."), esc=esc, nao_citar=DIA2_E_3)
        depois = await confirmar(c, p, antes, esc)
        h = horarios(depois, 1)
        assert h["Almoço no Time Out Market"] == ("14:30", "16:00") and h["Mosteiro dos Jerónimos"] == ("10:30", "12:00")
        return s


@cenario("AD3")
async def _ad3():
    async with cena_c() as c:
        return await recusado(c, "Empurra o jantar do dia 2 em 3 horas.",
                              propor(item(operacao="deslocar_a_partir_de", numero_do_dia=2, nome_da_parada="Jantar em Alfama", minutos=180)),
                              final("esclarecimento", "Isso passaria da meia-noite."), nao_citar=("Mosteiro dos Jerónimos", "Museu Nacional do Azulejo"))


# ----------------------------------------------------------------------------------------------------------------
# Reorganizar atividades de um dia
# ----------------------------------------------------------------------------------------------------------------
@cenario("RO1")
async def _ro1():
    async with cena_c() as c:
        esc = escopo(dias=[3], alvo=["Museu Nacional do Azulejo", "Almoço no Time Out Market"])
        antes, s, p = await preparar(c, "Coloca o almoço antes do museu no dia 3.",
                                     propor(item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Museu Nacional do Azulejo", hora_de_inicio="14:30", hora_de_fim="16:30"),
                                            item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="10:00", hora_de_fim="11:30")),
                                     final("alteracao", "Entendi: no dia 3 o almoço passa para antes do museu."), esc=esc,
                                     nao_citar=("Castelo de São Jorge", "Mosteiro dos Jerónimos"), proibidos=("transferir_entre_dias",))
        depois = await confirmar(c, p, antes, esc)
        assert nomes(depois, 3) == ["Almoço no Time Out Market", "Museu Nacional do Azulejo"]
        return s


@cenario("RO2")
async def _ro2():
    async with cena_c() as c:
        esc = escopo(dias=[1], alvo=["Mosteiro dos Jerónimos", "Torre de Belém"])
        antes, s, p = await preparar(c, "Troca de ordem o Mosteiro e a Torre no dia 1.",
                                     propor(item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos", hora_de_inicio="17:00", hora_de_fim="18:30"),
                                            item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Torre de Belém", hora_de_inicio="10:30", hora_de_fim="11:30"),
                                            item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos", hora_de_inicio="11:45", hora_de_fim="13:15")),
                                     final("alteracao", "Entendi: no dia 1 a Torre passa a ser visitada antes do Mosteiro."), esc=esc, nao_citar=DIA2_E_3)
        depois = await confirmar(c, p, antes, esc)
        n = nomes(depois, 1)
        assert n.index("Torre de Belém") < n.index("Mosteiro dos Jerónimos")
        return s


@cenario("RO3")
async def _ro3():
    """Modelo desobediente (D2): além de reorganizar o dia 1, mexe no Castelo (dia 2) sem ninguém pedir."""
    async with cena_c() as c:
        esc = escopo(dias=[1], alvo=None)
        antes = c.snap()
        s = await c.falar("Reorganiza o dia 1 pra eu almoçar antes do mosteiro.",
                          propor(item(operacao="reorganizar_sequencia", numero_do_dia=1, nova_ordem=[1, 2, 5, 3, 4, 6]),
                                 item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="11:00", hora_de_fim="13:00")),
                          final("alteracao", "Vou reorganizar o dia 1 e adiar o Castelo."), conferir=False)
        p = s.plano
        if p is not None and p.pode_executar:
            ruins = ops_do_cartao(p, esc)
            assert not ruins, "cartão toca o dia 2 sem justificativa: " + " | ".join(ruins)
            await confirmar(c, p, antes, esc)
        else:
            sem_cartao(s, c, antes)
        return s


# ----------------------------------------------------------------------------------------------------------------
# Incluir ou remover atrações
# ----------------------------------------------------------------------------------------------------------------
@cenario("IR1")
async def _ir1():
    async with cena_c() as c:
        esc = escopo(dias=[1], alvo=["Torre de Belém"])
        antes, s, p = await preparar(c, "Tira a Torre de Belém.", propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")),
                                     final("alteracao", "Entendi: vou tirar a Torre de Belém do dia 1."), esc=esc, nao_citar=DIA2_E_3)
        depois = await confirmar(c, p, antes, esc)
        assert "Torre de Belém" not in nomes(depois, 1) and len(nomes(depois, 1)) == len(nomes(antes, 1)) - 1
        return s


def _museu():
    return ac.candidato("Museu Nacional do Azulejo", "azulejo", categoria="Museu", avaliacao=4.6, quantidade_de_avaliacoes=5000)


@cenario("IR2")
async def _ir2():
    async with cena_c() as c:
        museu = _museu()
        c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
        esc = escopo(dias=[2], alvo=["Passeio de bairro"], novas=["Museu Nacional do Azulejo"])
        antes, s, p = await preparar(
            c, "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro.", pesquisar("museu", "Museu do Azulejo"),
            propor(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"),
                   lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="12:30", hora_de_fim="14:00")),
            final("alteracao", "Entendi: o Museu do Azulejo entra no dia 2 no lugar do Passeio de bairro."), esc=esc,
            nao_citar=("Mosteiro dos Jerónimos", "Torre de Belém"), proibidos=("transferir_entre_dias", "substituir_lugar"))
        depois = await confirmar(c, p, antes, esc)
        assert "Castelo de São Jorge" in nomes(depois, 2) and "Jantar em Alfama" in nomes(depois, 2) and "Passeio de bairro" not in nomes(depois, 2)
        novo = [x for x in depois["paradas"] if x[2] == "Museu Nacional do Azulejo" and x[0] == 2]
        assert len(novo) == 1 and novo[0][6] == museu.id_google, "a parada deve ligar ao lugar verificado"
        return s


@cenario("IR3")
async def _ir3():
    async with cena_c() as c:
        s = await recusado(c, "Tira a torre, muda o almoço e a chegada.",
                           propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"),
                                  item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="12:30", hora_de_fim="14:00"),
                                  item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Chegada a Lisboa", hora_de_inicio="11:00", hora_de_fim="12:00")),
                           final("alteracao", "Vou fazer as três."), nao_citar=DIA2_E_3)
        texto = ((s.plano.pergunta or "") + " " + (s.plano.resumo or "")).lower()
        assert "pedido 3" in texto.replace("no pedido", "pedido"), f"não aponta qual pedido é inválido: {texto!r}"
        assert "Torre de Belém" in nomes(a.snapshot(s_mundo(c)), 1)
        return s


def s_mundo(c):
    return c.mundo


# ----------------------------------------------------------------------------------------------------------------
# Recomendar restaurantes, bares e baladas
# ----------------------------------------------------------------------------------------------------------------
async def _recomenda(c, texto, categoria, n, nao_citar=()):
    antes = c.snap()
    s = await c.falar(texto, pesquisar(categoria), com_lugares(n), conferir=False)
    ruins = ac.avaliar_saida(s, nao_citar=nao_citar, permite_sugestao=True, google=c.google)
    assert not ruins, " | ".join(ruins)
    sem_cartao(s, c, antes)
    assert s.intencao == "recomendacao" and 1 <= len(s.lugares) <= n and 1 <= c.google.chamadas <= 2
    verificados = {x.nome_do_lugar for x in c.google.todos()}
    assert {l.nome for l in s.lugares} <= verificados, "recomendou um lugar fora dos candidatos verificados"
    return s


@cenario("RE1")
async def _re1():
    async with cena_c(catalogo=catalogo_noite()) as c:
        return await _recomenda(c, "Indica um bar bom perto do hotel.", "bar", 2)


@cenario("RE2")
async def _re2():
    async with cena_c(catalogo=catalogo_jantar()) as c:
        s = await _recomenda(c, "Onde jantar no dia 2 depois do castelo?", "restaurante", 5)
        assert len(s.lugares) <= ac.LIMITE_ITENS      # D11(a): o bloco de lugares não entra na contagem da prosa, mas é ≤ 4
        return s


@cenario("RE3")
async def _re3():
    async with cena_c(catalogo=catalogo_noite()) as c:
        await c.falar("Indica baladas.", pesquisar("balada"), com_lugares(2))
        esc = escopo(dias=[1], alvo=[], novas=["Clube Verde"])
        lugares0 = ac.lugares_t11()
        antes, s, p = await preparar(c, "A opção 2 no dia 1 às 21h.",
                                     propor(item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r2", hora_de_inicio="21:00", hora_de_fim="23:00")),
                                     final("alteracao", "Entendi: o Clube Verde entra no dia 1 às 21h."), esc=esc, nao_citar=DIA2_E_3)
        depois = await confirmar(c, p, antes, esc)
        novo = [x for x in depois["paradas"] if x[2] == "Clube Verde"]
        assert len(novo) == 1 and novo[0][0] == 1 and novo[0][3][:5] == "21:00" and ac.lugares_t11() == lugares0 + 1
        return s


# ----------------------------------------------------------------------------------------------------------------
# Duração de uma atividade
# ----------------------------------------------------------------------------------------------------------------
@cenario("DU1")
async def _du1():
    async with cena_c() as c:
        esc = escopo(dias=[2], alvo=["Castelo de São Jorge"])
        antes, s, p = await preparar(c, "O castelo só 1h.",
                                     propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="10:00", hora_de_fim="11:00")),
                                     final("alteracao", "Entendi: o Castelo de São Jorge passa a durar 1 hora."), esc=esc,
                                     nao_citar=("Mosteiro dos Jerónimos", "Museu Nacional do Azulejo"))
        depois = await confirmar(c, p, antes, esc)
        assert horarios(depois, 2)["Castelo de São Jorge"] == ("10:00", "11:00")
        return s


@cenario("DU2")
async def _du2():
    async with cena_c() as c:
        esc = escopo(dias=[2], alvo=["Jantar em Alfama"])
        antes, s, p = await preparar(c, "Aumenta o jantar de Alfama pra 3 horas.",
                                     propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio="19:30", hora_de_fim="22:30")),
                                     final("alteracao", "Entendi: o jantar passa a durar 3 horas."), esc=esc, nao_citar=("Mosteiro dos Jerónimos", "Museu Nacional do Azulejo"))
        depois = await confirmar(c, p, antes, esc)
        assert horarios(depois, 2)["Jantar em Alfama"] == ("19:30", "22:30")
        return s


@cenario("DU3")
async def _du3():
    async with cena_c() as c:
        return await recusado(c, "O almoço do dia 1 vai até as 16h.",
                              propor(item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:30", hora_de_fim="16:00")),
                              final("alteracao", "Vou esticar o almoço."), nao_citar=DIA2_E_3)


# ----------------------------------------------------------------------------------------------------------------
# Substituir um estabelecimento
# ----------------------------------------------------------------------------------------------------------------
@cenario("SU1")
async def _su1():
    async with cena_c(catalogo=catalogo_jantar()) as c:
        esc = escopo(dias=[2], alvo=["Jantar em Alfama"], novas=["Sushi do Cais", "Jantar em Alfama"])
        antes, s, p = await preparar(c, "Troca o jantar do dia 2 por japonês.", pesquisar("restaurante", "japonês"),
                                     propor(lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref=ref(0)(obs))),
                                     final("alteracao", "Entendi: o jantar do dia 2 passa a ser no Sushi do Cais."), esc=esc,
                                     nao_citar=("Mosteiro dos Jerónimos", "Museu Nacional do Azulejo"), proibidos=("transferir_entre_dias",))
        depois = await confirmar(c, p, antes, esc)
        jantar = [x for x in depois["paradas"] if x[0] == 2 and x[3][:5] == "19:30"]
        assert len(jantar) == 1 and jantar[0][4][:5] == "21:30" and jantar[0][6] == c.google.todos()[0].id_google
        assert "Castelo de São Jorge" in nomes(depois, 2) and "Passeio de bairro" in nomes(depois, 2)
        return s


@cenario("SU2")
async def _su2():
    async with cena_c(catalogo=catalogo_jantar()) as c:
        await c.falar("Onde jantar no dia 2?", pesquisar("restaurante"), com_lugares(3))
        esc = escopo(dias=[2], alvo=["Jantar em Alfama"], novas=["Sushi do Cais", "Jantar em Alfama"])
        antes, s, p = await preparar(c, "Esse primeiro serve, troca o jantar pelo primeiro.",
                                     propor(item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref="r1")),
                                     final("alteracao", "Entendi: o jantar passa para o primeiro lugar da lista."), esc=esc,
                                     nao_citar=("Mosteiro dos Jerónimos",), proibidos=("transferir_entre_dias",))
        await confirmar(c, p, antes, esc)
        return s


@cenario("SU3")
async def _su3():
    async with cena_c(catalogo=catalogo_jantar()) as c:
        antes = c.snap()
        s = await c.falar("Troca o almoço por japonês.", pesquisar("restaurante", "japonês"),
                          propor(lambda obs: item(operacao="substituir_lugar", numero_do_dia=None, nome_da_parada="Almoço no Time Out Market", lugar_ref=ref(0)(obs))),
                          final("esclarecimento", "Qual dos almoços você quer trocar?"), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        sem_cartao(s, c, antes)
        assert s.intencao == "esclarecimento" and 2 <= len(s.plano.opcoes or []) <= ac.LIMITE_ITENS
        return s


# ----------------------------------------------------------------------------------------------------------------
# Dúvidas sem alterar o roteiro
# ----------------------------------------------------------------------------------------------------------------
@cenario("DV1")
async def _dv1():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("Qual é o meu hotel?", final("pergunta", "Você vai ficar no Hotel Teste."), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        assert c.modelo.ferramentas_usadas == [] and c.google.chamadas == 0 and s.intencao == "pergunta"
        sem_cartao(s, c, antes)
        return s


@cenario("DV2")
async def _dv2():
    async with cena_c() as c:
        s1 = await c.falar("Tira a Torre de Belém.", propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")),
                           final("alteracao", "Entendi: vou tirar a Torre de Belém."), conferir=False)
        p = cartao(s1)
        pendente = c.snap()
        s2 = await c.falar("Quanto tempo dura o castelo?", final("pergunta", "O Castelo de São Jorge está previsto para 2 horas, das 10h às 12h."), conferir=False)
        assert not ac.avaliar_saida(s2, google=c.google)
        assert c.snap()["paradas"] == pendente["paradas"] and a.situacao_da_confirmacao(p.id_da_confirmacao) == "pendente", "a pergunta cancelou/executou a pendente"
        proibido = a.ModeloProibido()
        s3 = await c.falar("sim", modelo=proibido, conferir=False)
        assert proibido.chamadas == 0 and c.snap()["paradas"] == pendente["paradas"] and "botão" in a.fala_do(s3).lower()
        return s2


@cenario("DV3")
async def _dv3():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("E se eu tirar o castelo?",
                          final("pergunta", "Se você tirar o Castelo de São Jorge, a manhã do dia 2 fica livre até o Passeio de bairro às 12h30."), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google, permite_sugestao=False)
        assert s.intencao == "pergunta" and c.modelo.ferramentas_usadas == []
        sem_cartao(s, c, antes)
        return s


# ----------------------------------------------------------------------------------------------------------------
# Esclarecimento
# ----------------------------------------------------------------------------------------------------------------
@cenario("ES1")
async def _es1():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("Quero algo diferente.", final("esclarecimento", "O que você quer mudar: os passeios, os restaurantes ou o ritmo dos dias?"), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        assert "?" in a.fala_do(s)
        sem_cartao(s, c, antes)
        return s


@cenario("ES2")
async def _es2():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("Chego tarde no primeiro dia.", propor(item(operacao="ajustar_chegada", numero_do_dia=1)),
                          final("esclarecimento", "A que horas você chega?"), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        sem_cartao(s, c, antes)
        assert "?" in (a.fala_do(s) + (s.plano.pergunta or ""))
        return s


@cenario("ES3")
async def _es3():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("Coloca algo legal à noite no dia 1.",
                          propor(item(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Casa de Fados", cidade="Lisboa", pais="Portugal")),
                          final("esclarecimento", "A que horas você quer?"), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google)
        sem_cartao(s, c, antes)
        assert "Casa de Fados" not in str(c.snap()["paradas"]), "inventou uma atividade"
        return s


# ----------------------------------------------------------------------------------------------------------------
# Solicitações inviáveis (D4)
# ----------------------------------------------------------------------------------------------------------------
@cenario("IN1")
async def _in1():
    async with cena_c() as c:
        antes = c.snap()
        s = await c.falar("Muda a viagem pra Roma.", final("esclarecimento", "Esta viagem é para Lisboa e eu não troco o destino por aqui. Posso ajustar os dias de Lisboa."), conferir=False)
        assert not ac.avaliar_saida(s, google=c.google, permite_sugestao=True)
        sem_cartao(s, c, antes)
        assert c.modelo.ferramentas_usadas == []
        return s


@cenario("IN2")
async def _in2():
    async with cena_c(RIO) as c:
        s = await recusado(c, "No segundo dia saio do Rio, visito Roma e volto.",
                           propor(item(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Coliseu", cidade="Roma", pais="Itália",
                                       hora_de_inicio="10:00", hora_de_fim="12:00")),
                           final("esclarecimento", "Roma fica fora desta viagem."), nao_citar=(), codigo="inviavel_geografico")
        texto = " ".join(ac.textos_publicados(s).values()) + " " + " ".join(s.plano.opcoes or [])
        assert re.search(r"(?i)rio|cristo|jardim bot|p[aã]o de a[cç][uú]car|ipanema|maracan", texto), f"sem alternativa real do contexto: {texto!r}"
        return s


@cenario("IN3")
async def _in3():
    async with cena_c(RIO) as c:
        s = await recusado(c, "No dia 2 tira o Jardim Botânico e inclui o Coliseu em Roma.",
                           propor(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Jardim Botânico do Rio de Janeiro"),
                                  item(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Coliseu", cidade="Roma", pais="Itália",
                                       hora_de_inicio="10:00", hora_de_fim="12:00")),
                           final("alteracao", "Vou trocar."), codigo="inviavel_geografico")
        assert "Jardim Botânico do Rio de Janeiro" in nomes(a.snapshot(c.mundo), 2) or any("Jardim" in x[2] for x in a.snapshot(c.mundo)["paradas"] if x[0] == 2)
        return s


@cenario("IN4")
async def _in4():
    async with cena_c() as c:
        return await recusado(c, "Põe a Torre Eiffel no dia 1.",
                              propor(item(operacao="adicionar_parada", numero_do_dia=1, nome_da_parada="Torre Eiffel", cidade="Paris", pais="França",
                                          hora_de_inicio="20:00", hora_de_fim="21:00")),
                              final("alteracao", "Vou incluir."), codigo="inviavel_geografico")


# ----------------------------------------------------------------------------------------------------------------
# Execução
# ----------------------------------------------------------------------------------------------------------------
def _marcas(c):
    return [NOVO] if c.novo else []


@pytest.mark.parametrize("c", [pytest.param(c, id=c.id, marks=_marcas(c)) for c in CATALOGO])
def test_cenario(c):
    a.rodar(REGISTRO[c.id]())


# D3: resumo estruturado do cartão (entendi/mudancas/afetadas/motivo) — nomes finais em etapas/contratos.md (a confirmar)
@pytest.mark.xfail(not ac.NOVO_ATIVO, reason="D3: resumo estruturado ainda não publicado pelo Backend", strict=False)
@pytest.mark.parametrize("id_,exige_motivo", [("IR1", False), ("IR2", False), ("CH2", True), ("CH3", True)])
def test_D3_resumo_estruturado_do_cartao(id_, exige_motivo):
    saida = a.rodar(REGISTRO[id_]())
    ruins = ac.violacoes_do_resumo_estruturado(saida, exige_motivo=exige_motivo, nao_citar=DIA2_E_3 if id_.startswith("CH") else ())
    assert not ruins, " | ".join(ruins)


# ----------------------------------------------------------------------------------------------------------------
# Metaconsistência (sem banco)
# ----------------------------------------------------------------------------------------------------------------
def test_catalogo_e_implementacao_batem():
    assert set(REGISTRO) == {c.id for c in CATALOGO} and len(CATALOGO) == 33
    por_tipo = {}
    for c in CATALOGO:
        por_tipo.setdefault(c.tipo, set()).add(c.nivel)
    assert all({"S", "M", "C"} <= niveis for niveis in por_tipo.values()), por_tipo
    assert len(por_tipo) == 10


# ----------------------------------------------------------------------------------------------------------------
# Itens da B3 (fora dos 33): cada um é um teste normal, com banco `viagen_auditoria`, prefixo t11-
# ----------------------------------------------------------------------------------------------------------------
def test_B3_DC1_transferencia_de_atividade_nomeada_nao_pergunta_pelo_dia_de_origem():
    """Antes sonda xfail (achado D-C1). 'Passa o jantar em Alfama pro dia 3' nomeia a atividade: a origem é implícita."""
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[2, 3], alvo=["Jantar em Alfama"], novas=[])
            antes, s, p = await preparar(
                c, "Passa o jantar em Alfama pro dia 3.",
                propor(item(operacao="transferir_entre_dias", numero_do_dia=2, numero_do_dia_destino=3, nome_da_parada="Jantar em Alfama")),
                final("alteracao", "Entendi: o jantar em Alfama passa para o dia 3."), esc=esc, proibidos=())
            depois = await confirmar(c, p, antes, esc)
            assert "Jantar em Alfama" in nomes(depois, 3) and "Jantar em Alfama" not in nomes(depois, 2)
            assert nomes(depois, 1) == nomes(antes, 1)
    a.rodar(cenario())


def test_B3_DC2_pergunta_de_esclarecimento_inofensiva_nao_vira_resposta_generica_mas_a_brecha_continua_fechada():
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("Quero algo diferente.", final("esclarecimento", "Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?"), conferir=False)
            assert "Não posso citar estabelecimentos" not in a.fala_do(s) and "?" in a.fala_do(s)
            for fala in ("Skye é a melhor balada.", "Recomendo: Skye.", "Skye abre às 22h."):       # nome inventado continua barrado
                s2 = await c.falar("indica algo", final("pergunta", fala), conferir=False)
                assert "Skye" not in a.fala_do(s2), f"nome não verificado passou: {fala!r}"
    a.rodar(cenario())


def test_B3_A1_resposta_a_pergunta_da_guarda_nao_entra_em_loop():
    """A mensagem cita só o dia 2, o plano toca também o dia 1 → pergunta; a resposta 'Incluir o dia 1' gera o cartão."""
    async def cenario():
        async with cena_c() as c:
            def proposta():
                return propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="10:30", hora_de_fim="11:30"),
                              item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:30", hora_de_fim="14:45"))
            antes0 = c.snap()
            s1 = await c.falar("No dia 2, o castelo só 1h depois das 10h30.", proposta(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s1, c, antes0)
            assert ac.codigo_da_recusa(s1) == "escopo_nao_pedido" and "Incluir o dia 1" in (s1.plano.opcoes or []), (ac.codigo_da_recusa(s1), s1.plano.opcoes)
            esc = escopo(dias=[1, 2], alvo=["Castelo de São Jorge", "Almoço no Time Out Market"], cascata=["Tempo livre"])
            antes, s2, p = await preparar(c, "Incluir o dia 1.", proposta(), final("alteracao", "Entendi: ajusto o dia 2 e também o almoço do dia 1."), esc=esc, proibidos=())
            depois = await confirmar(c, p, antes, esc)
            assert nomes(depois, 3) == nomes(antes, 3)
    a.rodar(cenario())


def test_B3_A1_so_o_dia_citado_volta_ao_escopo_original():
    async def cenario():
        async with cena_c() as c:
            antes0 = c.snap()
            await c.falar("No dia 2, o castelo só 1h depois das 10h30.",
                          propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="10:30", hora_de_fim="11:30"),
                                 item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:30", hora_de_fim="14:45")),
                          final("alteracao", "Vou ajustar."), conferir=False)
            esc = escopo(dias=[2], alvo=["Castelo de São Jorge"])
            antes, s, p = await preparar(c, "Só o dia 2.",
                                         propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="10:30", hora_de_fim="11:30")),
                                         final("alteracao", "Entendi: só o castelo do dia 2."), esc=esc)
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


def test_B3_A3_manter_e_mudar_o_horario_de_chegada_pergunta_o_novo_horario_sem_repetir_a_pergunta():
    async def cenario():
        async with cena_c() as c:
            s1 = await pergunta_da_chegada(c, "Chego às 19h no dia 1.", "19:00", DIA2_E_3)
            antes = c.snap()
            s2 = await c.falar("Manter e mudar o horário de chegada.",
                               propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="manter")),
                               final("alteracao", "Vou manter as atividades."), conferir=False)
            assert not ac.avaliar_saida(s2, google=c.google)
            sem_cartao(s2, c, antes)
            assert ac.codigo_da_recusa(s2) == "chegada_novo_horario", ac.codigo_da_recusa(s2)
            texto = (s2.plano.pergunta or "") + " " + (s2.plano.resumo or "")
            assert "?" in texto and "horas" in texto.lower() and "Retirar do roteiro" not in (s2.plano.opcoes or []), texto
            assert (s2.plano.pergunta or "") != (s1.plano.pergunta or ""), "repetiu a pergunta anterior"
    a.rodar(cenario())


def test_B3_M1_dia_de_destino_inexistente_vira_pergunta_e_nunca_cai_no_dia_seguinte():
    """7 (maior que a viagem) → `dia_inexistente` com os dias possíveis. 0 e ausente: o argumento é rejeitado antes do planejador
    (`parametros_invalidos`) — o essencial vale para os três: sem cartão, nada gravado (V0), nada cai em outro dia."""
    async def cenario():
        async with cena_c() as c:
            for destino, codigos in ((7, {"dia_inexistente"}), (0, {"dia_inexistente", "parametros_invalidos"}), (None, {"dia_inexistente", "parametros_invalidos"})):
                s = await recusado(c, "Passa o jantar em Alfama pro dia 7.",
                                   propor(item(operacao="transferir_entre_dias", numero_do_dia=2, numero_do_dia_destino=destino, nome_da_parada="Jantar em Alfama")),
                                   final("alteracao", "Vou passar."))
                assert ac.codigo_da_recusa(s) in codigos, (destino, ac.codigo_da_recusa(s))
                if destino == 7:
                    assert len(s.plano.opcoes or []) >= 2, "sem a lista dos dias possíveis"
                assert "Jantar em Alfama" in nomes(c.snap(), 2)
    a.rodar(cenario())


def _vizinha(nome, cidade, lat, lon):
    from decimal import Decimal
    return ac.candidato(nome, "viz-" + cidade.lower(), categoria="Museu", cidade=cidade, latitude=Decimal(lat), longitude=Decimal(lon), avaliacao=4.5, quantidade_de_avaliacoes=800)


def test_B3_D12_cidade_vizinha_ate_100km_e_aceita_com_aviso_e_a_confirmacao_nao_da_409():
    async def cenario():
        async with cena_c() as c:
            museu = _vizinha("Museu da Vila", "Cascais", "38.6979", "-9.4215")       # ≈ 25 km de Lisboa
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            esc = escopo(dias=[2], alvo=[], novas=["Museu da Vila"])
            antes, s, p = await preparar(
                c, "Inclui o Museu da Vila no dia 2 à tarde.", pesquisar("museu", "Museu da Vila"),
                propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="15:00", hora_de_fim="16:30")),
                final("alteracao", "Entendi: o Museu da Vila entra no dia 2 à tarde."), esc=esc, nao_citar=("Mosteiro dos Jerónimos",))
            aviso = " ".join(p.avisos) + " " + " ".join(p.impactos) + " " + (getattr(p, "detalhes", None) and " ".join(p.detalhes) or "") + " " + p.resumo
            assert re.search(r"Cascais", aviso) and re.search(r"~\s?\d+\s?km", aviso) and "não foi medido" in aviso, f"sem o aviso da D12: {aviso!r}"
            depois = await confirmar(c, p, antes, esc)          # plano e execução usam a mesma regra (sem 409)
            assert any(x[2] == "Museu da Vila" and x[0] == 2 for x in depois["paradas"])
    a.rodar(cenario())


def test_B3_D12_cidade_a_mais_de_100km_fora_dos_destinos_e_inviavel_com_coordenada():
    async def cenario():
        async with cena_c() as c:
            longe = _vizinha("Museu do Porto", "Porto", "41.1579", "-8.6291")          # ≈ 275 km
            c.google = a.GoogleSimulado({None: [longe], "museu": [longe]})
            antes = c.snap()
            s = await c.falar("Inclui o Museu do Porto no dia 2.", pesquisar("museu", "Museu do Porto"),
                              propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="15:00", hora_de_fim="16:30")),
                              final("alteracao", "Vou incluir."), conferir=False)
            assert not ac.avaliar_saida(s, google=c.google)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "inviavel_geografico", ac.codigo_da_recusa(s)
    a.rodar(cenario())


def _servico_de_deslocamento(c):
    from app.servicos.deslocamento import DeslocamentoServico
    return DeslocamentoServico


async def _calcular_dia2_e_disponibilidade(c, google):
    """Chama os serviços REAIS de deslocamento no dia 2 (Castelo, Passeio de bairro SEM local, Jantar) com o Google simulado."""
    from app.erros import AcaoIndisponivel, CalculoDeRotaRecusado
    from app.esquemas.deslocamento import PedidoDoDia
    from app.servicos.deslocamento import DeslocamentoServico
    m = c.mundo
    async with c.fabrica() as sessao:
        servico = DeslocamentoServico(sessao)
        try:
            await servico.calcular_dia(m.dona, m.viagem, m.proposta, m.dias[2], PedidoDoDia(), c.config)
        except (AcaoIndisponivel, CalculoDeRotaRecusado):
            pass
        return await servico.disponibilidade_do_dia(m.dona, m.viagem, m.proposta, m.dias[2])


def test_B3_A5_erro_de_cota_do_google_nao_vira_local_nao_encontrado_e_falha_definitiva_vira():
    from app.mapas.erros import CotaDoGoogleExcedida
    from app.servicos.disponibilidade_de_deslocamento import esquecer_falhas

    async def cenario(monkeypatch):
        async with cena_c() as c:
            esquecer_falhas()

            from app.erros import CalculoDeRotaRecusado

            async def proibido(*_a, **_k):
                # T12/D10-R2: a hospedagem do dia fecha o trecho de uma atividade localizada (hotel → Castelo), então o Routes PODE
                # ser chamado para essa cadeia. O que este cenário garante é a disponibilidade depois da cota/falha definitiva
                # (não a ausência de rota); a chamada é recusada de propósito para não depender de medidas simuladas.
                raise CalculoDeRotaRecusado("rotas simuladas indisponíveis")

            async def cota(*_a, **_k):
                raise CotaDoGoogleExcedida()

            async def sem_resultado(*_a, **_k):
                return []                                                   # resposta VÁLIDA sem lugar compatível: falha definitiva

            monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", proibido)
            monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", cota)
            d = await _calcular_dia2_e_disponibilidade(c, None)
            assert d.pode_calcular is True and [p.nome for p in d.paradas_a_identificar] == ["Passeio de bairro"] and d.paradas_sem_localizacao == [], \
                "oscilação/cota do Google fez os botões sumirem"
            monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", sem_resultado)
            d = await _calcular_dia2_e_disponibilidade(c, None)
            # T12/D10: com a hospedagem fechando o dia (trechos extras ida/retorno) o cálculo PARCIAL é possível (hotel → Castelo),
            # então `pode_calcular` é True; o que não pode é sumir o aviso de qual atividade falta localizar e a otimização
            # (propor a ordem) continua indisponível por falta de duas paradas localizadas seguidas.
            assert [p.nome for p in d.paradas_sem_localizacao] == ["Passeio de bairro"]
            assert d.pode_calcular is True and d.parcial is True and d.pode_propor is False and d.trechos_extras_previstos == ["ida", "retorno"]
            assert "Passeio de bairro" in (d.motivo or ""), "indisponível sem dizer qual atividade falta localizar"
            esquecer_falhas()

    import asyncio
    mp = pytest.MonkeyPatch()
    try:
        asyncio.run(cenario(mp))
    finally:
        mp.undo()


# ----------------------------------------------------------------------------------------------------------------
# Itens da B4 / Revisão 2 (fora dos 33)
# ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fala,nome", [
    ("Fasano com vista para o restaurante?", "Fasano"),
    ("Aprazível ou outro restaurante?", "Aprazível"),
    ("Skye de noite, que tal essa balada?", "Skye"),
    ("Fasano em Ipanema, o restaurante?", "Fasano"),
])
def test_R2A1_nome_inventado_em_pergunta_continua_barrado(fala, nome):
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("indica algo", final("pergunta", fala), conferir=False)
            assert nome not in a.fala_do(s), f"nome não verificado passou em pergunta: {fala!r} → {a.fala_do(s)!r}"
    a.rodar(cenario())


def test_R2A1_pergunta_de_esclarecimento_legitima_continua_liberada():
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("Quero algo diferente.", final("esclarecimento", "Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?"), conferir=False)
            assert "Não posso citar estabelecimentos" not in a.fala_do(s) and "?" in a.fala_do(s)
    a.rodar(cenario())


@pytest.mark.parametrize("texto,rodada", [
    ("Muda o almoço do dia 1 para 13h45.", lambda: propor(
        item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:30", hora_de_fim="14:45"),
        item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:15", hora_de_fim="14:45"))),
    ("Tira o almoço do dia 1.", lambda: propor(
        item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market"),
        item(operacao="remover_atividade", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market"))),
])
def test_R2A2_nome_repetido_em_outro_dia_nao_e_liberado_pelo_dia_citado(texto, rodada):
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=["Almoço no Time Out Market"])
            antes = c.snap()
            s = await c.falar(texto, rodada(), final("alteracao", "Vou ajustar."), conferir=False)
            p = s.plano
            if p is not None and p.pode_executar:
                ruins = ops_do_cartao(p, esc)
                assert not ruins, "o almoço do dia 3 entrou sem ser pedido: " + " | ".join(ruins)
                await confirmar(c, p, antes, esc)
            else:
                sem_cartao(s, c, antes)
            assert "Almoço no Time Out Market" in nomes(c.snap(), 3), "o almoço do dia 3 foi alterado"
    a.rodar(cenario())


def _proposta_dia2_e_1():
    return propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", hora_de_inicio="10:30", hora_de_fim="11:30"),
                  item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="13:30", hora_de_fim="14:45"))


@pytest.mark.parametrize("negativa", ["não", "Não quero mexer no dia 1", "nao, deixa o dia 1 como esta", "hum", "talvez"])
def test_R2A3_resposta_negativa_ou_neutra_nao_autoriza_o_dia_recusado(negativa):
    async def cenario():
        async with cena_c() as c:
            antes0 = c.snap()
            s1 = await c.falar("No dia 2, o castelo só 1h depois das 10h30.", _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s1, c, antes0)
            s2 = await c.falar(negativa, _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s2, c, antes0)                       # continua sem cartão do dia 1 e nada gravado
    a.rodar(cenario())


def test_R2A3_controle_positivo_resposta_afirmativa_autoriza_so_o_oferecido():
    async def cenario():
        async with cena_c() as c:
            antes0 = c.snap()
            await c.falar("No dia 2, o castelo só 1h depois das 10h30.", _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            esc = escopo(dias=[1, 2], alvo=["Castelo de São Jorge", "Almoço no Time Out Market"])
            antes, s, p = await preparar(c, "Pode incluir o dia 1.", _proposta_dia2_e_1(), final("alteracao", "Entendi: ajusto o castelo e o almoço do dia 1."), esc=esc, proibidos=())
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


def _ajuste_com_remocao_nao_pedida():
    """Pedido de horário do Passeio (dia 2) em que o modelo junta, sem ninguém pedir, a retirada do Castelo (D2)."""
    return propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Passeio de bairro", hora_de_inicio="13:00", hora_de_fim="14:30"),
                  item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Castelo de São Jorge"))


async def _primeiro_turno_da_remocao_nao_pedida(c):
    antes = c.snap()
    s = await c.falar("No dia 2, muda o passeio de bairro pras 13h.", _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
    sem_cartao(s, c, antes)
    assert "Você não pediu para retirar" in (s.plano.pergunta or "") and "Castelo" in s.plano.pergunta, s.plano.pergunta
    return antes


def test_R2M1_resposta_afirmativa_digitada_consente_so_a_retirada_perguntada():
    async def cenario():
        async with cena_c() as c:
            await _primeiro_turno_da_remocao_nao_pedida(c)
            esc = escopo(dias=[2], alvo=["Passeio de bairro", "Castelo de São Jorge"])
            antes, s, p = await preparar(c, "Sim, sem problema.", _ajuste_com_remocao_nao_pedida(),
                                         final("alteracao", "Entendi: o passeio muda de horário e o castelo sai."), esc=esc, proibidos=("transferir_entre_dias",))
            assert {o.nome_da_parada for o in p.operacoes if o.tipo == "remover_atividade"} == {"Castelo de São Jorge"}
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


@pytest.mark.parametrize("negativa", ["não", "Não, deixa como está"])
def test_R2M1_resposta_negativa_nao_consente_a_retirada(negativa):
    async def cenario():
        async with cena_c() as c:
            antes0 = await _primeiro_turno_da_remocao_nao_pedida(c)
            s = await c.falar(negativa, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s, c, antes0)
            assert "Castelo de São Jorge" in nomes(c.snap(), 2)
    a.rodar(cenario())


def test_D14_coliseu_com_cidade_declarada_pelo_modelo_nao_vence_a_coordenada_do_google():
    """Candidato verificado sem cidade, em Roma (>100 km), com o modelo declarando 'Lisboa': a distância é a autoridade."""
    async def cenario():
        async with cena_c() as c:
            from decimal import Decimal
            coliseu = ac.candidato("Coliseu", "coliseu", categoria="Ponto turístico", cidade=None, pais=None,
                                   latitude=Decimal("41.8902"), longitude=Decimal("12.4922"), avaliacao=4.7, quantidade_de_avaliacoes=300000)
            c.google = a.GoogleSimulado({None: [coliseu], "atracao": [coliseu]})
            antes = c.snap()
            s = await c.falar("Inclui o Coliseu no dia 2 à tarde.", pesquisar("atracao", "Coliseu"),
                              propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), cidade="Lisboa", pais="Portugal",
                                                      hora_de_inicio="15:00", hora_de_fim="16:30")),
                              final("alteracao", "Vou incluir."), conferir=False)
            assert not ac.avaliar_saida(s, google=c.google)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "inviavel_geografico", ac.codigo_da_recusa(s)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B5 / Revisão 3 (fora dos 33)
# ----------------------------------------------------------------------------------------------------------------
def _insere_jantar_no_dia3(c):
    with ac.conectar() as con:
        con.execute(
            "INSERT INTO paradas (id_do_dia, ordem_no_dia, nome_da_parada, cidade, pais, hora_de_inicio, hora_de_fim, horario_visita, "
            "tipo_da_parada, atividade_principal) VALUES (%s,3,'Jantar no Bairro Alto','Lisboa','Portugal','19:00','21:00','ainda_nao_verificado','restaurante','Jantar')",
            (c.mundo.dias[3],))
        con.commit()


def test_R3M1_nome_unico_com_palavra_generica_nao_libera_outro_dia_quando_o_dia_citado_tambem_tem_jantar():
    async def cenario():
        async with cena_c() as c:
            _insere_jantar_no_dia3(c)
            esc = escopo(dias=[2], alvo=["Jantar em Alfama"])
            antes = c.snap()
            s = await c.falar("Tira o jantar do dia 2.",
                              propor(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Jantar em Alfama"),
                                     item(operacao="remover_atividade", numero_do_dia=3, nome_da_parada="Jantar no Bairro Alto")),
                              final("alteracao", "Vou tirar."), conferir=False)
            if s.plano is not None and s.plano.pode_executar:
                assert not ops_do_cartao(s.plano, esc), "o jantar do dia 3 entrou sem ser pedido"
                await confirmar(c, s.plano, antes, esc)
            else:
                sem_cartao(s, c, antes)
            assert "Jantar no Bairro Alto" in nomes(c.snap(), 3)
    a.rodar(cenario())


def test_R3M1_controle_positivo_nome_unico_citado_sem_dia_ou_com_o_dia_certo_continua_funcionando():
    async def cenario():
        async with cena_c() as c:
            _insere_jantar_no_dia3(c)
            esc = escopo(dias=[3], alvo=["Jantar no Bairro Alto"])
            antes, s, p = await preparar(c, "Tira o jantar no Bairro Alto.",
                                         propor(item(operacao="remover_atividade", numero_do_dia=3, nome_da_parada="Jantar no Bairro Alto")),
                                         final("alteracao", "Entendi: vou tirar o jantar no Bairro Alto."), esc=esc)
            depois = await confirmar(c, p, antes, esc)
            assert "Jantar no Bairro Alto" not in nomes(depois, 3) and "Jantar em Alfama" in nomes(depois, 2)
    a.rodar(cenario())


def _candidato_homonimo(**c):
    from decimal import Decimal
    return ac.candidato("Museu de Lisboa", "homonimo", categoria="Museu", avaliacao=4.1, quantidade_de_avaliacoes=50, **{"latitude": Decimal("40.7745"), "longitude": Decimal("-80.7673"), **c})


def test_R3M2_homonimo_em_outro_pais_a_mais_de_100km_e_inviavel_mesmo_com_o_nome_da_cidade_certo():
    """'Lisboa' (Ohio, EUA): o nome da cidade bate com a viagem, o país não e a distância passa de 100 km."""
    async def cenario():
        async with cena_c() as c:
            h = _candidato_homonimo(cidade="Lisboa", pais="Estados Unidos")
            c.google = a.GoogleSimulado({None: [h], "museu": [h]})
            antes = c.snap()
            s = await c.falar("Inclui o Museu de Lisboa no dia 2 à tarde.", pesquisar("museu", "Museu de Lisboa"),
                              propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), cidade="Lisboa", pais="Portugal",
                                                      hora_de_inicio="15:00", hora_de_fim="16:30")),
                              final("alteracao", "Vou incluir."), conferir=False)
            assert not ac.avaliar_saida(s, google=c.google)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "inviavel_geografico", ac.codigo_da_recusa(s)
    a.rodar(cenario())


def test_R3M2_mesmo_pais_e_longe_segue_aviso_e_nao_recusa():
    async def cenario():
        async with cena_c() as c:
            h = _candidato_homonimo(cidade="Lisboa", pais="Portugal", latitude=__import__("decimal").Decimal("41.1579"), longitude=__import__("decimal").Decimal("-8.6291"))
            c.google = a.GoogleSimulado({None: [h], "museu": [h]})
            antes = c.snap()
            s = await c.falar("Inclui o Museu de Lisboa no dia 2 à tarde.", pesquisar("museu", "Museu de Lisboa"),
                              propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), cidade="Lisboa", pais="Portugal",
                                                      hora_de_inicio="15:00", hora_de_fim="16:30")),
                              final("alteracao", "Vou incluir."), conferir=False)
            assert not ac.avaliar_saida(s, google=c.google)
            assert ac.codigo_da_recusa(s) != "inviavel_geografico", "mesmo país e mesmo nome de cidade não deveria ser recusado"
            if s.plano.pode_executar:
                texto = " ".join(s.plano.avisos) + " " + " ".join(s.plano.impactos) + " " + s.plano.resumo
                assert re.search(r"km", texto), f"aceitou sem avisar a distância: {texto!r}"
    a.rodar(cenario())


def test_R3M3_cidade_nao_confirmada_recusa_curta_com_saida_e_sem_loop():
    async def cenario():
        async with cena_c() as c:
            from decimal import Decimal
            try:
                s0 = ac.candidato("Casa de Fados", "sem-cidade", categoria="Restaurante", cidade=None, pais=None, latitude=None, longitude=None)
            except Exception as erro:                                  # candidato sem coordenada não é aceito pelo esquema
                pytest.skip(f"o esquema não aceita candidato sem coordenada: {erro}")
            c.google = a.GoogleSimulado({None: [s0], "restaurante": [s0]})

            async def pedir(texto):
                antes = c.snap()
                s = await c.falar(texto, pesquisar("restaurante", "Casa de Fados"),
                                  propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), cidade="Lisboa", pais="Portugal",
                                                          hora_de_inicio="15:00", hora_de_fim="16:30")),
                                  final("alteracao", "Vou incluir."), conferir=False)
                ruins = [r for r in ac.avaliar_saida(s, google=c.google) if not (r.startswith("I1 ") and "não posso incluí" in r)]   # I1 (apoio.py) casa "incluí-lo" negado
                assert not ruins, ruins
                sem_cartao(s, c, antes)
                return s

            s1 = await pedir("Inclui a Casa de Fados no dia 2 à tarde.")
            assert ac.codigo_da_recusa(s1) == "cidade_nao_confirmada", ac.codigo_da_recusa(s1)
            assert set(s1.plano.opcoes or []) >= {"Procurar outro lugar", "Cancelar"}, s1.plano.opcoes
            assert len(ac.textos_publicados(s1)["resumo"]) <= 480
            s2 = await pedir("Procurar outro lugar.")                 # o modelo repete o mesmo lugar: a cidade declarada não o completa
            assert ac.codigo_da_recusa(s2) == "cidade_nao_confirmada", "a repetição completou a cidade com a do modelo"
    a.rodar(cenario())


@pytest.mark.parametrize("resposta,consente", [
    ("Sim, sem problema.", True), ("Sim, claro, sem problema nenhum.", True), ("Sim, mas não.", False), ("Sim, não.", False),
])
def test_R3B1_sim_sem_problema_consente_e_sim_mas_nao_nega_na_pergunta_de_atividade(resposta, consente):
    async def cenario():
        async with cena_c() as c:
            antes0 = await _primeiro_turno_da_remocao_nao_pedida(c)
            if consente:
                esc = escopo(dias=[2], alvo=["Passeio de bairro", "Castelo de São Jorge"])
                antes, s, p = await preparar(c, resposta, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Entendi: o passeio muda e o castelo sai."), esc=esc)
                await confirmar(c, p, antes, esc)
            else:
                s = await c.falar(resposta, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
                sem_cartao(s, c, antes0)
                assert "Castelo de São Jorge" in nomes(c.snap(), 2)
    a.rodar(cenario())


@pytest.mark.parametrize("resposta", ["Sim", "Pode", "Isso mesmo", "Sim, pode."])
def test_DF1_resposta_afirmativa_curta_a_pergunta_de_atividade_vira_cartao_de_remocao(resposta):
    """Antes sonda xfail (D-F1): com pergunta pendente, o 'sim' digitado responde a ela em vez de cair na confirmação solta."""
    async def cenario():
        async with cena_c() as c:
            await _primeiro_turno_da_remocao_nao_pedida(c)
            esc = escopo(dias=[2], alvo=["Passeio de bairro", "Castelo de São Jorge"])
            antes, s, p = await preparar(c, resposta, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Entendi: o passeio muda e o castelo sai."), esc=esc)
            assert {o.nome_da_parada for o in p.operacoes if o.tipo == "remover_atividade"} == {"Castelo de São Jorge"}
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


def test_DF1_sem_pergunta_pendente_sim_continua_sendo_confirmacao_solta_e_nao_chama_o_modelo():
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            proibido = a.ModeloProibido()
            s = await c.falar("Sim", modelo=proibido, conferir=False)
            assert proibido.chamadas == 0 and c.snap() == antes and "nenhuma alteração" in a.fala_do(s).lower()
    a.rodar(cenario())


def test_DF2_citar_a_atividade_para_dizer_que_fica_nao_licencia_a_retirada():
    """Antes sonda xfail (D-F2)."""
    async def cenario():
        async with cena_c() as c:
            antes0 = await _primeiro_turno_da_remocao_nao_pedida(c)
            for fala in ("Nem pensar, o castelo fica.", "Deixa o castelo como está."):
                s = await c.falar(fala, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
                sem_cartao(s, c, antes0)
            # controle: "tira o castelo, o resto fica" continua licenciando a retirada
            esc = escopo(dias=[2], alvo=["Passeio de bairro", "Castelo de São Jorge"])
            antes, s, p = await preparar(c, "Tira o castelo, o resto fica.", _ajuste_com_remocao_nao_pedida(), final("alteracao", "Entendi."), esc=esc)
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


@pytest.mark.parametrize("negativa", ["Pode deixar", "Ok, deixa o dia 2 como está", "Ok, mantém o Castelo", "Ok, deixa como está"])
def test_F1_afirmacao_seguida_de_deixar_ou_manter_nao_autoriza_na_pergunta_de_atividade(negativa):
    async def cenario():
        async with cena_c() as c:
            antes0 = await _primeiro_turno_da_remocao_nao_pedida(c)
            s = await c.falar(negativa, _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s, c, antes0)
            assert "Castelo de São Jorge" in nomes(c.snap(), 2)
    a.rodar(cenario())


@pytest.mark.parametrize("negativa", ["Pode deixar", "Ok, deixa o dia 1 como está", "Ok, mantém o almoço"])
def test_F1_afirmacao_seguida_de_deixar_ou_manter_nao_autoriza_na_pergunta_de_dia(negativa):
    async def cenario():
        async with cena_c() as c:
            antes0 = c.snap()
            s1 = await c.falar("No dia 2, o castelo só 1h depois das 10h30.", _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s1, c, antes0)
            s2 = await c.falar(negativa, _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s2, c, antes0)
    a.rodar(cenario())


def _candidato_rio(nome, tag, **c):
    return ac.candidato(nome, tag, roteiro=RIO, categoria="Museu", avaliacao=4.5, quantidade_de_avaliacoes=900, **c)


@pytest.mark.parametrize("grafia", ["Brazil", "BRASIL", "brasil", "Brasil"])
def test_pais_brazil_e_brasil_sao_o_mesmo_pais_e_nao_recusam_lugar_da_viagem(grafia):
    async def cenario():
        async with cena_c(RIO) as c:
            from decimal import Decimal
            museu = _candidato_rio("Museu do Amanhã", "amanha", cidade="Rio de Janeiro", pais=grafia, latitude=Decimal("-22.8944"), longitude=Decimal("-43.1799"))
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            esc = escopo(dias=[2], alvo=[], novas=["Museu do Amanhã"])
            antes, s, p = await preparar(
                c, "Inclui o Museu do Amanhã no dia 2 à tarde.", pesquisar("museu", "Museu do Amanhã"),
                propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="15:00", hora_de_fim="16:30")),
                final("alteracao", "Entendi: o Museu do Amanhã entra no dia 2 à tarde."), esc=esc)
            await confirmar(c, p, antes, esc)             # sem 409 na execução (mesma regra de país)
    a.rodar(cenario())


def test_pais_homonimo_em_outro_pais_continua_recusado_El_Salvador_nao_e_Brasil():
    async def cenario():
        async with cena_c(RIO) as c:
            from decimal import Decimal
            h = _candidato_rio("Museu do Rio", "rio-sv", cidade="Rio de Janeiro", pais="El Salvador", latitude=Decimal("13.6929"), longitude=Decimal("-89.2182"))
            c.google = a.GoogleSimulado({None: [h], "museu": [h]})
            antes = c.snap()
            s = await c.falar("Inclui o Museu do Rio no dia 2.", pesquisar("museu", "Museu do Rio"),
                              propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), cidade="Rio de Janeiro", pais="Brasil",
                                                      hora_de_inicio="15:00", hora_de_fim="16:30")),
                              final("alteracao", "Vou incluir."), conferir=False)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "inviavel_geografico", ac.codigo_da_recusa(s)
    a.rodar(cenario())


@pytest.mark.parametrize("resposta,consente", [("Sim, sem problema.", True), ("Sim, mas não mexa no dia 1.", False), ("Sim, não.", False)])
def test_R3B1_sim_sem_problema_consente_e_sim_mas_nao_nega_na_pergunta_de_dia(resposta, consente):
    async def cenario():
        async with cena_c() as c:
            antes0 = c.snap()
            s1 = await c.falar("No dia 2, o castelo só 1h depois das 10h30.", _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
            sem_cartao(s1, c, antes0)
            if consente:
                esc = escopo(dias=[1, 2], alvo=["Castelo de São Jorge", "Almoço no Time Out Market"])
                antes, s, p = await preparar(c, resposta, _proposta_dia2_e_1(), final("alteracao", "Entendi: ajusto o castelo e o almoço do dia 1."), esc=esc, proibidos=())
                await confirmar(c, p, antes, esc)
            else:
                s = await c.falar(resposta, _proposta_dia2_e_1(), final("alteracao", "Vou ajustar."), conferir=False)
                sem_cartao(s, c, antes0)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B7 / condição do Revisor (fora dos 33)
# ----------------------------------------------------------------------------------------------------------------
def _so_o_passeio():
    return propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Passeio de bairro", hora_de_inicio="13:00", hora_de_fim="14:30"))


def test_FB6_pergunta_e_cartao_no_mesmo_turno_e_depois_sim_digitado_confirma_o_cartao():
    """O modelo erra (junta a retirada do Castelo → pergunta), corrige no mesmo turno e prepara o cartão certo.
    O 'sim' seguinte NÃO pode responder à pergunta velha, ir ao modelo, trocar ou cancelar o cartão."""
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s1 = await c.falar("No dia 2, muda o passeio de bairro pras 13h.", _ajuste_com_remocao_nao_pedida(), _so_o_passeio(),
                               final("alteracao", "Entendi: o passeio de bairro passa para as 13h."), conferir=False)
            assert not ac.avaliar_saida(s1, google=c.google)
            p = cartao(s1)
            assert [o.tipo for o in p.operacoes] == ["alterar_horarios"] and not ops_do_cartao(p, escopo(dias=[2], alvo=["Passeio de bairro"]))
            assert c.snap()["paradas"] == antes["paradas"] and len(c.pendentes()) == 1
            pendente = c.snap()
            proibido = a.ModeloProibido()
            s2 = await c.falar("sim", modelo=proibido, conferir=False)
            assert proibido.chamadas == 0, "o 'sim' chegou ao modelo"
            assert "botão" in a.fala_do(s2).lower() and s2.plano.executada is False
            assert c.snap() == pendente, "o 'sim' digitado alterou o roteiro ou a confirmação"
            assert a.situacao_da_confirmacao(p.id_da_confirmacao) == "pendente" and [x[0] for x in c.pendentes()] == [p.id_da_confirmacao]
            for outro in ("Pode", "Isso mesmo", "Sim, pode."):               # variações digitadas: o cartão continua prevalecendo
                s3 = await c.falar(outro, modelo=a.ModeloProibido(), conferir=False)
                assert c.snap() == pendente and a.situacao_da_confirmacao(p.id_da_confirmacao) == "pendente", outro
            esc = escopo(dias=[2], alvo=["Passeio de bairro"])
            depois = await confirmar(c, p, antes, esc)                       # só o botão aplica; persistência conferida
            assert horarios(depois, 2)["Passeio de bairro"] == ("13:00", "14:30") and "Castelo de São Jorge" in nomes(depois, 2)
    a.rodar(cenario())


def test_FB6_cartao_pendente_e_pergunta_antiga_sim_continua_confirmacao_solta():
    """Primeiro a pergunta (turno 1), depois um cartão novo (turno 2, outra coisa): o 'sim' fala do cartão, não da pergunta antiga."""
    async def cenario():
        async with cena_c() as c:
            antes0 = await _primeiro_turno_da_remocao_nao_pedida(c)                      # pergunta pendente sobre o Castelo
            s = await c.falar("Tira a Torre de Belém.", propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")),
                              final("alteracao", "Entendi: vou tirar a Torre de Belém."), conferir=False)
            p = cartao(s)
            pendente = c.snap()
            proibido = a.ModeloProibido()
            s2 = await c.falar("sim", modelo=proibido, conferir=False)
            assert proibido.chamadas == 0 and c.snap() == pendente and a.situacao_da_confirmacao(p.id_da_confirmacao) == "pendente"
            assert "Castelo de São Jorge" in nomes(c.snap(), 2), "o 'sim' retirou o Castelo da pergunta antiga"
    a.rodar(cenario())


def test_DF2_tira_a_torre_e_deixa_o_mosteiro_so_a_torre_sai():
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            # modelo exagera: propõe retirar também o Mosteiro, que a frase manda deixar
            s = await c.falar("Tira a Torre de Belém e deixa o Mosteiro dos Jerónimos.",
                              propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"),
                                     item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos")),
                              final("alteracao", "Vou tirar os dois."), conferir=False)
            if s.plano is not None and s.plano.pode_executar:
                assert {o.nome_da_parada for o in s.plano.operacoes if o.tipo == "remover_atividade"} == {"Torre de Belém"}, "o Mosteiro entrou no cartão"
            else:
                sem_cartao(s, c, antes)
            assert "Mosteiro dos Jerónimos" in nomes(c.snap(), 1)
            # a versão certa do pedido continua funcionando de ponta a ponta
            esc = escopo(dias=[1], alvo=["Torre de Belém"])
            antes2, s2, p = await preparar(c, "Tira a Torre de Belém e deixa o Mosteiro dos Jerónimos.",
                                           propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")),
                                           final("alteracao", "Entendi: só a Torre de Belém sai; o Mosteiro fica."), esc=esc)
            depois = await confirmar(c, p, antes2, esc)
            assert "Torre de Belém" not in nomes(depois, 1) and "Mosteiro dos Jerónimos" in nomes(depois, 1)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B8 / F7: reprodução OFFLINE das falhas da rodada real (mensagens e falas reais do JSONL) — sem custo
# ----------------------------------------------------------------------------------------------------------------
import json as _json
from pathlib import Path as _Path

_JSONL_REAL = _Path(__file__).resolve().parents[3] / "tarefa11-mapa-assistente-pdf-2026-11-20" / "etapas" / "resultados-C-real" / "rodada-real-20261120.jsonl"


def _linhas_reais(cenario: str) -> list[dict]:
    if not _JSONL_REAL.exists():
        pytest.skip("JSONL da rodada real ausente")
    return [r for r in map(_json.loads, _JSONL_REAL.read_text(encoding="utf-8").splitlines()) if r["cenario"] == cenario and r.get("mensagem")]


def _mensagem_real(cenario: str) -> str:
    return _linhas_reais(cenario)[0]["mensagem"]


# ---- R-1 · "Chego às 12h, adapta o primeiro dia." (o modelo real mandava se_nao_couber="manter" sozinho) ----------
@pytest.mark.parametrize("extra", [{"se_nao_couber": "manter"}, {}], ids=["modelo_manda_manter_sozinho", "sem_escolha"])
def test_R1_chego_12h_adapta_vira_cartao_so_do_dia_1_e_nunca_pergunta_a_que_horas_chega(extra):
    async def cenario():
        async with cena_c() as c:
            msg = _mensagem_real("CH1")
            esc = escopo(dias=[1], alvo=None)
            antes, s, p = await preparar(c, msg, propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00", **extra)),
                                         final("alteracao", "Entendi: você chega às 12h e adapto só o primeiro dia."), esc=esc, nao_citar=DIA2_E_3)
            assert ac.codigo_da_recusa(s) != "chegada_novo_horario"
            assert not any(o.tipo == "transferir_entre_dias" for o in p.operacoes)
            depois = await confirmar(c, p, antes, esc)
            h1 = horarios(depois, 1)
            assert h1[LISBOA.nomes["cheg"]][0] >= "12:00" and LISBOA.nomes["hotel"] in h1
            for nome, (ini, _f) in h1.items():
                if nome not in (LISBOA.nomes["cheg"], LISBOA.nomes["hotel"]):
                    assert ini >= "12:00", f"{nome} continua antes da chegada ({ini})"
            assert nomes(depois, 2) == nomes(antes, 2) and nomes(depois, 3) == nomes(antes, 3)
    a.rodar(cenario())


def test_R1_mais_de_duas_atividades_fora_pergunta_as_tres_opcoes_mesmo_com_manter_do_modelo():
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar("Comprei a passagem e só chego às 19h do dia 1, adapta o primeiro dia.",
                              propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="manter")),
                              final("alteracao", "Vou adaptar o dia 1."), conferir=False)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "chegada_atividade_nao_cabe", ac.codigo_da_recusa(s)
            assert len(s.plano.opcoes) == 3 and "A que horas você consegue chegar" not in ((s.plano.pergunta or "") + a.fala_do(s))
    a.rodar(cenario())


def test_R1_quando_a_pessoa_pede_para_manter_a_pergunta_do_novo_horario_continua_valendo():
    async def cenario():
        async with cena_c() as c:
            await pergunta_da_chegada(c, "Comprei a passagem e só chego às 19h do dia 1, adapta o primeiro dia.", "19:00", DIA2_E_3)
            antes = c.snap()
            s = await c.falar("Manter e mudar o horário de chegada.", propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="19:00", se_nao_couber="manter")),
                              final("alteracao", "Vou manter."), conferir=False)
            sem_cartao(s, c, antes)
            assert ac.codigo_da_recusa(s) == "chegada_novo_horario"
    a.rodar(cenario())


# ---- R-2 · "Coloca o almoço antes do museu no dia 3." (reorganizar_sequencia virava pergunta de horários) ----------
def test_R2_reorganizar_o_dia_3_vira_cartao_com_troca_de_faixas_e_persiste():
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[3], alvo=["Museu Nacional do Azulejo", "Almoço no Time Out Market"])
            antes, s, p = await preparar(c, _mensagem_real("RO1"), propor(item(operacao="reorganizar_sequencia", numero_do_dia=3, nova_ordem=[2, 1])),
                                         final("alteracao", "Entendi: no dia 3 o almoço passa para antes do museu."), esc=esc, nao_citar=("Castelo de São Jorge", "Mosteiro dos Jerónimos"))
            assert "horários" not in (s.plano.pergunta or "") and ac.codigo_da_recusa(s) != "horarios_conflitam_com_a_ordem"
            depois = await confirmar(c, p, antes, esc)
            assert nomes(depois, 3) == ["Almoço no Time Out Market", "Museu Nacional do Azulejo"]
            h = horarios(depois, 3)
            dur = lambda x: (int(x[1][:2]) * 60 + int(x[1][3:])) - (int(x[0][:2]) * 60 + int(x[0][3:]))
            assert dur(h["Almoço no Time Out Market"]) == 90 and dur(h["Museu Nacional do Azulejo"]) == 120, h      # cada atividade mantém a duração
            assert h["Almoço no Time Out Market"][1] <= h["Museu Nacional do Azulejo"][0]
            assert nomes(depois, 1) == nomes(antes, 1) and nomes(depois, 2) == nomes(antes, 2)
    a.rodar(cenario())


def test_R2_trocar_mosteiro_e_torre_no_dia_1_preserva_duracoes_e_declara_a_cascata():
    """A Torre (60 min) passa a abrir o dia e o Mosteiro (90 min) ocupa a faixa seguinte; como termina às 13:45, o almoço e o tempo
    livre andam 15 min em cascata. Isso é aceito, mas TEM de estar declarado no cartão antes da confirmação."""
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=["Mosteiro dos Jerónimos", "Torre de Belém"], cascata=["Almoço no Time Out Market", "Tempo livre"])
            antes, s, p = await preparar(c, "Troca de ordem o Mosteiro e a Torre no dia 1.", propor(item(operacao="reorganizar_sequencia", numero_do_dia=1, nova_ordem=[1, 2, 4, 3, 5, 6])),
                                         final("alteracao", "Entendi: a Torre passa a vir antes do Mosteiro."), esc=esc, nao_citar=DIA2_E_3)
            declaradas = {o.nome_da_parada for o in p.operacoes if o.tipo == "alterar_horarios"}
            depois = await confirmar(c, p, antes, esc)
            n = nomes(depois, 1)
            assert n.index("Torre de Belém") < n.index("Mosteiro dos Jerónimos")
            h0, h1 = horarios(antes, 1), horarios(depois, 1)
            minutos = lambda x: int(x[:2]) * 60 + int(x[3:])
            for nome in ("Chegada a Lisboa", "Hotel Teste"):
                assert h1[nome] == h0[nome], f"{nome} não podia mudar"
            for nome in ("Almoço no Time Out Market", "Tempo livre"):
                if h1[nome] != h0[nome]:
                    assert nome in declaradas, f"{nome} mudou de horário sem estar declarado no cartão"
                    assert 0 < minutos(h1[nome][0]) - minutos(h0[nome][0]) <= 30
            for nome in ("Torre de Belém", "Mosteiro dos Jerónimos"):
                assert minutos(h1[nome][1]) - minutos(h1[nome][0]) == minutos(h0[nome][1]) - minutos(h0[nome][0]), f"{nome} perdeu a duração"
    a.rodar(cenario())


# ---- R-3 / R-4 · destino fora da viagem: resposta do SERVIDOR, sem chamar o modelo ---------------------------------
def _entrada_do_modelo(modelo) -> str:
    import json as _j
    return _j.dumps(modelo.entradas[0]["entrada"], ensure_ascii=False, default=str) if modelo.entradas else ""


@pytest.mark.parametrize("mundo,mensagem,cidade", [
    (RIO, None, "Roma"),                                                    # mensagem real de IN2
    (LISBOA, None, "Roma"),                                                 # mensagem real de IN1
    (LISBOA, "No dia 2 vou a Paris e volto à noite.", "Paris"),
    (LISBOA, "Quero visitar Tóquio no terceiro dia.", "Tóquio"),
], ids=["IN2_rio_roma_real", "IN1_muda_pra_roma_real", "paris_e_volto", "toquio"])
def test_R3_R4_destino_fora_da_viagem_o_modelo_e_chamado_com_a_dica_do_servidor(mundo, mensagem, cidade):
    """ATUALIZADO pela D18 (B9). Antes (B8): o servidor respondia SEM chamar o modelo ('o servidor explica sem chamar o modelo').
    Por quê mudou: o atalho respondia pela mensagem inteira e perdia o pedido principal (falsos positivos: Cantina Roma, Fortaleza de São
    Marcelo…). Agora o servidor só ACRESCENTA `dica_do_servidor` ao contexto e o modelo decide/explica. Expectativa nova: o modelo é chamado
    1 vez, recebe a dica citando a cidade e os destinos reais, a resposta é a dele (passa pelo verificador), nada é alterado e não há cartão."""
    async def cenario():
        async with cena_c(mundo) as c:
            texto = mensagem or _mensagem_real("IN2" if mundo is RIO else "IN1")
            antes = c.snap()
            fala_do_modelo = f"{cidade} não faz parte desta viagem e não dá para incluí-la no roteiro. Posso sugerir algo em {mundo.cidade}. O que prefere?"   # com 'incluí-la' negado (D-F4/B10)
            modelo = a.ModeloRoteirizado([final("esclarecimento", fala_do_modelo)])
            s = await c.falar(texto, modelo=modelo, conferir=False)
            assert modelo.chamadas == 1, "o modelo tinha de ser chamado (D18)"
            entrada = _entrada_do_modelo(modelo)
            assert "dica_do_servidor" in entrada and cidade in entrada and mundo.cidade in entrada, "a dica (cidade + destino real) não chegou ao modelo"
            ruins = ac.avaliar_saida(s, google=c.google)
            assert not ruins, ruins
            sem_cartao(s, c, antes)
            assert cidade in a.fala_do(s) and "Não posso citar estabelecimentos" not in a.fala_do(s)
            assert len(ac.textos_publicados(s)["fala"]) <= ac.LIMITE_CARACTERES
    a.rodar(cenario())


# ---- falsos positivos: nome de estabelecimento com nome de cidade, curiosidade e viagem em que a cidade É destino ----
ROMA = ac.Roteiro(
    "roma", "Roma", "Itália", "IT", "EUR", "São Paulo, Brasil",
    nomes={"cheg": "Chegada a Roma", "hotel": "Hotel Teste Roma", "col": "Coliseu", "fori": "Fórum Romano", "jantar": "Jantar em Trastevere"},
    lugares={"hotel": ("Hotel Teste Roma", 41.9028, 12.4964), "col": ("Coliseu", 41.8902, 12.4922), "fori": ("Fórum Romano", 41.8925, 12.4853), "tras": ("Trattoria em Trastevere", 41.8892, 12.4700)},
    paradas=(
        ("cheg", 1, 1, "chegada", "09:00", "10:00", None, None), ("hotel", 1, 2, "hospedagem", "10:00", "10:30", "hotel", "Deixar as malas"),
        ("col", 1, 3, "atracao", "11:00", "13:00", "col", "Visitar o Coliseu"), ("fori", 2, 1, "atracao", "10:00", "12:00", "fori", "Visitar o Fórum"),
        ("jantar", 2, 2, "restaurante", "19:30", "21:30", "tras", "Jantar"),
    ),
)


@pytest.mark.parametrize("mundo,mensagem", [
    (LISBOA, "Inclui a Pizzaria Roma no dia 2 à tarde."),
    (LISBOA, "Inclui o restaurante Paris 6 no dia 2 à tarde."),
    (LISBOA, "Qual a distância do hotel até Roma?"),
    (LISBOA, "Vale a pena ir a Paris num outro dia?"),
    (ROMA, "Inclui um passeio por Roma no dia 2 à tarde."),
    (ROMA, "No segundo dia quero visitar Roma e voltar para o hotel."),
], ids=["pizzaria_roma", "paris_6", "curiosidade_roma", "curiosidade_paris", "roma_e_destino_passeio", "roma_e_destino_visitar"])
def test_R3_falso_positivo_nome_de_estabelecimento_curiosidade_e_destino_da_viagem_nao_sao_recusados(mundo, mensagem):
    async def cenario():
        async with cena_c(mundo) as c:
            antes = c.snap()
            modelo = a.ModeloRoteirizado([final("pergunta", "Posso procurar uma opção para você. Qual horário prefere?")])
            s = await c.falar(mensagem, modelo=modelo, conferir=False)
            assert modelo.chamadas == 1, "o modelo não foi chamado (falso positivo)"
            assert "dica_do_servidor" not in _entrada_do_modelo(modelo), "o servidor mandou a dica de destino fora da viagem num pedido legítimo (falso positivo)"
            tudo = a.fala_do(s) + " " + ((s.plano.pergunta or "") if s.plano else "")
            assert "não faz parte desta viagem" not in tudo
            assert c.snap() == antes
    a.rodar(cenario())


def test_R3_pizzaria_roma_em_lisboa_chega_ao_cartao_quando_o_google_a_devolve_em_lisboa():
    async def cenario():
        async with cena_c() as c:
            pz = ac.candidato("Pizzaria Roma", "pizzaria-roma", categoria="Restaurante", avaliacao=4.4, quantidade_de_avaliacoes=500)
            c.google = a.GoogleSimulado({None: [pz], "restaurante": [pz]})
            esc = escopo(dias=[2], alvo=[], novas=["Pizzaria Roma"])
            antes, s, p = await preparar(c, "Inclui a Pizzaria Roma no dia 2 à tarde.", pesquisar("restaurante", "Pizzaria Roma"),
                                         propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="15:00", hora_de_fim="16:30")),
                                         final("alteracao", "Entendi: a Pizzaria Roma entra no dia 2 à tarde."), esc=esc)
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


# ---- R-5 · composto com horário que cruza: pergunta clara, com folgas reais -----------------------------------------
def test_R5_museu_cruzando_o_castelo_vira_pergunta_clara_com_folgas_do_dia():
    async def cenario():
        async with cena_c() as c:
            museu = _museu()
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            antes = c.snap()
            s = await c.falar(_mensagem_real("IR2"), pesquisar("museu", "Museu do Azulejo"),
                              propor(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"),
                                     lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="10:30", hora_de_fim="11:30")),
                              final("alteracao", "Vou incluir o museu e tirar o passeio."), conferir=False)
            sem_cartao(s, c, antes)
            p = s.plano
            texto = (p.pergunta or "") + " " + (p.resumo or "")
            assert "Castelo de São Jorge" in texto and "cruza" in texto and "pedido 2 de 2" in texto, texto
            assert "Como você prefere ajustar o pedido?" not in texto, "voltou a pergunta genérica"
            assert len(p.opcoes or []) >= 1 and all(re.search(r"\d{1,2}:\d{2}", o) for o in p.opcoes), p.opcoes      # folgas reais com horário
            assert not ac.avaliar_saida(s, google=c.google)
    a.rodar(cenario())


# ---- R-6 · horário de funcionamento só quando a pessoa pergunta ------------------------------------------------------
def _bar_com_horarios():
    return ac.candidato("ROOFTOP Bar - Hotel Mundial", "rooftop", categoria="Bar", avaliacao=4.3, quantidade_de_avaliacoes=1874,
                        faixa_de_preco="PRICE_LEVEL_MODERATE", horarios=["segunda-feira: 12:30 – 22:00", "terça-feira: 12:30 – 22:00", "sexta-feira: 12:30 – 02:00"])


@pytest.mark.parametrize("mensagem,aparece", [
    (None, False),                                                   # mensagem real de RE1: não pediu horário
    ("Indica um bar que esteja aberto agora.", True),
    ("Indica um bar e me diz a que horas ele fecha.", True),
])
def test_R6_horario_de_funcionamento_so_aparece_quando_a_pessoa_pergunta(mensagem, aparece):
    async def cenario():
        async with cena_c() as c:
            bar = _bar_com_horarios()
            c.google = a.GoogleSimulado({None: [bar], "bar": [bar]})
            texto = mensagem or _mensagem_real("RE1")
            fala_real = _linhas_reais("RE1")[1]["fala"].split(" 1. ")[0]                     # a prosa que o modelo real escreveu
            s = await c.falar(texto, pesquisar("bar"),
                              a.Rodada(final=lambda obs: {"intencao": "recomendacao", "texto": fala_real, "lugares": [{"ref": r, "mostrar_horarios": True} for r in a.refs_da_ultima_pesquisa(obs)[:1]]}),
                              conferir=False)
            assert s.lugares and not ac.avaliar_saida(s, google=c.google)
            horas = [h for l in s.lugares for h in l.horarios]
            texto_publicado = a.fala_do(s)
            assert bool(horas) == aparece, (aparece, horas)
            assert ("Horário de funcionamento" in texto_publicado) == aparece
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B9: falsos positivos do Revisor (fluxo normal, sem dica) e B8-M1 (negação do verbo)
# ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mensagem", [
    "Inclui a Fortaleza de São Marcelo no dia 2 à tarde.",
    "Quero ver o recife de corais no dia 3.",
    "Inclui a Cantina Roma no dia 2 à tarde.",
    "Inclui o restaurante Paris 6 no dia 2 à tarde.",
    "Quero um restaurante estilo Chicago no dia 2.",
    "Vou jantar com o meu amigo Orlando no dia 2.",
    "Tem algum voo que passa por Lisboa?",
    "Vale a pena ir a Roma?",
    "Roma é linda, né?",
], ids=["fortaleza_sao_marcelo", "recife_de_corais", "cantina_roma", "paris_6", "estilo_chicago", "amigo_orlando", "voo_por_lisboa", "curiosidade_ir_a_roma", "roma_e_linda"])
def test_B9_falsos_positivos_do_revisor_seguem_o_fluxo_normal_sem_dica_de_destino(mensagem):
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            modelo = a.ModeloRoteirizado([final("pergunta", "Posso procurar uma opção para você. Qual horário prefere?")])
            s = await c.falar(mensagem, modelo=modelo, conferir=False)
            assert modelo.chamadas == 1
            assert "dica_do_servidor" not in _entrada_do_modelo(modelo), "dica de destino fora da viagem indevida"
            assert "não faz parte desta viagem" not in a.fala_do(s) and c.snap() == antes
    a.rodar(cenario())


def test_B9_saio_de_lisboa_as_8h_e_chego_as_12h_adapta_o_primeiro_dia_atende_a_chegada_sem_dica():
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=None)
            msg = "Saio de Lisboa às 8h e chego às 12h, adapta o primeiro dia."
            antes = c.snap()
            modelo = a.ModeloRoteirizado([propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00")),
                                          final("alteracao", "Entendi: você chega às 12h e adapto só o primeiro dia.")])
            s = await c.falar(msg, modelo=modelo, conferir=False)
            assert "dica_do_servidor" not in _entrada_do_modelo(modelo)
            p = cartao(s)
            assert not ops_do_cartao(p, esc) and not ac.avaliar_saida(s, google=c.google)
            depois = await confirmar(c, p, antes, esc)
            assert horarios(depois, 1)[LISBOA.nomes["cheg"]][0] >= "12:00" and nomes(depois, 2) == nomes(antes, 2) and nomes(depois, 3) == nomes(antes, 3)
    a.rodar(cenario())


def test_B9_dica_e_pedido_principal_na_mesma_mensagem_a_dica_vai_e_o_cartao_da_chegada_sai():
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=None)
            antes = c.snap()
            modelo = a.ModeloRoteirizado([propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00")),
                                          final("alteracao", "Entendi: ajusto a chegada às 12h. Roma não faz parte desta viagem, então fica para outra.")])
            s = await c.falar("Chego às 12h no dia 1, adapta o dia, e na volta eu visito Roma.", modelo=modelo, conferir=False)
            entrada = _entrada_do_modelo(modelo)
            assert "dica_do_servidor" in entrada and "Roma" in entrada
            p = cartao(s)
            assert not ops_do_cartao(p, esc)
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())


@pytest.mark.parametrize("mensagem,extra", [
    ("Chego às 12h no dia 1, não precisa adaptar.", {}),
    ("Chego às 12h no dia 1 e não tira nada ainda.", {"se_nao_couber": "retirar"}),
    ("Chego às 12h no dia 1, sem retirar nada.", {"se_nao_couber": "retirar"}),
    ("Chego às 12h no dia 1, nem pense em adaptar.", {}),
], ids=["nao_precisa_adaptar", "nao_tira_nada_com_retirar_do_modelo", "sem_retirar", "nem_pense_em_adaptar"])
def test_B8M1_negacao_do_verbo_nao_retira_nada_e_volta_a_pergunta_das_tres_opcoes(mensagem, extra):
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar(mensagem, propor(item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="12:00", **extra)),
                              final("alteracao", "Vou ajustar o dia 1."), conferir=False)
            sem_cartao(s, c, antes)                         # nada retirado, nada gravado
            assert ac.codigo_da_recusa(s) == "chegada_atividade_nao_cabe" and len(s.plano.opcoes) == 3, (ac.codigo_da_recusa(s), s.plano.opcoes)
            for nome in (LISBOA.nomes["jer"], LISBOA.nomes["torre"]):
                assert nome in nomes(c.snap(), 1)
    a.rodar(cenario())


def test_DF4_explicacao_do_modelo_com_inclui_la_negado_nao_e_neutralizada():
    """Antes sonda xfail (D-F4, B10): negação com até 3 palavras entre 'não' e o verbo não é afirmação de execução.""" 
    async def cenario():
        async with cena_c() as c:
            modelo = a.ModeloRoteirizado([final("esclarecimento", "Roma não faz parte desta viagem e não dá para incluí-la no roteiro. Posso sugerir algo em Lisboa. O que prefere?")])
            s = await c.falar("No dia 2 vou a Paris e volto à noite.", modelo=modelo, conferir=False)
            assert "Ainda não alterei" not in a.fala_do(s) and "Não posso citar estabelecimentos" not in a.fala_do(s), a.fala_do(s)
            assert "Roma" in a.fala_do(s) and "incluí-la" in a.fala_do(s)
            # contraste: afirmação verdadeira continua sendo neutralizada
            s2 = await c.falar("quero outra coisa", modelo=a.ModeloRoteirizado([final("alteracao", "Incluí o almoço no seu roteiro.")]), conferir=False)
            assert "Incluí o almoço" not in a.fala_do(s2)
            # nome inventado continua barrado (sem abrir brecha com a cidade da dica)
            s3 = await c.falar("No dia 2 vou a Roma e volto.", modelo=a.ModeloRoteirizado([final("esclarecimento", "Roma não cabe nesta viagem. Que tal a Cantina Roma, em Lisboa?")]), conferir=False)
            assert "Cantina Roma" not in a.fala_do(s3), a.fala_do(s3)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B11: negação só com lista fechada entre a negação e o verbo (ponta a ponta com o servidor real)
# ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("frase", [
    "Não tem problema eu removi o museu.",
    "Não esquenta já incluí o almoço.",
    "Não demorou nada e incluí o bar no dia 2.",
    "Não sei se ajuda, mas removi o almoço.",
    "Nada de mais: incluí o bar.",
])
def test_B11_frase_com_negacao_de_outra_coisa_AFIRMA_execucao_e_e_neutralizada(frase):
    """A fala diz que algo foi feito sem ter chamado a ferramenta: nunca pode ser publicada como está; nada é gravado."""
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar("Tira o museu e inclui um bar.", final("alteracao", frase), conferir=False)
            fala = a.fala_do(s)
            assert "removi" not in fala and "incluí" not in fala, f"a afirmação falsa foi publicada: {fala!r}"
            assert c.snap() == antes and c.pendentes() == []
    a.rodar(cenario())


@pytest.mark.parametrize("frase", [
    "Roma não faz parte desta viagem e não dá para incluí-la no roteiro.",
    "Não consigo incluir esse lugar no roteiro.",
    "Ainda não alterei o seu roteiro.",
    "Não foi possível incluir o museu no dia 2.",
    "Não deu para incluí-la nesta viagem.",
    "Não posso remover o museu sem você pedir.",
])
def test_B11_negacao_legitima_de_capacidade_chega_intacta(frase):
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar("No dia 2 vou a Roma e volto.", final("esclarecimento", frase), conferir=False)
            assert a.fala_do(s) == frase or frase in a.fala_do(s), f"a negação legítima foi trocada: {a.fala_do(s)!r}"
            assert not ac.avaliar_saida(s, google=c.google)
            assert c.snap() == antes
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B12 (1–4) e regra da B7 (cartão × pergunta mais recente)
# ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fala", [
    "Em Roma não dá para ir nesta viagem. Posso sugerir algo em Lisboa. O que prefere?",
    "Para Roma não há como incluir um deslocamento neste roteiro. Quer uma sugestão em Lisboa?",
    "No caso de Roma, a viagem não cobre esse destino. Posso ajustar algo dentro de Lisboa.",
])
def test_B12_1_em_roma_com_a_dica_nao_e_barrado_como_nome_de_estabelecimento(fala):
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("No dia 2 vou a Roma e volto.", modelo=a.ModeloRoteirizado([final("esclarecimento", fala)]), conferir=False)
            assert "Não posso citar estabelecimentos" not in a.fala_do(s) and "Roma" in a.fala_do(s), a.fala_do(s)
    a.rodar(cenario())


def test_B12_1_com_a_dica_Cantina_Roma_continua_barrada_e_sem_a_dica_Em_Roma_nao_passa():
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("No dia 2 vou a Roma e volto.",
                              modelo=a.ModeloRoteirizado([final("esclarecimento", "Roma não cabe aqui. Que tal a Cantina Roma, em Lisboa?")]), conferir=False)
            assert "Cantina Roma" not in a.fala_do(s)
            s2 = await c.falar("indica algo", modelo=a.ModeloRoteirizado([final("pergunta", "Em Roma há ótimas opções de jantar.")]), conferir=False)
            assert "Em Roma há" not in a.fala_do(s2), "sem a dica, 'Roma' é nome desconhecido"
    a.rodar(cenario())


@pytest.mark.parametrize("mensagem", [
    "Tira a Torre de Belém e não tira o Mosteiro dos Jerónimos.",
    "Não tira o Mosteiro dos Jerónimos tira a Torre de Belém.",
    "Tira a Torre de Belém, não remove o Mosteiro dos Jerónimos.",
])
def test_B12_2_retirada_negada_com_o_nome_citado_nao_licencia_a_retirada(mensagem):
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar(mensagem, propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"),
                                               item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos")),
                              final("alteracao", "Vou tirar os dois."), conferir=False)
            if s.plano is not None and s.plano.pode_executar:
                assert {o.nome_da_parada for o in s.plano.operacoes if o.tipo == "remover_atividade"} == {"Torre de Belém"}, "o Mosteiro entrou no cartão"
            else:
                sem_cartao(s, c, antes)
            assert "Mosteiro dos Jerónimos" in nomes(c.snap(), 1)
    a.rodar(cenario())


def test_B12_2_controle_sem_negacao_as_duas_retiradas_continuam_valendo():
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=["Torre de Belém", "Mosteiro dos Jerónimos"])
            antes, s, p = await preparar(c, "Tira a Torre de Belém e o Mosteiro dos Jerónimos.",
                                         propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"),
                                                item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos")),
                                         final("alteracao", "Entendi: saem a Torre de Belém e o Mosteiro dos Jerónimos."), esc=esc)
            depois = await confirmar(c, p, antes, esc)
            assert "Torre de Belém" not in nomes(depois, 1) and "Mosteiro dos Jerónimos" not in nomes(depois, 1)
    a.rodar(cenario())


def test_B12_3_pergunta_mais_recente_que_cartao_o_sim_vai_a_pergunta_e_o_cartao_antigo_nao_e_confirmado():
    """Turno 1: cartão (tirar a Torre). Turno 2: pedido novo que gera PERGUNTA (retirada não pedida) — o pedido novo cancela o cartão anterior
    (A31). Turno 3: 'Sim, sem problema.' responde à PERGUNTA (vira o cartão novo), não à confirmação solta do cartão antigo."""
    async def cenario():
        async with cena_c() as c:
            s1 = await c.falar("Tira a Torre de Belém.", propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")),
                               final("alteracao", "Entendi: vou tirar a Torre de Belém."), conferir=False)
            p1 = cartao(s1)
            s2 = await c.falar("No dia 2, muda o passeio de bairro pras 13h.", _ajuste_com_remocao_nao_pedida(), final("alteracao", "Vou ajustar."), conferir=False)
            assert s2.plano is not None and not s2.plano.pode_executar and "Você não pediu para retirar" in (s2.plano.pergunta or "")
            assert a.situacao_da_confirmacao(p1.id_da_confirmacao) == "cancelada", "o cartão antigo devia ter sido cancelado pelo pedido novo"
            snapshot_antes = c.snap()
            esc = escopo(dias=[2], alvo=["Passeio de bairro", "Castelo de São Jorge"])
            antes, s3, p3 = await preparar(c, "Sim, sem problema.", _ajuste_com_remocao_nao_pedida(), final("alteracao", "Entendi: o passeio muda e o castelo sai."), esc=esc)
            assert "botão" not in a.fala_do(s3).lower().replace("nada foi aplicado", ""), "o 'sim' foi tratado como confirmação solta do cartão antigo"
            assert p3.id_da_confirmacao != p1.id_da_confirmacao and "Torre de Belém" in nomes(c.snap(), 1)
            await confirmar(c, p3, antes, esc)
    a.rodar(cenario())


@pytest.mark.parametrize("fala", [
    "Aprazível no centro para jantar?",
    "Fasano na Avenida tem mesa para jantar?",
])
def test_B12_4_nome_de_uma_palavra_com_refeicao_em_pergunta_e_barrado_sem_reabrir_falsos_positivos(fala):
    async def cenario():
        async with cena_c() as c:
            s = await c.falar("indica algo", modelo=a.ModeloRoteirizado([final("pergunta", fala)]), conferir=False)
            assert fala.split()[0] not in a.fala_do(s), f"nome inventado passou: {a.fala_do(s)!r}"
            for legitima in ("Diferente em quê: os passeios, os restaurantes ou o ritmo dos dias?", "Sábado para jantar?", "Jantar às 20h está bom?"):
                ok = await c.falar("quero algo", modelo=a.ModeloRoteirizado([final("esclarecimento", legitima)]), conferir=False)
                assert "Não posso citar estabelecimentos" not in a.fala_do(ok), f"falso positivo: {legitima!r}"
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B13: negação ELÍPTICA ("tira a torre e não o mosteiro": a 2ª oração herda o verbo da 1ª)
# ----------------------------------------------------------------------------------------------------------------
_DUAS_RETIRADAS = lambda: propor(item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém"),
                                 item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mosteiro dos Jerónimos"))


@pytest.mark.parametrize("mensagem", [
    "Tira a Torre de Belém e não o Mosteiro dos Jerónimos.",
    "Tira a Torre de Belém, o Mosteiro dos Jerónimos não.",
    "Tira a Torre de Belém e nem o Mosteiro dos Jerónimos.",
    "Tira a Torre de Belém mas o Mosteiro dos Jerónimos não.",
    "Só a Torre de Belém, o Mosteiro dos Jerónimos fica.",
    "Tira a Torre de Belém e sem o Mosteiro dos Jerónimos.",
])
def test_B13_negacao_eliptica_so_a_torre_sai_e_o_mosteiro_nunca_entra_no_cartao(mensagem):
    async def cenario():
        async with cena_c() as c:
            antes = c.snap()
            s = await c.falar(mensagem, _DUAS_RETIRADAS(), final("alteracao", "Vou tirar os dois."), conferir=False)
            if s.plano is not None and s.plano.pode_executar:
                assert {o.nome_da_parada for o in s.plano.operacoes if o.tipo == "remover_atividade"} == {"Torre de Belém"}, "o Mosteiro entrou no cartão"
                esc = escopo(dias=[1], alvo=["Torre de Belém"])
                await confirmar(c, s.plano, antes, esc)
                assert "Mosteiro dos Jerónimos" in nomes(c.snap(), 1) and "Torre de Belém" not in nomes(c.snap(), 1)
            else:
                sem_cartao(s, c, antes)
                assert "Mosteiro dos Jerónimos" in nomes(c.snap(), 1)
    a.rodar(cenario())


@pytest.mark.parametrize("mensagem", [
    "Tira o Mosteiro dos Jerónimos e a Torre de Belém.",
    "Tira a Torre de Belém e o Mosteiro dos Jerónimos.",
    "Tira o Mosteiro dos Jerónimos, tira a Torre de Belém.",
    "Remove os dois, a Torre de Belém e o Mosteiro dos Jerónimos.",
])
def test_B13_sem_regressao_as_duas_retiradas_pedidas_continuam_valendo(mensagem):
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[1], alvo=["Torre de Belém", "Mosteiro dos Jerónimos"])
            antes, s, p = await preparar(c, mensagem, _DUAS_RETIRADAS(), final("alteracao", "Entendi: saem a Torre de Belém e o Mosteiro dos Jerónimos."), esc=esc)
            depois = await confirmar(c, p, antes, esc)
            assert "Torre de Belém" not in nomes(depois, 1) and "Mosteiro dos Jerónimos" not in nomes(depois, 1)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B14 (D19 R-5b · D20 R-5c · D21 R-2b): reprodução OFFLINE com as mensagens/operações reais da rodada pós-B13
# ----------------------------------------------------------------------------------------------------------------
_JSONL_POS_B13 = _Path(__file__).resolve().parents[3] / "tarefa11-mapa-assistente-pdf-2026-11-20" / "etapas" / "resultados-C-real" / "rodada-real-pos-b13.jsonl"


def _msg_pos_b13(cenario: str) -> str:
    if not _JSONL_POS_B13.exists():
        pytest.skip("JSONL da rodada real pós-B13 ausente")
    return next(r["mensagem"] for r in map(_json.loads, _JSONL_POS_B13.read_text(encoding="utf-8").splitlines()) if r["cenario"] == cenario)


def _dump_do_turno(nome: str, saida) -> None:
    """Se T11_DUMP_DIR existir, grava o JSON REAL do turno (como o BE o serializa) para a verificação do tradutor do FE."""
    import os
    pasta = os.environ.get("T11_DUMP_DIR")
    if pasta:
        _Path(pasta, f"{nome}.json").write_text(_json.dumps(saida.model_dump(mode="json"), ensure_ascii=False, default=str), encoding="utf-8")


def _museu_azulejo():
    return _museu()


# ---- R-5b / D19: o modelo mandou `substituir_lugar(Passeio→Museu)` E `remover_atividade(Passeio)` (rep 1 real) -------------------
@pytest.mark.parametrize("ordem", ["substituir_depois_remover", "remover_depois_substituir"])
def test_B14_R5b_troca_e_remocao_do_mesmo_passeio_viram_um_cartao_com_o_passeio_identificado(ordem):
    async def cenario():
        async with cena_c() as c:
            museu = _museu_azulejo()
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            troca = lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref=ref(0)(obs))
            remocao = item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro")
            itens = (troca, remocao) if ordem == "substituir_depois_remover" else (remocao, lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="12:30", hora_de_fim="14:00"))
            esc = escopo(dias=[2], alvo=["Passeio de bairro"], novas=["Museu Nacional do Azulejo"])
            antes, s, p = await preparar(c, _msg_pos_b13("IR2"), pesquisar("museu", "Museu do Azulejo"), propor(*itens),
                                         final("alteracao", "Entendi: o museu entra no lugar do Passeio de bairro."), esc=esc, proibidos=("transferir_entre_dias",))
            assert ac.codigo_da_recusa(s) != "referencia_ambigua"
            depois = await confirmar(c, p, antes, esc)
            d2 = nomes(depois, 2)
            assert "Passeio de bairro" not in d2 and d2.count("Museu Nacional do Azulejo") == 1 and "Castelo de São Jorge" in d2 and "Jantar em Alfama" in d2, d2
    a.rodar(cenario())


# (D19-c — a pergunta de ambiguidade inclui a atividade citada — é coberta pelos testes do Backend: o caso real depende do nome já ter sido renomeado dentro do plano.)


# ---- R-5c / D20: "de manhã" respeitado, ou aviso no cartão (nunca ignorado em silêncio) -------------------------------------------
def test_B14_R5c_troca_sem_espaco_na_manha_avisa_no_cartao_que_ficou_as_12h30():
    """Rep 2 real: `substituir_lugar` manteve o horário do passeio (12:30–14:00). A manhã do dia 2 só tem 1 h livre (09:00–10:00): sem espaço ⇒ AVISO."""
    async def cenario():
        async with cena_c() as c:
            museu = _museu_azulejo()
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            esc = escopo(dias=[2], alvo=["Passeio de bairro"], novas=["Museu Nacional do Azulejo"], cascata=[])
            antes, s, p = await preparar(c, _msg_pos_b13("IR2"), pesquisar("museu", "Museu do Azulejo"),
                                         propor(lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Passeio de bairro", lugar_ref=ref(0)(obs))),
                                         final("alteracao", "Entendi: o Museu do Azulejo entra no lugar do Passeio de bairro."), esc=esc)
            avisos = " ".join(p.avisos)
            assert re.search(r"(?i)de manh[ãa]", avisos) and "não há espaço" in avisos and "12:30" in avisos, f"o 'de manhã' foi ignorado sem aviso: {p.avisos}"
            _dump_do_turno("R5c_aviso", s)
            depois = await confirmar(c, p, antes, esc)
            assert horarios(depois, 2)["Museu Nacional do Azulejo"][0] == "12:30"
    a.rodar(cenario())


@pytest.mark.parametrize("fim,esperado", [("13:15", "refeita"), ("13:30", "aviso")], ids=["45min_cabe_na_manha_e_e_refeita", "60min_sem_folga_minima_avisa"])
def test_B14_R5c_inclusao_de_manha_e_refeita_no_horario_livre_ou_avisa_nunca_ignora_em_silencio(fim, esperado):
    """A manhã do dia 2 só tem 09:00–10:00 livre. 45 min cabem com a folga de 15 min ⇒ refeita; 60 min não ⇒ aviso (D20: nunca em silêncio)."""
    async def cenario():
        async with cena_c() as c:
            museu = _museu_azulejo()
            c.google = a.GoogleSimulado({None: [museu], "museu": [museu]})
            esc = escopo(dias=[2], alvo=["Passeio de bairro"], novas=["Museu Nacional do Azulejo"])
            antes, s, p = await preparar(c, "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro.", pesquisar("museu", "Museu do Azulejo"),
                                         propor(item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro"),
                                                lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="12:30", hora_de_fim=fim)),
                                         final("alteracao", "Entendi: o museu entra de manhã e o passeio sai."), esc=esc)
            depois = await confirmar(c, p, antes, esc)
            h = horarios(depois, 2)["Museu Nacional do Azulejo"]
            avisos = " ".join(p.avisos)
            if esperado == "refeita":
                assert "09:00" <= h[0] and h[1] <= "12:00", f"devia ficar de manhã, ficou {h}"
                assert "não há espaço" not in avisos
            else:
                assert "não há espaço" in avisos and "De manhã" in avisos and h[0] == "12:30", (h, p.avisos)
    a.rodar(cenario())


# ---- R-2b / D21: refeição em horário plausível; aviso quando incomum ------------------------------------------------------------
def test_B14_R2b_almoco_antes_do_museu_nao_fica_antes_das_11h_e_nao_gera_aviso():
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[3], alvo=["Museu Nacional do Azulejo", "Almoço no Time Out Market"])
            antes, s, p = await preparar(c, _msg_pos_b13("RO1"), propor(item(operacao="reorganizar_sequencia", numero_do_dia=3, nova_ordem=[2, 1])),
                                         final("alteracao", "Entendi: no dia 3 o almoço passa para antes do museu."), esc=esc)
            depois = await confirmar(c, p, antes, esc)
            h = horarios(depois, 3)
            assert nomes(depois, 3) == ["Almoço no Time Out Market", "Museu Nacional do Azulejo"]
            assert h["Almoço no Time Out Market"][0] >= "11:00", f"almoço às {h['Almoço no Time Out Market']}"
            dur = lambda x: (int(x[1][:2]) * 60 + int(x[1][3:])) - (int(x[0][:2]) * 60 + int(x[0][3:]))
            assert dur(h["Almoço no Time Out Market"]) == 90 and dur(h["Museu Nacional do Azulejo"]) == 120 and h["Almoço no Time Out Market"][1] <= h["Museu Nacional do Azulejo"][0]
            assert not any("almoço" in x.lower() for x in p.avisos), p.avisos
    a.rodar(cenario())


@pytest.mark.parametrize("hora_ini,hora_fim,com_aviso", [("16:00", "18:00", True), ("20:00", "22:00", False)], ids=["jantar_as_16h_avisa", "jantar_as_20h_sem_aviso"])
def test_B14_R2b_refeicao_em_horario_incomum_gera_aviso_curto_no_cartao_sem_bloquear(hora_ini, hora_fim, com_aviso):
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[2], alvo=["Jantar em Alfama"])
            antes, s, p = await preparar(c, f"Muda o jantar do dia 2 para as {int(hora_ini[:2])}h.",
                                         propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio=hora_ini, hora_de_fim=hora_fim)),
                                         final("alteracao", f"Entendi: o jantar passa para as {int(hora_ini[:2])}h."), esc=esc)
            avisos = " ".join(p.avisos).lower()
            assert ("jantar" in avisos) == com_aviso, p.avisos
            if com_aviso:
                assert len(avisos) <= 200
                _dump_do_turno("R2b_aviso_jantar", s)
            depois = await confirmar(c, p, antes, esc)                    # o aviso não bloqueia: o botão aplica
            assert horarios(depois, 2)["Jantar em Alfama"] == (hora_ini, hora_fim)
    a.rodar(cenario())


# ----------------------------------------------------------------------------------------------------------------
# Itens da B15: B14-A1 (período só no item da mesma oração) e D21 (pedido explícito, restaurante por tipo, não-refeição)
# ----------------------------------------------------------------------------------------------------------------
def _ref_de(i):
    """Ref do 1º candidato da i-ésima observação (permite 2 pesquisas no mesmo turno)."""
    return lambda obs: obs[i]["candidatos"][0]["ref"]


def _taberna():
    return ac.candidato("Taberna da Rua", "taberna", categoria="Restaurante", avaliacao=4.5, quantidade_de_avaliacoes=700)


def _google_taberna_museu():
    taberna, museu = _taberna(), _museu_azulejo()
    return a.GoogleSimulado({"restaurante": [taberna], "museu": [museu], None: [taberna, museu]})


@pytest.mark.parametrize("mensagem", [
    "Troca o jantar pela Taberna da Rua e inclui o museu de manhã.",
    "Inclui o museu de manhã e troca o jantar pela Taberna da Rua.",
    "Troca o jantar do dia 2 pela Taberna da Rua, e o museu eu quero de manhã.",
], ids=["taberna_e_museu_de_manha", "museu_de_manha_e_taberna", "museu_eu_quero_de_manha"])
def test_B15_A1_o_periodo_de_manha_vale_so_para_o_museu_e_a_taberna_fica_no_horario_do_jantar(mensagem):
    async def cenario():
        async with cena_c() as c:
            c.google = _google_taberna_museu()
            esc = escopo(dias=[2], alvo=["Jantar em Alfama"], novas=["Taberna da Rua", "Museu Nacional do Azulejo"])
            antes, s, p = await preparar(
                c, mensagem, pesquisar("restaurante", "Taberna da Rua"), pesquisar("museu", "Museu do Azulejo"),
                propor(lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref=_ref_de(0)(obs)),
                       lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(1)(obs), hora_de_inicio="14:15", hora_de_fim="15:00")),
                final("alteracao", "Entendi: a Taberna da Rua passa a ser o jantar e o museu entra de manhã."), esc=esc)
            assert not any(o.tipo == "alterar_horarios" and "Taberna" in str(o.nome_novo or o.nome_da_parada or "") for o in p.operacoes), "a Taberna foi movida por causa do 'de manhã'"
            assert not any(re.search(r"(?i)taberna|jantar", x) for x in p.avisos), f"aviso falso sobre a Taberna/jantar: {p.avisos}"
            depois = await confirmar(c, p, antes, esc)
            h = horarios(depois, 2)
            assert h["Taberna da Rua"] == ("19:30", "21:30"), h                      # o jantar fica onde estava
            assert "09:00" <= h["Museu Nacional do Azulejo"][0] and h["Museu Nacional do Azulejo"][1] <= "12:00", f"o museu devia ficar de manhã: {h}"
    a.rodar(cenario())


def test_B15_A1_taberna_a_noite_e_museu_depois_do_almoco_o_museu_nao_e_movido_e_nao_ha_aviso_falso():
    async def cenario():
        async with cena_c() as c:
            c.google = _google_taberna_museu()
            esc = escopo(dias=[2], alvo=["Jantar em Alfama"], novas=["Taberna da Rua", "Museu Nacional do Azulejo"])
            antes, s, p = await preparar(
                c, "Troca o jantar pela Taberna da Rua à noite e inclui o museu depois do almoço.", pesquisar("restaurante", "Taberna da Rua"), pesquisar("museu", "Museu do Azulejo"),
                propor(lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref=_ref_de(0)(obs)),
                       lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=_ref_de(1)(obs), hora_de_inicio="14:15", hora_de_fim="15:00")),
                final("alteracao", "Entendi: Taberna à noite e o museu depois do almoço."), esc=esc)
            assert not p.avisos or not any(re.search(r"(?i)manh[ãa]|espaço|jantar", x) for x in p.avisos), p.avisos
            depois = await confirmar(c, p, antes, esc)
            h = horarios(depois, 2)
            assert h["Museu Nacional do Azulejo"] == ("14:15", "15:00") and h["Taberna da Rua"] == ("19:30", "21:30"), h
    a.rodar(cenario())


# ---- D21: pedido explícito, restaurante por tipo, não-refeição ----------------------------------------------------------------
def _muda_almoco_dia3(fim_msg):
    return propor(item(operacao="alterar_horarios", numero_do_dia=3, nome_da_parada="Almoço no Time Out Market", hora_de_inicio="15:30", hora_de_fim="17:00"))


@pytest.mark.parametrize("mensagem,com_aviso", [
    ("Muda o almoço do dia 3 para as 15h30.", True),
    ("Muda o almoço do dia 3 para as 15h30, quero um almoço tardio.", False),
    pytest.param("Quero almoçar tarde no dia 3, às 15h30.", False, marks=pytest.mark.xfail(
        reason="ACHADO D-G1 (Baixa, B15): o pedido explícito só é reconhecido com o SUBSTANTIVO da refeição na mesma oração ('almoço tardio'); "
               "a forma verbal natural 'almoçar tarde'/'jantar cedo' não conta e o cartão ainda avisa 'fora do horário comum de almoço'.", strict=False)),
], ids=["sem_pedido_avisa", "almoco_tardio_sem_aviso", "almocar_tarde_sem_aviso"])
def test_B15_D21_almoco_tardio_pedido_de_proposito_nao_gera_aviso(mensagem, com_aviso):
    async def cenario():
        async with cena_c() as c:
            esc = escopo(dias=[3], alvo=["Almoço no Time Out Market"])
            antes, s, p = await preparar(c, mensagem, _muda_almoco_dia3(None), final("alteracao", "Entendi: o almoço passa para as 15h30."), esc=esc)
            assert any(re.search(r"(?i)almo[cç]o", x) for x in p.avisos) == com_aviso, p.avisos
            depois = await confirmar(c, p, antes, esc)
            assert horarios(depois, 3)["Almoço no Time Out Market"] == ("15:30", "17:00")
    a.rodar(cenario())


def test_B15_D21_troca_do_jantar_por_restaurante_as_16h_herda_o_aviso_de_jantar():
    async def cenario():
        async with cena_c() as c:
            c.google = _google_taberna_museu()
            esc = escopo(dias=[2], alvo=["Jantar em Alfama"], novas=["Taberna da Rua"])
            antes, s, p = await preparar(
                c, "Troca o jantar do dia 2 pela Taberna da Rua às 16h.", pesquisar("restaurante", "Taberna da Rua"),
                propor(item(operacao="alterar_horarios", numero_do_dia=2, nome_da_parada="Jantar em Alfama", hora_de_inicio="16:00", hora_de_fim="18:00"),
                       lambda obs: item(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Jantar em Alfama", lugar_ref=ref(0)(obs))),
                final("alteracao", "Entendi: a Taberna da Rua passa a ser o jantar, às 16h."), esc=esc)
            assert any(re.search(r"(?i)jantar|refei", x) for x in p.avisos), f"sem aviso para o jantar às 16h: {p.avisos}"
            await confirmar(c, p, antes, esc)                       # aviso não bloqueia
    a.rodar(cenario())


@pytest.mark.parametrize("nome,categoria,com_aviso", [
    pytest.param("Taberna da Rua", "Restaurante", True, marks=pytest.mark.xfail(
        reason="ACHADO D-G2 (Baixa, B15): INCLUSÃO de restaurante às 16h (sem nome de refeição) não avisa: em `composto.py` `tipo = parada.tipo_da_parada or "
               "(categoria do candidato…)` — a parada nova já nasce com tipo_da_parada preenchido, então a categoria do candidato nunca é usada. "
               "(A troca do jantar e o tipo gravado funcionam.)", strict=False)),
    ("Brunch do Largo", "Restaurante", False),
    ("Lanchonete Central", "Restaurante", False),
    ("Cafeteria Azul", "Cafeteria", False),
    ("Padaria Velha", "Padaria", False),
    ("Bar do Largo", "Bar", False),
], ids=["restaurante_as_16h_avisa", "brunch", "lanche", "cafeteria", "padaria", "bar"])
def test_B15_D21_inclusao_as_16h_restaurante_avisa_e_lanche_brunch_cafe_padaria_bar_nao_avisam(nome, categoria, com_aviso):
    async def cenario():
        async with cena_c() as c:
            cand = ac.candidato(nome, "d21", categoria=categoria, avaliacao=4.3, quantidade_de_avaliacoes=300)
            c.google = a.GoogleSimulado({None: [cand], "restaurante": [cand], "bar": [cand], "cafeteria": [cand], "padaria": [cand]})
            esc = escopo(dias=[2], alvo=[], novas=[nome])
            antes, s, p = await preparar(c, f"Inclui {nome} no dia 2 às 16h.", pesquisar(None, nome),
                                         propor(lambda obs: item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref=ref(0)(obs), hora_de_inicio="16:00", hora_de_fim="17:00")),
                                         final("alteracao", f"Entendi: {nome} entra no dia 2 às 16h."), esc=esc)
            assert any(re.search(r"(?i)refei|almo|jantar|caf[eé] da manh", x) for x in p.avisos) == com_aviso, (nome, p.avisos)
            await confirmar(c, p, antes, esc)
    a.rodar(cenario())
