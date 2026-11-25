"""E2 (Tarefa 12) — cenários 1–7 SEM CUSTO: servidor real + banco `viagen_auditoria` + modelo e Google SIMULADOS (roteiro fixo).

Não é coletado pelo pytest. Ativação: VIAGEN_BATERIA_B=sim VIAGEN_BATERIA_B_BANCO=viagen_auditoria. Dados `t12-` do mundo Rio; cada cenário apaga
o próprio mundo ao final (`--manter` preserva). O que isso prova: o SERVIDOR (ação estruturada, E2b, mensagens naturais, histórico no banco);
o que o modelo REAL pergunta/propõe só a bateria real mede (a lista de cenários serve também a ela).
Uso: python -m tests.assistente_bateria.bateria_t12_e2 [--cenarios E1,E2,...] [--manter]
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from decimal import Decimal

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria import cenarios_t12 as cen
from tests.assistente_bateria.apoio_c import RIO

ac.PREFIXO = cen.PREFIXO

ARTIFICIAL_UI = re.compile(r"(?i)^(inclua a op[cç][aã]o \d+ no roteiro|retirar do roteiro|incluir no roteiro|manter como est[aá]|procurar em .+|trocar .+|sim, .+)\.?$")
ROBOTICA = re.compile(r"(?i)a altera[cç][aã]o foi aplicada ao roteiro|op[cç][aã]o \d+")


class Rel:
    def __init__(self, cid, titulo):
        self.cid, self.titulo, self.ok, self.falhas, self.notas = cid, titulo, [], [], []

    def confere(self, cond, msg):
        (self.ok if cond else self.falhas).append(msg)

    def nota(self, msg):
        self.notas.append(msg)


def _servico_modelo():
    from tests.test_assistente_b2 import _Modelo
    return _Modelo


def _item(**c):
    from tests.test_assistente_b2 import _item as i
    return i(**c)


def _pesq(**c):
    from tests.test_assistente_b2 import _pesquisa
    return _pesquisa(**c)


def _prop(*itens):
    from tests.test_assistente_b2 import _plano_de
    return _plano_de(*itens)


def _fala_final(texto, intencao, lugares=()):
    from app.ia.prompts.saida import LugarEscolhido, SaidaDoTurno
    return SaidaDoTurno(intencao=intencao, texto=texto, lugares=[LugarEscolhido(ref=r) for r in lugares])


class Mundo:
    """Cena (servidor real) + mundo Rio. `falar`/`agir` usam modelo simulado; `agir` aceita ModeloProibido (o servidor não pode chamar o modelo)."""

    def __init__(self, cena, mundo):
        self.cena, self.mundo, self.google = cena, mundo, cena.google
        self.vistas = []

    async def falar(self, texto, roteiro):
        M = _servico_modelo()
        saida = await self.cena.servico(M(roteiro)).conversar(self.mundo.dona, self.mundo.viagem, texto)
        self.cena.ultima = saida
        return saida

    async def agir(self, acao, roteiro=None):
        from tests.assistente_bateria.apoio import ModeloProibido
        M = _servico_modelo()
        modelo = M(roteiro) if roteiro else ModeloProibido()
        saida = await self.cena.servico(modelo).conversar(self.mundo.dona, self.mundo.viagem, None, acao)
        self.cena.ultima = saida
        return saida, modelo

    def historico(self):
        return cen.historico(self.mundo)

    def estado(self):
        return cen.estado_da_viagem(self.mundo)

    def snap(self):
        return a.snapshot(self.mundo)


def _acao_incluir(saida, numero):
    from app.esquemas.assistente import AcaoIncluirLugar
    return AcaoIncluirLugar(tipo="incluir_lugar", id_da_lista=saida.id_da_lista, numero=numero)


def _acao_opcao(saida, indice):
    from app.esquemas.assistente import AcaoEscolherOpcao
    return AcaoEscolherOpcao(tipo="escolher_opcao", id_da_pergunta=saida.plano.id_da_pergunta, indice=indice, rotulo=saida.plano.opcoes[indice])


def _sem_fala_artificial(r: Rel, m: Mundo, digitadas: list[str]):
    h = m.historico()
    usuarios = [t for q, t in h if q == "usuario"]
    r.confere(usuarios == digitadas, f"mensagens de usuário no banco = só as digitadas ({usuarios})")
    r.confere(not any(ARTIFICIAL_UI.match(t) for t in usuarios), "nenhuma fala de usuário com texto de botão")
    r.confere(not any(q == "assistente" and ROBOTICA.search(t) for q, t in h), "nenhuma fala do assistente robótica ('A alteração foi aplicada…', 'opção N')")


def _candidato_rio(nome, tag, categoria, lat, lon):
    return ac.candidato(nome, tag, roteiro=RIO, categoria=categoria, latitude=Decimal(lat), longitude=Decimal(lon))


def contagens() -> dict[str, int]:
    """Linhas de TODAS as tabelas do banco isolado (para provar resíduo 0 ao fim da rodada)."""
    with ac.conectar() as con:
        tabelas = [r[0] for r in con.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY 1").fetchall()]
        return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tabelas}


def limpar_completo(mundo) -> None:
    """Apaga o mundo E os lugares que a execução criou (inclusive os só referenciados pela viagem: aeroportos), sem sobra."""
    with ac.conectar() as con:
        candidatos = {r[0] for r in con.execute(
            "SELECT l FROM (SELECT id_lugar_aeroporto_chegada l FROM viagens WHERE id=%s UNION ALL SELECT id_lugar_aeroporto_saida FROM viagens WHERE id=%s "
            "UNION ALL SELECT p.id_lugar FROM paradas p JOIN dias_roteiro d ON d.id=p.id_do_dia JOIN propostas pr ON pr.id=d.id_proposta WHERE pr.id_da_viagem=%s) x WHERE l IS NOT NULL",
            (mundo.viagem, mundo.viagem, mundo.viagem)).fetchall()}
    ac.limpar(mundo)
    with ac.conectar() as con:
        for lugar in candidatos:
            con.execute("DELETE FROM lugares l WHERE l.id=%s AND NOT EXISTS (SELECT 1 FROM paradas p WHERE p.id_lugar=l.id) AND NOT EXISTS (SELECT 1 FROM destinos d WHERE d.id_lugar=l.id) "
                        "AND NOT EXISTS (SELECT 1 FROM viagens v WHERE l.id IN (v.id_lugar_partida, v.id_lugar_aeroporto_chegada, v.id_lugar_aeroporto_saida)) "
                        "AND NOT EXISTS (SELECT 1 FROM trechos_da_hospedagem t WHERE t.id_lugar=l.id)", (lugar,))
        con.commit()


async def _com_mundo(catalogo, corpo, manter=False):
    from app.servicos import recomendacoes
    from app.persistencia import criar_fabrica_de_sessoes, criar_motor
    recomendacoes.esquecer_todos()
    mundo = ac.semear(RIO)
    motor = criar_motor(a.configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    try:
        cena = a.Cena(mundo, fabrica, a.configuracao(), a.GoogleSimulado(catalogo))
        return await corpo(Mundo(cena, mundo))
    finally:
        await motor.dispose()
        if not manter:
            limpar_completo(mundo)
        recomendacoes.esquecer_todos()


# ---------------------------------------------------------------------------------------------------------------- cenários
async def e1(m: Mundo) -> Rel:
    """(1) lista → 'Incluir no roteiro' (incluir_lugar) → chip → cartão → confirmar → mensagem natural; histórico sem fala artificial."""
    r = Rel("E1", "lista de lugares → incluir_lugar → cartão → confirmar")
    texto = "Indica um museu no Rio."
    s1 = await m.falar(texto, lambda ex: _roteiro_lista(ex))
    r.confere(bool(s1.id_da_lista) and [l.numero for l in s1.lugares] == [1, 2], "turno digitado traz id_da_lista e 2 lugares numerados")
    r.confere(s1.mensagem_do_usuario is not None and s1.acao_registrada is None, "turno digitado mantém a fala do usuário")
    s2, _ = await m.agir(_acao_incluir(s1, 1), lambda ex: _roteiro_incluir(ex, "r1"))
    nome = s1.lugares[0].nome
    r.confere(s2.mensagem_do_usuario is None, "turno de ação: mensagem_do_usuario = null (sem bolha de usuário)")
    r.confere(s2.acao_registrada is not None and s2.acao_registrada.rotulo == f"Você escolheu: {nome}", f"chip 'Você escolheu: {nome}' vem do servidor ({getattr(s2.acao_registrada, 'rotulo', None)!r})")
    r.confere(bool(s2.plano and s2.plano.pode_executar), "cartão de confirmação preparado")
    antes = m.snap()
    res = await m.cena.confirmar(s2.plano.id_da_confirmacao)
    depois = m.snap()
    r.confere(res.plano.executada and any(nome in str(p[2]) for p in depois["paradas"]), "confirmar grava o lugar no roteiro")
    r.confere(bool(re.match(r"^Pronto! .+ foi adicionado ao dia \d+\.", res.mensagem)), f"mensagem natural de sucesso ({res.mensagem[:80]!r})")
    _sem_fala_artificial(r, m, [texto])
    return r


async def _roteiro_lista(ex):
    from app.ia.ferramentas import NOME_PESQUISAR
    await ex(NOME_PESQUISAR, _pesq(categoria="museu"))
    return _fala_final("Duas opções.", "recomendacao", ["b1", "b2"])


async def _roteiro_incluir(ex, ref):
    from app.ia.ferramentas import NOME_PROPOR
    await ex(NOME_PROPOR, _prop(_item(operacao="adicionar_parada", numero_do_dia=2, hora_de_inicio="15:00", hora_de_fim="17:00", lugar_ref=ref)))
    return _fala_final("ok", "alteracao")


async def _preparar_voo_18h(m: Mundo, texto="Meu voo de volta sai às 18h no último dia."):
    from app.ia.ferramentas import NOME_PROPOR

    async def roteiro(ex):
        await ex(NOME_PROPOR, _prop(_item(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="18:00")))
        return _fala_final("O Maracanã não cabe. O que prefere?", "esclarecimento")

    return await m.falar(texto, roteiro)


async def e2(m: Mundo) -> Rel:
    """(2) pergunta com opções → clique (escolher_opcao) aplicado SEM repetir a pergunta e sem chamar o modelo."""
    r = Rel("E2", "pergunta com opções → escolher_opcao")
    cen.semear_aeroporto_de_saida(m.mundo)
    texto = "Meu voo de volta sai às 18h no último dia."
    s1 = await _preparar_voo_18h(m, texto)
    r.confere(s1.plano and s1.plano.codigo == "saida_atividade_nao_cabe" and bool(s1.plano.id_da_pergunta), f"pergunta legítima com id_da_pergunta (codigo={getattr(s1.plano, 'codigo', None)!r})")
    idx = next((i for i, o in enumerate(s1.plano.opcoes) if o.casefold().startswith("retirar")), None)
    r.confere(idx is not None, f"opções: {s1.plano.opcoes}")
    s2, modelo = await m.agir(_acao_opcao(s1, idx))
    r.confere(modelo.chamadas == 0, "o servidor aplicou a opção SEM chamar o modelo")
    r.confere(s2.mensagem_do_usuario is None and s2.acao_registrada is not None, f"sem fala de usuário; chip {getattr(s2.acao_registrada, 'rotulo', None)!r}")
    r.confere(bool(s2.plano and s2.plano.pode_executar) and not s2.plano.pergunta, "cartão pronto, a pergunta NÃO se repete")
    res = await m.cena.confirmar(s2.plano.id_da_confirmacao)
    est = m.estado()
    r.confere(str(est["saida"][2] or "").startswith("18:00"), f"hora_de_saida=18:00 gravada ({est['saida'][2]!r})")
    r.confere(all("Maracan" not in str(p[2]) for p in m.snap()["paradas"] if p[0] == 3), "Maracanã retirado do dia 3")
    r.confere(res.mensagem.startswith("Pronto!") and not ROBOTICA.search(res.mensagem), f"mensagem natural ({res.mensagem[:80]!r})")
    _sem_fala_artificial(r, m, [texto])
    return r


async def e3(m: Mundo) -> Rel:
    """(3) 'Tentar novamente': é comportamento do FE (reenvia o mesmo pedido, texto OU ação) — validado no navegador/FE; aqui, o BE aceita o reenvio idempotente."""
    r = Rel("E3", "Tentar novamente (reenvio do mesmo pedido)")
    texto = "Indica um museu no Rio."
    s1 = await m.falar(texto, lambda ex: _roteiro_lista(ex))
    a1, _ = await m.agir(_acao_incluir(s1, 1), lambda ex: _roteiro_incluir(ex, "r1"))
    a2, _ = await m.agir(_acao_incluir(s1, 1), lambda ex: _roteiro_incluir(ex, "r1"))     # mesmo clique de novo (retry)
    r.confere(bool(a2.plano and a2.plano.pode_executar) and a2.mensagem_do_usuario is None, "reenviar a MESMA ação gera de novo o cartão sem fala de usuário")
    pend = m.cena.pendentes()
    r.confere(len(pend) == 1, f"só 1 confirmação pendente (a anterior é cancelada): {len(pend)}")
    _sem_fala_artificial(r, m, [texto])
    r.nota("o botão 'Tentar novamente' em si (UI) é conferido no navegador")
    return r


async def e4(m: Mundo) -> Rel:
    """(4) histórico antigo com 'Inclua a opção N no roteiro' (BACKEND: continua como estava; o chip é do FE e é conferido no navegador)."""
    r = Rel("E4", "histórico antigo")
    with ac.conectar() as con:
        conv = con.execute("INSERT INTO conversas (id_da_viagem) VALUES (%s) ON CONFLICT (id_da_viagem) DO UPDATE SET data_atualizacao=now() RETURNING id", (m.mundo.viagem,)).fetchone()[0]
        for i, (q, t) in enumerate([("usuario", "Indica um museu."), ("assistente", "Separei opções."), ("usuario", "Inclua a opção 2 no roteiro"), ("assistente", "Preparei esta alteração.")], 1):
            con.execute("INSERT INTO mensagens (id_da_conversa, ordem_da_mensagem, quem_escreveu, texto_da_mensagem) VALUES (%s,%s,%s,%s)", (conv, i, q, t))
        con.commit()
    h = m.historico()
    r.confere(("usuario", "Inclua a opção 2 no roteiro") in h, "o BE devolve o histórico antigo inalterado (o FE o exibe como chip)")
    r.nota("chip 'Você escolheu a opção 2 da lista' conferido no navegador")
    return r


async def e5(m: Mundo) -> Rel:
    """(5) os 6 pedidos completos do critério de aceite → 0 perguntas (cartão direto). Servidor com modelo simulado."""
    r = Rel("E5", "6 pedidos completos: 0 perguntas")
    from app.ia.ferramentas import NOME_PESQUISAR, NOME_PROPOR
    # fixture: dia 1 mais leve (sem almoço-Colombo/Pão de Açúcar tardios) para "chego às 15h" não colidir de fato; o almoço fica no dia 1 (cenário 5)
    with ac.conectar() as con:
        con.execute("DELETE FROM paradas WHERE id = %s", (m.mundo.paradas["pao"],))
        con.execute("UPDATE paradas SET hora_de_inicio='11:00', hora_de_fim='12:30' WHERE id = %s", (m.mundo.paradas["cristo"],))
        con.commit()
    r.nota("fixture do E5: dia 1 sem o Pão de Açúcar e com o Cristo às 11:00–12:30; museu no dia 2 às 16h (sem colidir com o jantar das 19h)")
    casos = [
        ("Troque meu hotel para o Hotel Fasano Rio.", "hospedagem", "Hotel Fasano Rio", lambda ex: _t(ex, NOME_PESQUISAR, _pesq(categoria="hospedagem", texto="Hotel Fasano Rio", cidade="Rio de Janeiro"), NOME_PROPOR, _item(operacao="definir_hospedagem", numero_do_dia=1, lugar_ref="b1"))),
        ("Inclua o Museu do Amanhã no dia 2 às 16h.", "museu", "Museu do Amanhã", lambda ex: _t(ex, NOME_PESQUISAR, _pesq(categoria="museu", texto="Museu do Amanhã", cidade="Rio de Janeiro"), NOME_PROPOR, _item(operacao="adicionar_parada", numero_do_dia=2, hora_de_inicio="16:00", hora_de_fim="17:30", lugar_ref="b1"))),
        ("Tire o jantar do dia 2.", None, None, lambda ex: _t(ex, None, None, NOME_PROPOR, _item(operacao="remover_atividade", numero_do_dia=2, nome_da_parada=RIO.nomes["lapa"]))),
        ("Mude o almoço do dia 1 para as 13h.", None, None, lambda ex: _t(ex, None, None, NOME_PROPOR, _item(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada=RIO.nomes["col"], hora_de_inicio="13:00", hora_de_fim="14:30"))),
        ("Troque a Confeitaria Colombo pelo restaurante Aprazível.", "restaurante", "Aprazível", lambda ex: _t(ex, NOME_PESQUISAR, _pesq(categoria="restaurante", texto="Aprazível", cidade="Rio de Janeiro"), NOME_PROPOR, _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada=RIO.nomes["col"], lugar_ref="b1"))),
    ]
    for texto, _c, _n, roteiro in casos:
        s = await m.falar(texto, roteiro)
        ok = bool(s.plano and s.plano.pode_executar) and not (s.plano.pergunta or s.plano.opcoes)
        r.confere(ok, f"'{texto}' → cartão sem pergunta (estado={'cartao' if ok else (s.plano.codigo if s.plano else s.intencao)!r})")

    return r


async def e5g(m2: Mundo) -> Rel:
    """(5, 1º dos 6) 'Chego pelo Galeão às 15h' num mundo com dia 1 leve (só chegada e hotel) para não colidir de fato."""
    from app.ia.ferramentas import NOME_PESQUISAR, NOME_PROPOR
    r = Rel("E5G", "pedido completo: Chego pelo Galeão às 15h → 0 perguntas")
    with ac.conectar() as con:
        for k in ("col", "pao", "cristo"):          # com o Cristo (3 h) a chegada às 15h NÃO cabe de verdade: a pergunta do servidor é legítima
            con.execute("DELETE FROM paradas WHERE id = %s", (m2.mundo.paradas[k],))
        con.commit()
    r.nota("fixture: dia 1 só com chegada e hotel (com o Cristo, 'chego às 15h' gera pergunta legítima de encaixe: chegada_atividade_nao_cabe)")
    texto = "Chego pelo Galeão às 15h."
    s2 = await m2.falar(texto, lambda ex: _t(ex, NOME_PESQUISAR, _pesq(categoria="aeroporto", texto="Aeroporto Internacional do Galeão", cidade="Rio de Janeiro"), NOME_PROPOR, _item(operacao="definir_aeroporto_chegada", numero_do_dia=1, lugar_ref="b1", hora_de_chegada="15:00")))
    ok = bool(s2.plano and s2.plano.pode_executar) and not (s2.plano.pergunta or s2.plano.opcoes)
    r.confere(ok, f"'{texto}' (dia 1 leve) → cartão sem pergunta (estado={'cartao' if ok else (s2.plano.codigo if s2.plano else s2.intencao)!r})")
    if not ok and s2.plano:
        r.nota(f"pergunta do servidor: {s2.plano.pergunta!r} opcoes={s2.plano.opcoes}")
    return r


async def _t(ex, nome_pesq, args_pesq, nome_prop, item):
    if nome_pesq:
        await ex(nome_pesq, args_pesq)
    await ex(nome_prop, _prop(item))
    return _fala_final("ok", "alteracao")


def _catalogo_e5():
    return {
        "hospedagem": [_hotel("Hotel Fasano Rio de Janeiro", "Av. Vieira Souto, Ipanema, Rio de Janeiro")],
        "aeroporto": [_aero("Aeroporto Internacional do Galeão", "international_airport")],
        "museu": [_candidato_rio("Museu do Amanhã", "amanha", "Museu", "-22.894", "-43.179"), _candidato_rio("Museu de Arte do Rio", "mar", "Museu", "-22.896", "-43.181")],
        "restaurante": [_candidato_rio("Aprazível", "apraz", "Restaurante", "-22.92", "-43.19")],
    }


def _hotel(nome, endereco, lat="-22.95", lon="-43.20"):
    from tests.test_tarefa12_hospedagem_aeroportos import _hotel_do_rio
    return _hotel_do_rio(nome, endereco, lat, lon)


def _aero(nome, tipo):
    from tests.test_tarefa12_hospedagem_aeroportos import _resultado_so_com_tipo_principal
    return _resultado_so_com_tipo_principal(nome, tipo, (tipo, "point_of_interest"))


async def e6(m: Mundo) -> Rel:
    """(6) hotel de lista de ÁREA pelo botão (D9) → cartão do MESMO hotel (o exibido), sem modelo."""
    r = Rel("E6", "D9: hotel da lista de área pelo botão")
    from app.ia.ferramentas import NOME_PESQUISAR
    texto = "Quero um hotel no Leblon."

    async def roteiro(ex):
        await ex(NOME_PESQUISAR, _pesq(categoria="hospedagem", texto="hotel", cidade="Leblon"))
        return _fala_final("Opções no Leblon.", "recomendacao", ["b2", "b1"])      # mostra em ordem diferente da busca

    s1 = await m.falar(texto, roteiro)
    nomes = [l.nome for l in s1.lugares]
    r.confere(len(nomes) == 2 and bool(s1.id_da_lista), f"lista exibida {nomes}")
    s2, modelo = await m.agir(_acao_incluir(s1, 2))
    op = next((o for o in (s2.plano.operacoes if s2.plano else []) if o.tipo == "definir_hospedagem"), None)
    r.confere(modelo.chamadas == 0, "sem chamar o modelo")
    r.confere(op is not None and op.nome_novo == nomes[1], f"cartão do MESMO hotel da posição exibida ({getattr(op, 'nome_novo', None)!r} == {nomes[1]!r})")
    r.confere(bool(s2.plano and s2.plano.pode_executar) and not s2.plano.pergunta, "cartão direto, sem pergunta de escolha")
    if op:
        await m.cena.confirmar(s2.plano.id_da_confirmacao)
        h = m.estado()["hospedagens"]
        r.confere(bool(h) and nomes[1] in (h[0][1] or "") and h[0][4] == "informada", f"banco: {h}")
    _sem_fala_artificial(r, m, [texto])
    return r


async def e7(m: Mundo) -> Rel:
    """(7) Santos Dumont com 'Retirar do roteiro' (D8): o aeroporto achado no 1º turno sobrevive à pergunta; sem busca nova, sem modelo."""
    r = Rel("E7", "D8: Santos Dumont + Retirar do roteiro")
    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
    chamadas = []
    sdu = _aero("Aeroporto Santos Dumont", "airport")
    via = _aero("Aeroporto Santos Dumont", None)
    via._tipos, via._tipo_principal = ["route"], None

    async def pesquisar(_cfg, pedido):
        chamadas.append(pedido)
        return [via] if len(chamadas) == 1 else [sdu]

    m.cena.google = pesquisar                      # substitui o catálogo: 1ª busca devolve só a via, a 2ª o aeroporto
    ferr = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    texto = "Meu voo de volta sai do Santos Dumont às 18h."

    async def roteiro(ex):
        args = {c: None for c in ferr["parameters"]["required"]} | {"categoria": "aeroporto", "texto": "Santos Dumont", "cidade": "Rio de Janeiro"}
        await ex(NOME_PESQUISAR, json.dumps(args))
        await ex(NOME_PROPOR, _prop(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00")))
        return _fala_final("O jantar não cabe. O que prefere?", "esclarecimento")

    from app.ia.assistente import AssistenteServico
    from tests.test_assistente_b2 import _Modelo
    s1 = await AssistenteServico(m.cena.fabrica, m.cena.config, turno=_Modelo(roteiro), pesquisar=pesquisar).conversar(m.mundo.dona, m.mundo.viagem, texto)
    r.confere(len(chamadas) == 2, f"2 buscas (via → aeroporto) = {len(chamadas)}")
    r.confere(bool(s1.plano and s1.plano.opcoes and s1.plano.id_da_pergunta), f"pergunta de encaixe com opções ({getattr(s1.plano, 'codigo', None)!r}, {getattr(s1.plano, 'opcoes', None)})")
    idx = next((i for i, o in enumerate(s1.plano.opcoes) if o.casefold().startswith("retirar")), 0)
    from tests.assistente_bateria.apoio import ModeloProibido
    proibido = ModeloProibido()
    s2 = await AssistenteServico(m.cena.fabrica, m.cena.config, turno=proibido, pesquisar=pesquisar).conversar(m.mundo.dona, m.mundo.viagem, None, _acao_opcao(s1, idx))
    r.confere(len(chamadas) == 2 and proibido.chamadas == 0, "nenhuma busca nova e nenhuma chamada ao modelo")
    r.confere(bool(s2.plano and s2.plano.pode_executar) and s2.plano.codigo != "lugar_desconhecido", f"cartão de saída pelo SDU (codigo={getattr(s2.plano, 'codigo', None)!r})")
    if s2.plano and s2.plano.pode_executar:
        await m.cena.confirmar(s2.plano.id_da_confirmacao)
        est = m.estado()
        r.confere("santos" in str(est["saida"][1] or "").lower() and str(est["saida"][2] or "").startswith("18:00"), f"banco: aeroporto/hora {est['saida']}")
    _sem_fala_artificial(r, m, [texto])
    return r


async def _lista_de_3_museus(m: Mundo, texto="Indica um museu no Rio."):
    from app.ia.ferramentas import NOME_PESQUISAR

    async def roteiro(ex):
        await ex(NOME_PESQUISAR, _pesq(categoria="museu"))
        return _fala_final("Três opções.", "recomendacao", ["b1", "b2", "b3"])

    return await m.falar(texto, roteiro)


async def e8(m: Mundo) -> Rel:
    """Depois de uma lista, 'o primeiro é caro?' é PERGUNTA DE INFORMAÇÃO: deve ir ao modelo, não à pergunta fixa `opcao_sem_verbo`."""
    r = Rel("E8", "'o primeiro é caro?' após lista → modelo (não pergunta fixa)")
    texto = "Indica um museu no Rio."
    await _lista_de_3_museus(m, texto)
    vistas = []

    async def roteiro(ex):
        vistas.append(1)
        return _fala_final("Pelo mapa, é de preço moderado.", "pergunta")

    pergunta = "O primeiro é caro?"
    s = await m.falar(pergunta, roteiro)
    r.confere(bool(vistas), "o MODELO foi chamado (não foi resolvido pela pergunta fixa)")
    r.confere(not (s.plano and s.plano.codigo == "opcao_sem_verbo"), f"não virou `opcao_sem_verbo` (plano={getattr(s.plano, 'codigo', None)!r})")
    r.confere(s.mensagem_do_usuario is not None and s.mensagem_do_usuario.texto_da_mensagem == pergunta, "a pergunta digitada é gravada como fala do usuário (é digitada de verdade)")
    for outra in ("e o segundo?", "quanto custa o segundo", "não, a terceira"):
        vistas.clear()
        await m.falar(outra, roteiro)
        r.confere(bool(vistas), f"'{outra}' também vai ao modelo")
    return r


async def e9(m: Mundo) -> Rel:
    """Depois de uma lista, 'a terceira' (escolha pura, sem verbo) → pergunta fixa `opcao_sem_verbo` com ['Incluir no roteiro','Ver detalhes'], SEM modelo."""
    r = Rel("E9", "'a terceira' após lista → pergunta fixa opcao_sem_verbo")
    from tests.assistente_bateria.apoio import ModeloProibido
    texto = "Indica um museu no Rio."
    s1 = await _lista_de_3_museus(m, texto)
    r.confere(len(s1.lugares) == 3, f"lista com 3 opções ({[l.nome for l in s1.lugares]})")
    proibido = ModeloProibido()
    s2 = await m.cena.servico(proibido).conversar(m.mundo.dona, m.mundo.viagem, "a terceira")
    r.confere(proibido.chamadas == 0, "sem chamar o modelo")
    r.confere(s2.plano is not None and s2.plano.codigo == "opcao_sem_verbo" and s2.plano.opcoes == ["Incluir no roteiro", "Ver detalhes"], f"pergunta fixa com as 2 opções (codigo={getattr(s2.plano, 'codigo', None)!r}, opcoes={getattr(s2.plano, 'opcoes', None)})")
    r.confere(bool(s2.plano and s2.plano.id_da_pergunta), "traz id_da_pergunta (botões = escolher_opcao)")
    # o botão "Incluir no roteiro" é resolvido no servidor (a 3ª da tela) e vira cartão; se precisar do modelo, o roteiro simulado inclui r3
    from app.esquemas.assistente import AcaoEscolherOpcao
    acao = AcaoEscolherOpcao(tipo="escolher_opcao", id_da_pergunta=s2.plano.id_da_pergunta, indice=0, rotulo="Incluir no roteiro")
    s3, modelo = await m.agir(acao, lambda ex: _roteiro_incluir(ex, "r3"))
    r.confere(s3.mensagem_do_usuario is None and bool(s3.plano and s3.plano.pode_executar), f"'Incluir no roteiro' gera o cartão sem fala de usuário (estado={getattr(s3.plano, 'codigo', None)!r})")
    nome3 = s1.lugares[2].nome
    ops = [getattr(o, "nome_novo", None) or getattr(o, "nome_da_parada", None) for o in (s3.plano.operacoes if s3.plano else [])]
    r.confere(any(nome3 in str(x) for x in ops) or (s3.acao_registrada and nome3 in s3.acao_registrada.rotulo), f"é a 3ª opção exibida ({nome3!r}; ops={ops}; chip={getattr(s3.acao_registrada, 'rotulo', None)!r})")
    _sem_fala_artificial(r, m, [texto, "a terceira"])      # "a terceira" foi DIGITADA de verdade: é fala legítima de usuário
    return r


async def e10(m: Mundo) -> Rel:
    """P8: 'chego às 7h' num dia que já começa depois (nada a ajustar) → cartão só com a hora do voo; sucesso: 'Pronto! O horário do voo foi registrado no seu planejamento.'"""
    r = Rel("E10", "P8: só registrar a hora do voo → mensagem natural")
    from app.ia.ferramentas import NOME_PROPOR
    texto = "Meu voo de ida chega às 7h."

    async def roteiro(ex):
        await ex(NOME_PROPOR, _prop(_item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="07:00")))
        return _fala_final("ok", "alteracao")

    s = await m.falar(texto, roteiro)
    r.confere(bool(s.plano and s.plano.pode_executar) and not s.plano.pergunta, f"cartão direto, sem pergunta (codigo={getattr(s.plano, 'codigo', None)!r})")
    r.confere(any("hora" in (x or "").lower() or "voo" in (x or "").lower() for x in (s.avisos or [])) or bool(s.plano.avisos), f"aviso no cartão: {s.plano.avisos if s.plano else None}")
    tipos = sorted({o.tipo for o in (s.plano.operacoes if s.plano else [])})
    r.confere(tipos == ["definir_aeroporto_chegada"], f"só o registro da hora do voo ({tipos})")
    res = await m.cena.confirmar(s.plano.id_da_confirmacao)
    r.confere(res.mensagem.startswith("Pronto! O horário do voo foi registrado no seu planejamento."), f"mensagem P8 ({res.mensagem[:90]!r})")
    est = m.estado()
    r.confere(str(est["chegada"][2] or "").startswith("07:00"), f"hora_de_chegada gravada {est['chegada'][2]!r}")
    _sem_fala_artificial(r, m, [texto])
    return r


CENARIOS = {"E1": (e1, None), "E2": (e2, None), "E3": (e3, None), "E4": (e4, None), "E5": (e5, "e5"), "E5G": (e5g, None), "E6": (e6, "e6"), "E7": (e7, None), "E8": (e8, None), "E9": (e9, None), "E10": (e10, None)}


def _catalogo(cid):
    if cid in ("E5", "E5G"):
        return _catalogo_e5()
    if cid == "E6":
        return {"hospedagem": [_hotel("Janeiro Hotel", "Av. Delfim Moreira, Leblon, Rio de Janeiro"), _hotel("Ritz Leblon Hotel", "Av. Ataulfo de Paiva, Leblon, Rio de Janeiro")]}
    return {"museu": [_candidato_rio("Museu do Amanhã", "amanha", "Museu", "-22.894", "-43.179"), _candidato_rio("Museu de Arte do Rio", "mar", "Museu", "-22.896", "-43.181"),
                      _candidato_rio("Museu Histórico Nacional", "mhn", "Museu", "-22.905", "-43.169")]}


async def principal(ids, manter):
    saidas = []
    for cid in ids:
        fn, _ = CENARIOS[cid]
        try:
            rel = await _com_mundo(_catalogo(cid), fn, manter)
        except Exception as erro:
            import traceback
            q = traceback.extract_tb(erro.__traceback__)[-1]
            rel = Rel(cid, "ERRO"); rel.falhas.append(f"{type(erro).__name__}: {str(erro)[:200]} @ {q.filename.split('/')[-1]}:{q.lineno}")
        saidas.append(rel)
    return saidas


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("VIAGEN_BATERIA_B") != "sim" or os.environ.get("VIAGEN_BATERIA_B_BANCO") != a.BANCO:
        print("Defina VIAGEN_BATERIA_B=sim e VIAGEN_BATERIA_B_BANCO=viagen_auditoria."); return 2
    ids = argv[argv.index("--cenarios") + 1].split(",") if "--cenarios" in argv else list(CENARIOS)
    antes = contagens()
    saidas = asyncio.run(principal(ids, "--manter" in argv))
    depois = contagens()
    sobra = {t: (antes[t], depois[t]) for t in antes if antes[t] != depois[t]}
    print("\nRESÍDUO (todas as tabelas, antes→depois):", "NENHUM (0)" if not sobra else sobra)
    if sobra and "--manter" not in argv:
        return 3
    for r in saidas:
        print(f"\n[{r.cid}] {r.titulo}: {'OK' if not r.falhas else 'FALHOU'}")
        for x in r.ok:
            print("   ✔", x)
        for x in r.falhas:
            print("   ✘", x)
        for x in r.notas:
            print("   ·", x)
    return 1 if any(r.falhas for r in saidas) else 0


if __name__ == "__main__":
    sys.exit(main())
