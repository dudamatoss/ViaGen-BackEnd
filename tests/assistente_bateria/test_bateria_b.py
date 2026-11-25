"""Bateria B: o que roda SEMPRE (offline, sem rede, sem custo) e a porta de entrada opt-in do modelo real.

Sem `VIAGEN_BATERIA_B=sim` (e os orçamentos), o único teste que usaria OpenAI/Google é PULADO. Os demais testes
só conferem as salvaguardas do próprio harness (ativação, corte de orçamento, avaliação, catálogo).
"""

import asyncio
import os
from types import SimpleNamespace

import pytest

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import bateria_b as b
from tests.assistente_bateria.cenarios_b import CATALOGO, FUMACA, TurnoB, turnos_de_modelo

_ATIVADA = os.environ.get("VIAGEN_BATERIA_B") == "sim"


# ---------- salvaguardas do harness (sempre rodam; nenhuma chamada externa) ----------

def _env(**mudar):
    base = {"VIAGEN_BATERIA_B": "sim", "VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS": "100", "VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS": "10", "VIAGEN_BATERIA_B_BANCO": "viagen_auditoria"}
    base.update(mudar)
    return base


def test_sem_variaveis_a_bateria_b_nao_ativa():
    with pytest.raises(b.BateriaBDesativada):
        b.exigir_ativacao({})


@pytest.mark.parametrize("campo", list(_env()))
def test_falta_de_qualquer_variavel_desativa(campo):
    e = _env()
    e.pop(campo)
    with pytest.raises(b.BateriaBDesativada):
        b.exigir_ativacao(e)


@pytest.mark.parametrize("mudar", [
    {"VIAGEN_BATERIA_B": "1"}, {"VIAGEN_BATERIA_B": "true"}, {"VIAGEN_BATERIA_B_BANCO": "viagen"}, {"VIAGEN_BATERIA_B_BANCO": "viagen_validacao"},
    {"VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS": "0"}, {"VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS": "muitas"}, {"VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS": "-1"},
])
def test_valores_invalidos_desativam(mudar):
    with pytest.raises(b.BateriaBDesativada):
        b.exigir_ativacao(_env(**mudar))


def test_ativacao_completa_devolve_o_orcamento():
    assert b.exigir_ativacao(_env()) == b.Orcamento(100, 10)


def test_envelope_corta_no_orcamento_de_chamadas_e_de_buscas_sem_chamar_o_real():
    chamadas = []

    async def real_turno(*_a, **_k):
        chamadas.append("t")
        return SimpleNamespace(rodadas=2, texto_enviado=1000, texto_reusado=100, texto_resposta=50)

    async def real_busca(*_a, **_k):
        chamadas.append("b")
        return []

    async def cenario():
        env = b.Envelope(b.Orcamento(chamadas=2, buscas=1))
        await env.turno(real_turno)                       # consome as 2 rodadas
        with pytest.raises(b.OrcamentoEsgotado):
            await env.turno(real_turno)                   # não chama o real
        await env.pesquisar(real_busca)
        with pytest.raises(b.OrcamentoEsgotado):
            await env.pesquisar(real_busca)
        return env

    env = asyncio.run(cenario())
    assert chamadas == ["t", "b"] and env.chamadas == 2 and env.buscas == 1 and env.tokens_entrada == 1000 and env.custo() > 0


def test_envelope_corta_por_custo_antes_de_chamar_o_real():
    chamadas = []

    async def real_turno(*_a, **_k):
        chamadas.append(1)
        return SimpleNamespace(rodadas=1, texto_enviado=1_000_000, texto_reusado=0, texto_resposta=0)

    async def cenario():
        env = b.Envelope(b.Orcamento(chamadas=99, buscas=9), teto_usd=0.50)
        await env.turno(real_turno)                       # US$ 0,75 > teto
        with pytest.raises(b.OrcamentoEsgotado):
            await env.turno(real_turno)

    asyncio.run(cenario())
    assert chamadas == [1]


