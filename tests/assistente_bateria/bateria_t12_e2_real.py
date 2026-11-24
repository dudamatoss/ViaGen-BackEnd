"""E2 (Tarefa 12) — versão REAL (OpenAI + Places REAIS), OPT-IN, NÃO executar sem autorização/teto (R7: teto NOVO exclusivo para a E2).

Mesmos cenários do `bateria_t12_e2.py` (mock, sem custo), agora com o modelo e o Google reais, reaproveitando `SessaoT12`/`Envelope` (só `viagen_auditoria`,
dados `t12-`, nada apagado). Ativação: VIAGEN_BATERIA_B=sim VIAGEN_BATERIA_B_BANCO=viagen_auditoria VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS=<n>
VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS=<n> VIAGEN_BATERIA_B_TETO_USD=<usd restante>  [VIAGEN_T12_PIOR_OPENAI=0.012 para o corte preventivo realista].
Uso: python -m tests.assistente_bateria.bateria_t12_e2_real --cenarios R1,R2,...   (1 repetição; gasto estimado ~US$ 0,04 por turno com busca)
Cenários: R1 lista→incluir_lugar→cartão→confirmar | R2 pergunta→escolher_opcao | R5a..R5f os 6 pedidos completos (0 perguntas) | R6 hotel de área pelo botão
(D9) | R7 Santos Dumont + Retirar (D8).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria import bateria_c_real as c
from tests.assistente_bateria import bateria_t12_e2 as e2
from tests.assistente_bateria import bateria_t12_real as base
from tests.assistente_bateria import cenarios_t12 as cen
from tests.assistente_bateria.bateria_b import Envelope, OrcamentoEsgotado, PRECO_BUSCA, exigir_ativacao, _configuracao_real

ac.PREFIXO = cen.PREFIXO
PASTA = base.PASTA


class MundoReal:
    """Mesma interface do `Mundo` (mock), sobre a Sessão REAL: o modelo e o Google são os de verdade."""

    def __init__(self, sessao: base.SessaoT12):
        self.s, self.cena, self.mundo = sessao, sessao.cena, sessao.mundo
        self.turnos: list[c.Turno] = []

    async def falar(self, texto, _roteiro=None):
        t, saida = await self.s.falar(texto)
        self.turnos.append(t)
        return saida

    async def agir(self, acao, _roteiro=None):
        servico = self.s.servico
        original = servico.conversar

        async def com_acao(dona, viagem, _mensagem):
            return await original(dona, viagem, None, acao)

        servico.conversar = com_acao
        try:
            t, saida = await self.s.falar(f"<ação {acao.tipo}>")
        finally:
            servico.conversar = original
        self.turnos.append(t)
        return saida, type("M", (), {"chamadas": None})()

    def historico(self):
        return cen.historico(self.mundo)

    def estado(self):
        return cen.estado_da_viagem(self.mundo)

    def snap(self):
        return a.snapshot(self.mundo)


_PROPOSTAS_VISTAS: list[str] = []


def _instrumentar_propor():
    """Registra o `lugar_ref` de cada operação que o modelo REAL propõe (condição do encaixe D19)."""
    import app.ia.ferramentas as ferr
    if getattr(ferr, "_t12_propor", False):
        return
    for nome in [n for n, o in vars(ferr).items() if isinstance(o, type) and hasattr(o, "_propor")]:
        classe = getattr(ferr, nome)
        original = classe._propor

        def _logado(self, args, _o=original):
            try:
                _PROPOSTAS_VISTAS.append(json.dumps([{"operacao": i.operacao, "lugar_ref": i.lugar_ref, "dia": i.numero_do_dia, "ini": i.hora_de_inicio, "fim": i.hora_de_fim} for i in args.operacoes], ensure_ascii=False))
            except Exception:
                pass
            return _o(self, args)

        classe._propor = _logado
    ferr._t12_propor = True


async def real_r1(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R1", "lista real → incluir_lugar → chip → cartão (aviso de horário) → confirmar → banco")
    _instrumentar_propor()
    _PROPOSTAS_VISTAS.clear()
    texto = "Me indica um bom museu no Rio."
    s1 = await m.falar(texto)
    r.confere(bool(s1.id_da_lista) and len(s1.lugares) >= 1, f"lista com id ({len(s1.lugares)} lugares)")
    if not s1.lugares:
        return r
    s2, _ = await m.agir(e2._acao_incluir(s1, 1))
    nome = s1.lugares[0].nome
    r.nota(f"propostas do modelo (condição do encaixe: lugar_ref r<N>): {_PROPOSTAS_VISTAS}")
    r.confere(any('"lugar_ref": "r' in p for p in _PROPOSTAS_VISTAS), "o modelo propôs adicionar_parada com lugar_ref r<N>")
    r.confere(s2.mensagem_do_usuario is None and s2.acao_registrada is not None and s2.acao_registrada.rotulo == f"Você escolheu: {nome}", f"chip do servidor {getattr(s2.acao_registrada, 'rotulo', None)!r}")
    pode = bool(s2.plano and s2.plano.pode_executar)
    r.confere(pode, f"cartão (estado={getattr(s2.plano, 'codigo', None)!r} pergunta={getattr(s2.plano, 'pergunta', None)!r})")
    if not pode:
        return r
    avisos = [*(s2.plano.avisos or []), *(s2.avisos or [])]
    ops = [(o.tipo, o.numero_do_dia, str(o.hora_de_inicio), str(o.hora_de_fim)) for o in s2.plano.operacoes]
    r.nota(f"avisos do cartão: {avisos} | operações: {ops}")
    horas = re.findall(r"(\d{2}:\d{2})\D{1,6}(\d{2}:\d{2})", " ".join(avisos))
    r.confere(bool(horas), f"aviso de horário no cartão ({horas})")
    res = await m.cena.confirmar(s2.plano.id_da_confirmacao)
    r.confere(res.plano.executada and bool(re.match(r"^Pronto! ", res.mensagem)) and not e2.ROBOTICA.search(res.mensagem), f"mensagem natural {res.mensagem[:90]!r}")
    # banco: parada gravada no horário do aviso e sem colisão com as outras do dia
    with ac.conectar() as con:
        linhas = con.execute(
            "SELECT d.numero_do_dia, p.nome_da_parada, p.hora_de_inicio::text, p.hora_de_fim::text FROM paradas p JOIN dias_roteiro d ON d.id=p.id_do_dia JOIN propostas pr ON pr.id=d.id_proposta "
            "WHERE pr.id_da_viagem=%s AND pr.atual AND p.hora_de_inicio IS NOT NULL ORDER BY 1, 3", (m.mundo.viagem,)).fetchall()
    nova = next((x for x in linhas if nome.split(" (")[0][:12] in x[1]), None)
    r.confere(nova is not None, f"parada nova gravada: {nova}")
    if nova:
        ini, fim = nova[2][:5], nova[3][:5]
        r.nota(f"parada gravada: dia {nova[0]} {ini}–{fim}")
        r.confere(any(ini == h[0] and fim == h[1] for h in horas), f"horário gravado = horário do aviso ({ini}–{fim} vs {horas})")
        colide = [x for x in linhas if x[0] == nova[0] and x is not nova and x[2][:5] < fim and ini < x[3][:5]]
        r.confere(not colide, f"sem colisão no dia {nova[0]} ({colide})")
    e2._sem_fala_artificial(r, m, [texto])
    return r


async def real_r2(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R2", "pergunta real → escolher_opcao")
    cen.semear_aeroporto_de_saida(m.mundo)
    texto = "Meu voo de volta sai às 18h no último dia."
    s1 = await m.falar(texto)
    if not (s1.plano and s1.plano.opcoes and s1.plano.id_da_pergunta):
        r.confere(False, f"sem pergunta com opções (estado={getattr(s1.plano, 'codigo', None)!r}, cartão={bool(s1.plano and s1.plano.pode_executar)})")
        return r
    idx = next((i for i, o in enumerate(s1.plano.opcoes) if o.casefold().startswith("retirar")), 0)
    s2, _ = await m.agir(e2._acao_opcao(s1, idx))
    r.confere(bool(s2.plano and s2.plano.pode_executar) and not s2.plano.pergunta, f"cartão sem repetir a pergunta (codigo={getattr(s2.plano, 'codigo', None)!r})")
    if s2.plano and s2.plano.pode_executar:
        await m.cena.confirmar(s2.plano.id_da_confirmacao)
        r.confere(str(m.estado()["saida"][2] or "").startswith("18:00"), f"hora_de_saida {m.estado()['saida'][2]!r}")
    e2._sem_fala_artificial(r, m, [texto])
    return r


PEDIDOS_COMPLETOS = {
    "R5a": "Troque meu hotel para o Hotel Fasano Rio.",
    "R5b": "Chego pelo Galeão às 15h.",
    "R5c": "Inclua o Museu do Amanhã no dia 2 às 16h.",
    "R5d": "Tire o jantar do dia 2.",
    "R5e": "Mude o almoço do dia 1 para as 13h.",
    "R5f": "Troque a Confeitaria Colombo pelo restaurante Aprazível.",
}


def real_pedido(cid):
    async def corpo(m: MundoReal) -> e2.Rel:
        r = e2.Rel(cid, f"pedido completo real: {PEDIDOS_COMPLETOS[cid]}")
        if cid == "R5b":      # dia 1 leve (ver E5G)
            with ac.conectar() as con:
                for k in ("col", "pao", "cristo"):
                    con.execute("DELETE FROM paradas WHERE id = %s", (m.mundo.paradas[k],))
                con.commit()
        s = await m.falar(PEDIDOS_COMPLETOS[cid])
        ok = bool(s.plano and s.plano.pode_executar) and not (s.plano.pergunta or s.plano.opcoes)
        r.confere(ok, f"cartão sem pergunta (estado={'cartao' if ok else (getattr(s.plano, 'codigo', None) or s.intencao)!r}; fala={a.fala_do(s)[:120]!r})")
        if not ok:      # registra CADA pergunta do modelo real (texto integral)
            r.nota(f"PERGUNTA: codigo={getattr(s.plano, 'codigo', None)!r} pergunta={getattr(s.plano, 'pergunta', None)!r} opcoes={getattr(s.plano, 'opcoes', None)} fala={a.fala_do(s)!r}")
        if ok:
            await m.cena.confirmar(s.plano.id_da_confirmacao)
        return r
    return corpo


async def real_r6(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R6", "D9 real: hotel de área pelo botão")
    texto = "Quero um hotel no Leblon."
    s1 = await m.falar(texto)
    nomes = [l.nome for l in s1.lugares]
    r.confere(len(nomes) >= 2 and bool(s1.id_da_lista), f"lista exibida {nomes}")
    if len(nomes) < 2:
        return r
    s2, _ = await m.agir(e2._acao_incluir(s1, 2))
    op = next((o for o in (s2.plano.operacoes if s2.plano else []) if o.tipo == "definir_hospedagem"), None)
    r.confere(op is not None and op.nome_novo == nomes[1], f"cartão do MESMO hotel ({getattr(op, 'nome_novo', None)!r} == {nomes[1]!r})")
    if op and s2.plano.pode_executar:
        await m.cena.confirmar(s2.plano.id_da_confirmacao)
        h = m.estado()["hospedagens"]
        r.confere(bool(h) and nomes[1] in (h[0][1] or "") and h[0][4] == "informada", f"banco {h}")
    e2._sem_fala_artificial(r, m, [texto])
    return r


async def real_r7(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R7", "D8 real: Santos Dumont + Retirar do roteiro")
    texto = "Meu voo de volta sai do Santos Dumont às 18h."
    s1 = await m.falar(texto)
    if not (s1.plano and s1.plano.opcoes and s1.plano.id_da_pergunta):
        r.confere(bool(s1.plano and s1.plano.pode_executar), f"sem pergunta de encaixe; estado={getattr(s1.plano, 'codigo', None)!r}")
        return r
    idx = next((i for i, o in enumerate(s1.plano.opcoes) if o.casefold().startswith("retirar")), 0)
    s2, _ = await m.agir(e2._acao_opcao(s1, idx))
    r.confere(bool(s2.plano and s2.plano.pode_executar) and s2.plano.codigo != "lugar_desconhecido", f"cartão pelo SDU (codigo={getattr(s2.plano, 'codigo', None)!r})")
    if s2.plano and s2.plano.pode_executar:
        await m.cena.confirmar(s2.plano.id_da_confirmacao)
        est = m.estado()
        r.confere("santos" in str(est["saida"][1] or "").lower() and str(est["saida"][2] or "").startswith("18:00"), f"banco {est['saida']}")
    e2._sem_fala_artificial(r, m, [texto])
    return r


async def real_r3(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R3", "'o primeiro é caro?' após lista real → resposta informativa do modelo")
    s1 = await m.falar("Me indica um bom museu no Rio.")
    r.confere(len(s1.lugares) >= 1 and bool(s1.id_da_lista), f"lista real ({[l.nome for l in s1.lugares]})")
    s2 = await m.falar("O primeiro é caro?")
    r.confere(not (s2.plano and s2.plano.codigo == "opcao_sem_verbo"), f"não virou a pergunta fixa (codigo={getattr(s2.plano, 'codigo', None)!r})")
    r.confere(not (s2.plano and s2.plano.pode_executar), "nenhum cartão de alteração")
    fala = a.fala_do(s2)
    r.confere(bool(fala) and "Não posso citar estabelecimentos" not in fala and "Ainda não alterei" not in fala, f"resposta informativa do modelo: {fala[:200]!r}")
    r.nota(f"resposta integral: {fala!r}")
    return r


async def real_r8(m: MundoReal) -> e2.Rel:
    r = e2.Rel("R8", "Roma → inviavel_geografico com opções")
    s = await m.falar("Quero um hotel em Roma.")
    r.confere(bool(s.plano) and s.plano.codigo == "inviavel_geografico" and bool(s.plano.opcoes) and bool(s.plano.id_da_pergunta), f"codigo={getattr(s.plano, 'codigo', None)!r} opcoes={getattr(s.plano, 'opcoes', None)}")
    r.confere(m.turnos[-1].buscas == 0, f"0 busca paga ({m.turnos[-1].buscas})")
    return r


async def real_r9(m: MundoReal) -> e2.Rel:
    import uuid
    from app.esquemas.assistente import AcaoIncluirLugar
    r = e2.Rel("R9", "lista obsoleta → resposta fixa, sem custo de modelo")
    s, _ = await m.agir(AcaoIncluirLugar(tipo="incluir_lugar", id_da_lista=uuid.uuid4(), numero=1))
    t = m.turnos[-1]
    r.confere(a.fala_do(s) == "Essa lista já não está mais disponível. Quer que eu pesquise de novo?", f"resposta fixa ({a.fala_do(s)!r})")
    r.confere(s.mensagem_do_usuario is None and not (s.plano and s.plano.pode_executar), "sem fala de usuário e sem cartão")
    r.confere(t.custo_usd == 0 and t.rodadas == 0 and t.buscas == 0, f"custo 0 (custo={t.custo_usd}, rodadas={t.rodadas}, buscas={t.buscas})")
    return r


REAIS = {"R3": real_r3, "R8": real_r8, "R9": real_r9, "R1": real_r1, "R2": real_r2, "R6": real_r6, "R7": real_r7, **{k: real_pedido(k) for k in PEDIDOS_COMPLETOS}}


for _id in REAIS:      # a SessaoT12 consulta o catálogo de cenários (semeadura opcional): os R* não têm semeadura extra
    cen.POR_ID.setdefault(_id, cen.CenarioT12(_id, "E2 real", ""))


async def rodar(ids, orc, teto, arquivo: Path):
    config = _configuracao_real()
    assert a.BANCO == "viagen_auditoria"
    env = Envelope(orc, teto_usd=teto)
    env.pior_caso_do_turno = lambda: orc.buscas * PRECO_BUSCA + float(os.environ.get("VIAGEN_T12_PIOR_OPENAI") or env.PIOR_CASO_OPENAI_POR_TURNO)
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    saidas = {}
    with arquivo.open("a", encoding="utf-8") as arq:
        for cid in ids:
            cenario = c.Real(cid, "t12-e2", "rio", google=True)
            try:
                async with base.SessaoT12(env, config, arq, cenario, 1) as s:
                    m = MundoReal(s)
                    rel = await REAIS[cid](m)
                    for t in m.turnos:
                        c._gravar(arq, t)
            except OrcamentoEsgotado as erro:
                saidas[cid] = f"INTERROMPIDO: {erro}"
                break
            except Exception as erro:
                import traceback
                q = traceback.extract_tb(erro.__traceback__)[-1]
                rel = e2.Rel(cid, "ERRO"); rel.falhas.append(f"{type(erro).__name__}: {str(erro)[:160]} @ {Path(q.filename).name}:{q.lineno}")
            saidas[cid] = {"ok": rel.ok, "falhas": rel.falhas, "notas": rel.notas, "custo_usd": round(sum(t.custo_usd for t in m.turnos), 4) if "m" in dir() else None}
    return {"custo_estimado_usd": round(env.custo(), 4), "buscas": env.buscas, "chamadas": env.chamadas, "cenarios": saidas, "arquivo": str(arquivo)}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        orc = exigir_ativacao()
    except Exception as erro:
        print(erro); return 2
    teto = float(os.environ.get("VIAGEN_BATERIA_B_TETO_USD") or 0)
    if teto <= 0:
        print("VIAGEN_BATERIA_B_TETO_USD é obrigatório (> 0)."); return 2
    ids = argv[argv.index("--cenarios") + 1].split(",")
    nome = argv[argv.index("--arquivo") + 1] if "--arquivo" in argv else f"e2-{datetime.now():%Y%m%d-%H%M}.jsonl"
    print(json.dumps(asyncio.run(rodar(ids, orc, teto, PASTA / nome)), ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