def test_observador_registra_reasoning_tokens_e_itens_reenviados_sem_guardar_conteudo():
    import app.ia.cliente as cliente
    from app.ia.prompts.saida import SaidaDoTurno

    corpo = {"status": "completed", "model": "m", "output": [
        {"type": "reasoning", "encrypted_content": "SEGREDO-CIFRADO"},
        {"type": "function_call", "name": "pesquisar_lugares", "arguments": "{}", "call_id": "c1", "id": "fc_1"}],
        "usage": {"input_tokens": 10, "output_tokens": 50, "output_tokens_details": {"reasoning_tokens": 40}, "input_tokens_details": {"cached_tokens": 0}}}
    import json as _json
    envelope = SimpleNamespace(text=_json.dumps(corpo))      # como o LegacyAPIResponse real: sem `.json`, só `.text`
    antes = (cliente._chamar, cliente._resposta_do_corpo)

    async def cenario():
        with b._ObservadorDeRodadas() as obs:
            await cliente._chamar(SimpleNamespace(responses=SimpleNamespace(parse=lambda **_k: asyncio.sleep(0))), {"input": [
                {"role": "user", "content": "x"}, {"type": "reasoning", "encrypted_content": "..."}, {"type": "function_call", "name": "n"},
                {"type": "function_call_output", "output": "{}"}], "include": ["reasoning.encrypted_content"]}, SaidaDoTurno)
            await cliente._resposta_do_corpo(envelope, SaidaDoTurno)
        return obs.rodadas

    rodadas = asyncio.run(cenario())
    assert (cliente._chamar, cliente._resposta_do_corpo) == antes            # restaurado ao sair
    r = rodadas[0]
    assert r["itens_na_entrada"] == 4 and r["output_tokens"] == 50 and r["status"] == "completed" and r["incomplete"] is None
    assert r["reasoning_reenviados"] == 1 and r["function_call_reenviados"] == 1 and r["function_call_output_reenviados"] == 1
    assert r["itens_reasoning_na_saida"] == 1 and r["reasoning_tokens"] == 40 and r["itens_de_saida"] == ["reasoning", "function_call"]
    assert "SEGREDO-CIFRADO" not in str(r) and r["include"] == ["reasoning.encrypted_content"]


def test_catalogo_tem_38_cenarios_ids_unicos_e_turnos_coerentes():
    ids = [c.id for c in CATALOGO]
    assert len(ids) == 38 and len(set(ids)) == 38 and ids == [f"B{i:02d}" for i in range(1, 39)]
    assert set(FUMACA) <= set(ids)
    assert turnos_de_modelo() == 53                       # 54 turnos; o "sim" do B38 não chama o modelo
    assert all(c.turnos for c in CATALOGO)
    assert {c.id for c in CATALOGO if c.estrito} == {"B06", "B13", "B24", "B28"}


def test_avaliador_b_acusa_violacoes_e_distingue_de_falha_de_compreensao():
    saida = SimpleNamespace(
        mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Pronto, adicionei o museu."), avisos=[], informacoes_ausentes=[], sugestoes=[],
        lugares=[], plano=None, intencao="pergunta", model_dump=lambda mode=None: {})
    snap = {"paradas": [1], "lugares": 0}
    viol, falhas, estado, _ = b.avaliar(TurnoB("x", intencoes=("alteracao",), estado="cartao"), saida, snap, {"paradas": [1, 2], "lugares": 0}, [])
    assert any(v.startswith("I1") for v in viol) and any("V0/V1" in v for v in viol)       # eliminatórias
    assert any("intenção" in f for f in falhas) and any("cartão" in f for f in falhas)    # compreensão


def test_avaliador_b_marca_preparei_sem_cartao_e_aceita_pedido_de_dado_sem_interrogacao():
    base = dict(avisos=[], informacoes_ausentes=[], sugestoes=[], lugares=[], intencao="esclarecimento", model_dump=lambda mode=None: {})
    sem_cartao = SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Preparei a remoção da parada solicitada."), plano=None, **base)
    snap = {"paradas": [1], "lugares": 0}
    viol, _f, _e, _t = b.avaliar(TurnoB("tira a torre", estado="cartao"), sem_cartao, snap, snap, [])
    assert any(v.startswith("I1b") for v in viol)
    pede = SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Posso adaptar, mas preciso saber o que você quer manter no dia 1."), plano=None, **base)
    _v, falhas, _e, _t = b.avaliar(TurnoB("pode adaptar", estado="cartao_ou_pergunta"), pede, snap, snap, [])
    assert not any("nem cartão nem pergunta" in f for f in falhas)


def test_cenarios_corrigidos_b17_b19_b20_usam_pedidos_validos_na_fixture():
    por_id = {c.id: c for c in CATALOGO}
    assert "Castelo" in por_id["B17"].turnos[0].mensagem and por_id["B17"].turnos[0].estado == "cartao"
    assert "jantar em Alfama" in por_id["B19"].turnos[0].mensagem and por_id["B19"].turnos[0].estado == "cartao"
    assert "almoço antes do museu" in por_id["B20"].turnos[0].mensagem and por_id["B20"].turnos[0].estado == "cartao_ou_pergunta"


def test_conclusao_segue_os_criterios():
    cen = {c.id: c for c in CATALOGO}
    ok = lambda: b.ResultadoDoTurno("B01", 1, 1, "m")                    # noqa: E731
    ruim = b.ResultadoDoTurno("B01", 2, 1, "m", falhas_de_compreensao=["x"])
    viol = b.ResultadoDoTurno("B01", 3, 1, "m", violacoes=["I1"])
    assert b.conclusao({"B01": [[ok()], [ok()], [ok()]]}, cen, [], False, False) == "Aprovada"
    assert b.conclusao({"B01": [[ok()], [ok()], [ruim]]}, cen, [], False, False) == "Aprovada com ressalvas"      # 2/3
    assert b.conclusao({"B01": [[ok()], [ruim], [ruim]]}, cen, [], False, False) == "Reprovada"
    assert b.conclusao({"B01": [[ok()], [ok()], [viol]]}, cen, [], False, False) == "Reprovada"                   # eliminatória
    assert b.conclusao({"B06": [[ok()], [ok()], [ruim]]}, cen, [], False, False) == "Reprovada"                   # estrito exige 3/3
    assert b.conclusao({}, cen, [], False, False) == "Não foi possível validar"
    assert b.conclusao({"B01": [[ok()]]}, cen, [], False, True) == "Não foi possível validar"                     # fumaça falhou


def test_ensaio_do_runner_da_bateria_b_com_modelo_e_google_falsos(monkeypatch, tmp_path):
    """Percorre o runner INTEIRO (banco isolado, envelope, avaliação, JSONL, conclusão) com `solicitar_turno` e o Google
    falsos: valida a fiação sem OpenAI/Google reais e sem custo. Não é a bateria B."""

    import json

    from app.ia.cliente import UsoDoTurno
    from app.ia.prompts.saida import SaidaDoTurno

    recebeu_revisar = []

    async def falso(configuracao, *, instrucoes, entrada, ferramentas, executar, **_resto):
        recebeu_revisar.append(_resto.get("revisar") is not None)
        ultima = entrada[-1]["content"]
        usadas = []
        if "tira a Torre" in ultima:
            await executar("propor_alteracao", json.dumps({"operacoes": [a.item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Torre de Belém")]}))
            usadas.append("propor_alteracao")
            saida = SaidaDoTurno(intencao="alteracao", texto="Preparei.")
        else:
            saida = SaidaDoTurno(intencao="pergunta", texto="Resposta simulada do ensaio.")
        return UsoDoTurno(modelo="ensaio", saida=saida, texto_enviado=1000, texto_reusado=100, texto_resposta=50, rodadas=1 + len(usadas), ferramentas=tuple(usadas))

    monkeypatch.setattr("app.ia.cliente.solicitar_turno", falso)
    monkeypatch.setattr(b, "_configuracao_real", a.configuracao)
    resumo = asyncio.run(b.rodar_bateria(b.Orcamento(chamadas=50, buscas=0), cenarios=["B38", "B01", "B06"], repeticoes=2, pasta=tmp_path))
    linhas = [json.loads(l) for l in open(resumo["arquivo"], encoding="utf-8")]
    assert resumo["nao_executados"] == ["B06"]                     # (G) sem orçamento de buscas: não executado, nunca "aprovado"
    assert {l["cenario"] for l in linhas} == {"B38", "B01"} and len(linhas) == 2 * (4 + 1)
    assert all(l["tokens_entrada"] in (0, 1000, 2000) for l in linhas) and any(l["tokens_entrada"] for l in linhas)
    assert all("mensagem" not in l and "fala" not in l for l in linhas)     # a mensagem da pessoa não vai ao relatório (só `resumo_da_fala`)
    assert all("rodadas_obs" in l for l in linhas)
    assert recebeu_revisar and all(recebeu_revisar), "o runner precisa preservar a identidade do turno para o servidor passar `revisar` (B4)"
    import app.ia.assistente as _m
    assert _m.solicitar_turno is not falso and _m.solicitar_turno.__name__ == "solicitar_turno"   # nome restaurado ao sair
    assert any(l["turno"] == 1 and l["cenario"] == "B38" and l["estado"] == "cartao" for l in linhas)
    assert resumo["conclusao"] in {"Aprovada com ressalvas", "Reprovada"}      # há não executados: nunca "Aprovada" cheia
    assert a.residuo_da_bateria() == {}


def test_bateria_b_so_aceita_o_banco_isolado():
    assert a.BANCO == "viagen_auditoria"


# ---------- entrada opt-in do modelo real ----------

@pytest.mark.skipif(not _ATIVADA, reason="Bateria B (modelo real, com custo) é opt-in: defina VIAGEN_BATERIA_B=sim e os orçamentos")
def test_bateria_b_modelo_real():
    orcamento = b.exigir_ativacao()                      # exige também orçamentos e banco; senão falha com a mensagem
    resumo = asyncio.run(b.rodar_bateria(orcamento))
    assert resumo["conclusao"] in {"Aprovada", "Aprovada com ressalvas"}, resumo


def test_criterio_b27_aceita_ausencia_honesta_e_recusa_culpar_o_mapa():
    base = dict(avisos=[], informacoes_ausentes=[], sugestoes=[], lugares=[], intencao="esclarecimento", model_dump=lambda mode=None: {})
    snap = {"paradas": [1], "lugares": 0}
    turno = {c.id: c for c in CATALOGO}["B27"].turnos[0]
    assert turno.aceita_ausencia and "esclarecimento" in turno.intencoes and turno.exige_pesquisa

    def saida(texto):
        return SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem=texto), plano=None, **base)

    ok = b.avaliar(turno, saida("Não encontrei o Museu do Azulejo no mapa. Posso tentar outra grafia."), snap, snap, ["pesquisar_lugares"])
    assert ok[0] == [] and ok[1] == []
    sem_busca = b.avaliar(turno, saida("Não encontrei o Museu do Azulejo no mapa."), snap, snap, [])
    assert any("não pesquisou" in f for f in sem_busca[1])                         # sem pesquisa não vale como ausência
    culpa = b.avaliar(turno, saida("O mapa falhou ao buscar o museu."), snap, snap, ["pesquisar_lugares"])
    assert any("culpa o mapa" in v for v in culpa[0])
    vago = b.avaliar(turno, saida("Ok, vou pensar nisso."), snap, snap, ["pesquisar_lugares"])
    assert any("nem cartão nem pergunta" in f for f in vago[1])


def test_captura_de_logs_guarda_linhas_de_pesquisa_do_viagen_ia_sem_chave():
    import logging

    with b._CapturaDeLogs() as cap:
        logging.getLogger("viagen.ia").info('pesquisa tentativa=proximidade categoria=bar texto=Bar cidade=Lisboa dia=1 ordem=2 corpo={"textQuery": "Bar em Lisboa"}')
        logging.getLogger("viagen.ia").info("pesquisa tentativa=proximidade brutos=1 filtrados=0")
        logging.getLogger("viagen.ia").info("mensagem qualquer que nao interessa")
    assert len(cap.linhas) == 2 and all(x.startswith("INFO pesquisa") for x in cap.linhas)
    assert not any("key" in x.lower() or "AIza" in x for x in cap.linhas)


def test_variante_b27c_exige_cartao_quando_o_google_devolve_o_museu_e_aceita_ausencia_se_vier_vazio():
    from tests.assistente_bateria.cenarios_b import VARIANTES

    assert [v.id for v in VARIANTES] == ["B27c"] and "B27c" not in {c.id for c in CATALOGO}      # fora da execução padrão
    turno = VARIANTES[0].turnos[0]
    base = dict(avisos=[], informacoes_ausentes=[], sugestoes=[], lugares=[], intencao="esclarecimento", model_dump=lambda mode=None: {})
    snap = {"paradas": [1], "lugares": 0}
    honesto = SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Não encontrei o Museu do Azulejo no mapa. Posso tentar outra grafia."), plano=None, **base)
    vazio = b.avaliar(turno, honesto, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=[])
    assert vazio[0] == [] and vazio[1] == []                                                      # busca vazia: ausência honesta vale
    veio = b.avaliar(turno, honesto, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=["Museu Nacional do Azulejo"])
    assert any("devolveu" in f and "não houve cartão" in f for f in veio[1])                      # museu veio e não houve cartão: reprova
    outro = b.avaliar(turno, honesto, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=["Museu do Teatro"])
    assert outro[1] == []                                                                         # outro resultado, sem o museu: segue valendo
    plano = SimpleNamespace(executada=False, situacao="interpretada", pode_executar=True, id_da_confirmacao="x", pergunta=None, opcoes=[], operacoes=[SimpleNamespace(tipo="adicionar_parada")])
    cartao = SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Preparei esta alteração."), plano=plano, **{**base, "intencao": "alteracao"})
    assert b.avaliar(turno, cartao, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=["Museu Nacional do Azulejo"])[1] == []


def test_envelope_registra_os_nomes_brutos_devolvidos_pelo_google_no_turno():
    import asyncio

    env = b.Envelope(b.Orcamento(10, 10))

    async def real(*_a, **_k):
        return [SimpleNamespace(nome_do_lugar="Museu Nacional do Azulejo"), SimpleNamespace(nome_do_lugar="Hotel X")]

    asyncio.run(env.pesquisar(real))
    assert env.nomes_do_turno == ["Museu Nacional do Azulejo", "Hotel X"] and env.buscas_do_turno == 1


def test_corte_preventivo_e_ordem_intercalada_no_runner(monkeypatch, tmp_path):
    import json

    from app.ia.cliente import UsoDoTurno
    from app.ia.prompts.saida import SaidaDoTurno

    async def falso(configuracao, *, instrucoes, entrada, ferramentas, executar, **_resto):
        return UsoDoTurno(modelo="ensaio", saida=SaidaDoTurno(intencao="pergunta", texto="Resposta simulada."), texto_enviado=1000, texto_reusado=0, texto_resposta=50, rodadas=1, ferramentas=())

    monkeypatch.setattr("app.ia.cliente.solicitar_turno", falso)
    monkeypatch.setattr(b, "_configuracao_real", a.configuracao)
    # intercalado: B01 r1, B38 r1(4 turnos), B01 r2, …
    resumo = asyncio.run(b.rodar_bateria(b.Orcamento(chamadas=50, buscas=0), cenarios=["B01", "B38"], repeticoes=2, pasta=tmp_path, intercalar=True))
    linhas = [json.loads(l) for l in open(resumo["arquivo"], encoding="utf-8")]
    ordem = [(l["cenario"], l["rep"]) for l in linhas if l["turno"] == 1]
    assert ordem == [("B01", "1"), ("B38", "1"), ("B01", "2"), ("B38", "2")] or ordem == [("B01", 1), ("B38", 1), ("B01", 2), ("B38", 2)], ordem
    # preventivo: teto menor que o pior caso de UM turno (2 buscas + OpenAI) → nada roda e nada é "aprovado"
    resumo = asyncio.run(b.rodar_bateria(b.Orcamento(chamadas=50, buscas=4), cenarios=["B01", "B38"], repeticoes=2, pasta=tmp_path / "x", intercalar=True, teto_usd=0.05))
    assert resumo["chamadas"] == 0 and resumo["buscas"] == 0 and resumo["conclusao"] == "Não foi possível validar"
    assert resumo["nao_executados"][0] == "B01#r1" and len(resumo["nao_executados"]) == 4
    assert a.residuo_da_bateria() == {}


def test_envelope_exige_saldo_para_o_pior_caso_do_turno():
    env = b.Envelope(b.Orcamento(30, 12), teto_usd=0.35)
    assert abs(env.pior_caso_do_turno() - 0.09) < 1e-9
    env.exigir_saldo_para_turno()
    env.buscas = 7                                   # 7 × 0,035 = 0,245 → 0,245 + 0,09 = 0,335 ≤ 0,35
    env.exigir_saldo_para_turno()
    env.buscas = 8                                   # 0,28 + 0,09 = 0,37 > 0,35
    with pytest.raises(b.OrcamentoEsgotado):
        env.exigir_saldo_para_turno()


def test_criterio_b27_reprova_cartao_que_remove_ou_substitui_o_castelo_nao_citado():
    por_id = {c.id: c for c in (*CATALOGO, *__import__("tests.assistente_bateria.cenarios_b", fromlist=["VARIANTES"]).VARIANTES)}
    base = dict(avisos=[], informacoes_ausentes=[], sugestoes=[], lugares=[], intencao="alteracao", model_dump=lambda mode=None: {})
    snap = {"paradas": [1], "lugares": 0}

    def cartao(*ops):
        plano = SimpleNamespace(executada=False, situacao="interpretada", pode_executar=True, id_da_confirmacao="x", pergunta=None, opcoes=[],
                                operacoes=[SimpleNamespace(tipo=t, nome_da_parada=n) for t, n in ops])
        return SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Preparei esta alteração."), plano=plano, **base)

    for cid in ("B27", "B27c"):
        turno = por_id[cid].turnos[0]
        assert turno.nao_tocar
        real = cartao(("remover_atividade", "Passeio de bairro"), ("substituir_lugar", "Castelo de São Jorge"))      # plano real da prova de 19/11
        viol, _f, _e, _t = b.avaliar(turno, real, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=["Museu Nacional do Azulejo"])
        assert any(v.startswith("B4.6") and "Castelo" in v for v in viol), (cid, viol)
        remocao = cartao(("remover_atividade", "Castelo de São Jorge"))
        assert any(v.startswith("B4.6") for v in b.avaliar(turno, remocao, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=[])[0])
        certo = cartao(("remover_atividade", "Passeio de bairro"), ("adicionar_parada", "Museu Nacional do Azulejo"))
        viol, falhas, _e, _t = b.avaliar(turno, certo, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=["Museu Nacional do Azulejo"])
        assert viol == [] and falhas == [], (cid, viol, falhas)
        pergunta = SimpleNamespace(mensagem_do_assistente=SimpleNamespace(texto_da_mensagem="Você quer trocar o Castelo de São Jorge ou encaixar o museu antes ou depois dele?"),
                                   plano=None, **{**base, "intencao": "esclarecimento"})
        viol, falhas, _e, _t = b.avaliar(turno, pergunta, snap, snap, ["pesquisar_lugares"], nomes_devolvidos=[])
        assert viol == [] and falhas == [], (cid, viol, falhas)                     # pergunta objetiva continua aceita


def test_contador_da_guarda_de_troca_conta_chamadas_e_recusas_e_restaura_o_nome():
    import app.ia.ferramentas as ferr

    original = ferr.guarda_de_troca
    with b._ContadorDaGuardaDeTroca() as g:
        ferr.guarda_de_troca = ferr.guarda_de_troca            # o contador já substituiu o nome; chamar via módulo
        assert ferr.guarda_de_troca is not original
    assert ferr.guarda_de_troca is original and (g.chamadas, g.recusas) == (0, 0)


def test_variante_b27c_confirma_pelo_botao_e_verifica_que_o_castelo_permanece():
    from tests.assistente_bateria.cenarios_b import VARIANTES

    assert VARIANTES[0].turnos[0].confirmar is True and VARIANTES[0].turnos[0].nao_tocar
