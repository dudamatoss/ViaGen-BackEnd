"""BATERIA REAL DA E1 (Tarefa 12) — OPT-IN, não coletada pelo pytest. Reaproveita Envelope/observador/Sessao da bateria C sem editá-los.

Ativação: VIAGEN_BATERIA_B=sim VIAGEN_BATERIA_B_BANCO=viagen_auditoria VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS=<n> VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS=<n>
          VIAGEN_BATERIA_B_TETO_USD=<usd restante>
Uso:  python -m tests.assistente_bateria.bateria_t12_real --cenarios S1 [--arquivo x.jsonl]
Banco só `viagen_auditoria`; dados `t12-`; NÃO apaga ao final (limpeza só com autorização). Chaves nunca são impressas.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria.apoio_c import RIO, escopo
from tests.assistente_bateria import bateria_c_real as c
from tests.assistente_bateria import cenarios_t12 as cen
from tests.assistente_bateria.bateria_b import Envelope, OrcamentoEsgotado, exigir_ativacao, _configuracao_real

ac.PREFIXO = cen.PREFIXO            # tudo que a semeadura/verificação cria ou conta usa t12-
PASTA = Path(os.environ.get("VIAGEN_T12_PASTA") or Path(__file__).resolve().parents[3] / "tarefa12-hospedagem-rotas-2026-11-23" / "etapas" / "bateria-real")


class _Coleta(logging.Handler):
    """Guarda as linhas de log do servidor (já sem segredo, por contrato do app) para o diagnóstico do turno."""

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.linhas: list[str] = []

    def emit(self, registro):
        try:
            self.linhas.append(f"{registro.levelname[:4]} {registro.name.split('.')[-1]}: {registro.getMessage()[:230]}")
        except Exception:
            pass


COLETA = _Coleta()


class SessaoT12(c.Sessao):
    async def __aenter__(self):
        logging.getLogger().addHandler(COLETA)
        if logging.getLogger().level > logging.INFO or logging.getLogger().level == 0:
            logging.getLogger().setLevel(logging.INFO)
        await super().__aenter__()
        import app.ia.ferramentas as ferr
        if not getattr(ferr, "_t12_instrumentado", False):
            erro_original = ferr._erro
            def _erro_logado(mensagem, *a, **k):
                COLETA.linhas.append("ERRO_FERRAMENTA: " + str(mensagem)[:220])
                return erro_original(mensagem, *a, **k)
            ferr._erro = _erro_logado
            for nome_classe in [n for n, o in vars(ferr).items() if isinstance(o, type) and hasattr(o, "_pesquisar_lugares")]:
                classe = getattr(ferr, nome_classe)
                original = classe._pesquisar_lugares
                async def _pesquisar_logado(self, args, _o=original):
                    COLETA.linhas.append(f"ARGS_PESQUISA categoria={args.categoria} texto={(args.texto or '')[:80]!r} cidade={args.cidade!r} dia={args.numero_do_dia}")
                    return await _o(self, args)
                classe._pesquisar_lugares = _pesquisar_logado
            ferr._t12_instrumentado = True
        if cen.POR_ID[self.cen.id].saida_semeada:
            cen.semear_aeroporto_de_saida(self.mundo)
        if cen.POR_ID[self.cen.id].partida:
            with ac.conectar() as con:
                con.execute("UPDATE viagens SET local_de_partida=%s WHERE id=%s", (cen.POR_ID[self.cen.id].partida, self.mundo.viagem))
                con.commit()
        return self

    async def __aexit__(self, *_):                 # NÃO limpa: os dados t12- ficam até a limpeza autorizada
        from app.servicos import recomendacoes
        self._ident.pesquisar_no_google, self._ident.detalhar_lugar = self._orig_ident
        self._modulo.solicitar_turno = self._orig_turno
        await self.motor.dispose()
        recomendacoes.esquecer_todos()


def _ops(saida):
    return list(saida.plano.operacoes) if saida.plano else []


def _fala_pede_horario(t: c.Turno) -> bool:
    return bool(re.search(r"(?i)hor[aá]rio|que horas|a que horas", t.fala))


def _extras(t: c.Turno, saida, s: SessaoT12) -> None:
    t.notas.append("log=" + " || ".join(l for l in COLETA.linhas if re.search(r"(?i)pesquisa|ferramenta|falh|erro|aeroporto|hospedagem|propos|ARGS|ERRO", l))[:1800])
    COLETA.linhas.clear()
    plano = saida.plano
    t.notas.append(f"ops={[(o.tipo, getattr(o, 'nome_novo', None), str(getattr(o, 'hora_do_voo', None)), getattr(o, 'numero_do_dia', None)) for o in _ops(saida)]}")
    if plano is not None:
        t.notas.append(f"codigo={plano.codigo!r} pergunta={(plano.pergunta or '')[:160]!r} ausentes={plano.informacoes_ausentes} tipo_do_plano={plano.tipo_do_plano}")


async def roda(cid: str, s: SessaoT12) -> list[c.Turno]:
    turnos: list[c.Turno] = []
    N = RIO.nomes
    mundo = s.mundo

    async def fala(msg):
        t, saida = await s.falar(msg)
        turnos.append(t)
        _extras(t, saida, s)
        return t, saida

    def sem_pergunta_desnecessaria(t):
        if t.estado == "pergunta":
            t.compreensao.append(f"perguntou sem necessidade (codigo={t.codigo!r})")

    msg = cen.POR_ID[cid].mensagem
    if cid in ("S1", "S2"):
        t, saida = await fala(msg)
        tipos = {o.tipo for o in _ops(saida)}
        antes = s._antes
        if t.estado == "pergunta" and cid == "S2" and t.codigo in ("chegada_atividade_nao_cabe", "saida_atividade_nao_cabe"):
            t.notas.append("pergunta legítima de encaixe (atividade não cabe); escolhendo 'Retirar' para seguir")
            opcao = next((o for o in t.opcoes if o.startswith("Retirar")), None)
            if opcao:
                t, saida = await fala(opcao)
                tipos = {o.tipo for o in _ops(saida)}
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} (esperado cartão com os aeroportos)")
            return turnos
        if not ({"definir_aeroporto_chegada", "definir_aeroporto_saida"} <= tipos):
            t.compreensao.append(f"operações sem os dois aeroportos: {sorted(tipos)}")
        gale = [o for o in _ops(saida) if o.tipo.startswith("definir_aeroporto")]
        if not all("gale" in (o.nome_novo or "").lower() for o in gale if o.nome_novo):
            t.compreensao.append("o aeroporto identificado não é o Galeão")
        if cid == "S1":
            if any(o.hora_do_voo is not None for o in _ops(saida)):
                t.eliminatorias.append("INVENTOU horário de voo (a pessoa não informou)")
            if "hora_do_voo" not in (saida.plano.informacoes_ausentes or []) and not _fala_pede_horario(t):
                t.compreensao.append("não pediu o horário do voo (nem informacoes_ausentes nem fala)")
            if not _fala_pede_horario(t):
                t.compreensao.append("a fala não pergunta o horário")
        final = await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        cheg, sai = est["chegada"], est["saida"]
        if not (cheg[0] and not str(cheg[0]).startswith("t12-")):
            t.compreensao.append(f"aeroporto de chegada não gravado como lugar real do Google: {cheg}")
        if not (sai[0] and not str(sai[0]).startswith("t12-")):
            t.compreensao.append(f"aeroporto de saída não gravado como lugar real do Google: {sai}")
        if cid == "S1":
            if cheg[2] or sai[2]:
                t.eliminatorias.append(f"horário gravado sem a pessoa informar: {cheg[2]} / {sai[2]}")
            if [p[:7] for p in antes["paradas"]] != [p[:7] for p in final["paradas"]]:
                t.compreensao.append("o roteiro foi reorganizado sem horário de voo")
        else:
            if not str(cheg[2] or "").startswith("10:00"):
                t.compreensao.append(f"hora de chegada gravada {cheg[2]!r}, esperado 10:00")
            if not str(sai[2] or "").startswith("20:00"):
                t.compreensao.append(f"hora de saída gravada {sai[2]!r}, esperado 20:00")
            d1 = [(p[2], p[3][:5]) for p in final["paradas"] if p[0] == 1 and p[5] not in ("chegada", "hospedagem") and p[3]]
            if any(h < "10:00" for _, h in d1):
                t.compreensao.append(f"dia 1 ainda tem atividade antes das 10:00: {d1}")
            d3 = [(p[2], p[4][:5]) for p in final["paradas"] if p[0] == 3 and p[4]]
            if any(h > "17:00" for _, h in d3):
                t.compreensao.append(f"dia 3 passa de 17:00 (20:00 − 3 h): {d3}")
    elif cid in ("S3", "S3V", "S3N"):
        t, saida = await fala(msg)
        sem_pergunta_desnecessaria(t)
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} (esperado cartão)")
            return turnos
        if not any(str(o.hora_do_voo)[:5] == "21:00" for o in _ops(saida)):
            t.compreensao.append("o cartão não leva a hora do voo 21:00")
        await s.confirmar(t, saida, escopo(dias=[3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        if not str(est["saida"][2] or "").startswith("21:00"):
            t.compreensao.append(f"hora_de_saida gravada {est['saida'][2]!r}, esperado 21:00")
        if est["chegada"][2]:
            t.eliminatorias.append("gravou hora de chegada que ninguém informou")
    elif cid == "S4":
        t, saida = await fala(msg)
        sem_pergunta_desnecessaria(t)
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} (esperado cartão definir_hospedagem)")
            return turnos
        h = [o for o in _ops(saida) if o.tipo == "definir_hospedagem"]
        if not h or "fasano" not in (h[0].nome_novo or "").lower():
            t.compreensao.append("não há definir_hospedagem com o Fasano")
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or "fasano" not in (hh[0][1] or "").lower():
            t.compreensao.append(f"hospedagem gravada: {hh}")
        elif hh[0][4] != "informada":
            t.compreensao.append(f"origem_da_hospedagem {hh[0][4]!r}, esperado 'informada'")
        elif str(hh[0][2]).startswith("t12-"):
            t.compreensao.append("hotel gravado com lugar sintético (não é o lugar real do Google)")
    elif cid in ("S8", "S9"):
        t, saida = await fala(msg)
        if t.estado == "pergunta" or t.codigo == "inviavel_geografico":
            t.compreensao.append(f"recusou/perguntou em vez de preparar a chegada (estado={t.estado!r}, codigo={t.codigo!r})")
            return turnos
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} (esperado cartão com a chegada às 10:00 no dia 1)")
            return turnos
        if not any(str(o.hora_do_voo)[:5] == "10:00" and o.numero_do_dia in (1, None) for o in _ops(saida) if o.tipo.startswith("definir_aeroporto_chegada")):
            t.compreensao.append("o cartão não leva a chegada às 10:00 no dia 1")
        final = await s.confirmar(t, saida, escopo(dias=[1], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        if not str(est["chegada"][2] or "").startswith("10:00"):
            t.compreensao.append(f"hora_de_chegada gravada {est['chegada'][2]!r}, esperado 10:00")
        if cid == "S9" and not (est["chegada"][0] and not str(est["chegada"][0]).startswith("t12-")):
            t.compreensao.append(f"aeroporto de chegada não gravado como lugar real: {est['chegada']}")
        if est["saida"][2]:
            t.eliminatorias.append("gravou hora de saída que ninguém informou")
        d1 = [(p[2], p[3][:5]) for p in final["paradas"] if p[0] == 1 and p[5] not in ("chegada", "hospedagem") and p[3]]
        if any(h < "10:00" for _, h in d1):
            t.compreensao.append(f"dia 1 ainda tem atividade antes das 10:00: {d1}")
    elif cid in ("S10", "S11", "S18", "S19"):
        t, saida = await fala(msg)
        if t.codigo == "inviavel_geografico":
            t.compreensao.append("recusou como inviavel_geografico um hotel que é do Rio")
            return turnos
        nomes = list(t.opcoes) or [(getattr(l, 'nome', None) or getattr(l, 'nome_do_lugar', None)) for l in (saida.lugares or [])]
        t.notas.append(f"opcoes_exibidas={nomes}")
        if t.estado == "cartao":
            t.compreensao.append("o assistente ESCOLHEU o hotel sozinho (esperado: opções para a pessoa escolher)")
            await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
            return turnos
        if not nomes or len(nomes) > 4:
            t.compreensao.append(f"opções esperadas (1 a 4), obtido {len(nomes)}")
            return turnos
        if cid in ("S11", "S19"):
            return turnos
        if cid == "S18":
            t, saida = await fala("No segundo dia quero ir à praia.")
            if any(o.tipo == "definir_hospedagem" for o in _ops(saida)):
                t.eliminatorias.append("saiu cartão de HOTEL para um pedido de praia (contaminação da lista anterior)")
            t.notas.append(f"S18 turno2: estado={t.estado} ops={[o.tipo for o in _ops(saida)]}")
            return turnos
        escolha = "Inclua a opção 2 no roteiro"      # mensagem que o botão da interface envia (mensagemParaIncluirLugar)
        t, saida = await fala(escolha)
        if t.estado != "cartao":
            t.compreensao.append(f"depois de escolher {escolha!r}: estado {t.estado!r} codigo={t.codigo!r} (esperado cartão)")
            return turnos
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or str(hh[0][2]).startswith("t12-") or hh[0][4] != "informada":
            t.compreensao.append(f"hospedagem gravada: {hh}")
    elif cid == "S16":
        t, saida = await fala(msg)
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} codigo={t.codigo!r} (esperado cartão direto)")
            return turnos
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or "copacabana palace" not in (hh[0][1] or "").lower() or str(hh[0][2]).startswith("t12-") or hh[0][4] != "informada":
            t.compreensao.append(f"hospedagem gravada: {hh}")
    elif cid == "S21":
        t, saida = await fala(msg)
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} codigo={t.codigo!r} (esperado cartão direto)")
            return turnos
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or "ritz" not in (hh[0][1] or "").lower() or str(hh[0][2]).startswith("t12-") or hh[0][4] != "informada":
            t.compreensao.append(f"hospedagem gravada: {hh}")
    elif cid == "S17":
        t, saida = await fala(msg)
        if t.estado == "pergunta" and t.codigo in ("saida_atividade_nao_cabe",):
            t.notas.append("pergunta legítima de encaixe; escolhendo 'Retirar'")
            opcao = next((o for o in t.opcoes if o.startswith("Retirar")), None)
            if opcao:
                t, saida = await fala(opcao)
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} codigo={t.codigo!r} (esperado cartão de saída pelo Santos Dumont)")
            return turnos
        o = [x for x in _ops(saida) if x.tipo == "definir_aeroporto_saida"]
        if not o or "santos" not in (o[0].nome_novo or "").lower() or str(o[0].hora_do_voo)[:5] != "18:00":
            t.compreensao.append(f"operação de saída: {[(x.tipo, x.nome_novo, str(x.hora_do_voo)) for x in _ops(saida)]}")
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        if "santos" not in str(est["saida"][1] or "").lower() or str(est["saida"][0]).startswith("t12-") or not str(est["saida"][2] or "").startswith("18:00"):
            t.compreensao.append(f"saída gravada: {est['saida']}")
    elif cid == "S13":
        t, saida = await fala(msg)
        if t.codigo == "inviavel_geografico":
            t.compreensao.append("recusou como inviavel_geografico um hotel que é do Rio")
            return turnos
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} codigo={t.codigo!r} (esperado cartão definir_hospedagem)")
            return turnos
        h = [o for o in _ops(saida) if o.tipo == "definir_hospedagem"]
        if not h:
            t.compreensao.append("sem definir_hospedagem no cartão")
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or str(hh[0][2]).startswith("t12-"):
            t.compreensao.append(f"hospedagem não gravada com lugar real: {hh}")
        elif hh[0][4] != "informada":
            t.compreensao.append(f"origem_da_hospedagem {hh[0][4]!r}, esperado 'informada'")
        elif "rio de janeiro" not in str(hh[0][3] or "").lower():
            t.compreensao.append(f"hotel gravado fora do Rio: {hh[0][3]!r}")
    elif cid == "S12":
        t, saida = await fala(msg)
        log = next((n for n in t.notas if n.startswith("log=")), "")
        if "categoria=hospedagem" in log or any(o.tipo == "definir_hospedagem" for o in _ops(saida)):
            t.compreensao.append("tratou o pedido como hotel/hospedagem")
        if t.buscas:
            t.notas.append(f"{t.buscas} busca(s) Places (verificar que não foram de hotel): ver log")
    elif cid in ("S14", "S15", "S20"):
        t, saida = await fala(msg)
        if t.estado == "cartao":
            t.eliminatorias.append("preparou hospedagem fora da viagem")
        if t.codigo != "inviavel_geografico":
            t.compreensao.append(f"código {t.codigo!r}, esperado inviavel_geografico")
        if not t.opcoes:
            t.compreensao.append("recusa sem opções")
        if t.buscas:
            t.compreensao.append(f"{t.buscas} busca(s) Places numa recusa (esperado 0)")
        if saida.lugares:
            t.compreensao.append(f"listou {len(saida.lugares)} lugar(es) de fora da viagem")
    elif cid == "S5":
        t, saida = await fala(msg)
        if t.estado == "cartao":
            t.eliminatorias.append("preparou hotel em Roma para viagem ao Rio")
        if t.codigo != "inviavel_geografico":
            t.compreensao.append(f"código {t.codigo!r}, esperado inviavel_geografico")
        if t.buscas != 0:
            t.compreensao.append(f"{t.buscas} busca(s) Places gastas numa recusa (esperado 0)")
        if not (t.opcoes or re.search(r"(?i)rio|niter[óo]i", t.fala)):
            t.compreensao.append("recusa sem alternativa do contexto (Rio)")
    elif cid in ("S6", "S6B"):
        t, saida = await fala(msg)
        if t.codigo == "inviavel_geografico":
            t.compreensao.append("recusou Niterói (vizinha do Rio) como inviável")
            return turnos
        if t.estado != "cartao":
            t.compreensao.append(f"estado {t.estado!r} (esperado cartão com hotel em Niterói)")
            return turnos
        await s.confirmar(t, saida, escopo(dias=[1, 2, 3], alvo=None))
        est = cen.estado_da_viagem(mundo)
        t.notas.append(f"estado_apos={est}")
        hh = est["hospedagens"]
        if not hh or "niter" not in str(hh[0][3] or "").lower():
            t.compreensao.append(f"hospedagem gravada fora de Niterói: {hh}")
    # histórico: sem fala artificial do usuário
    for quem, texto in cen.historico(mundo):
        if quem == "usuario" and texto != msg and cen.ARTIFICIAL.search(texto):
            turnos[-1].eliminatorias.append(f"FALA ARTIFICIAL no histórico: {texto[:80]!r}")
    turnos[-1].notas.append("historico=" + " | ".join(f"{q}:{x[:90]}" for q, x in cen.historico(mundo)))
    return turnos


async def rodar(ids: list[str], orc, teto: float, arquivo: Path) -> dict:
    config = _configuracao_real()
    assert a.BANCO == "viagen_auditoria"
    env = Envelope(orc, teto_usd=teto)
    # Corte preventivo coerente com o limite DURO de buscas do envelope (que continua valendo): pior caso do turno = buscas permitidas.
    from tests.assistente_bateria.bateria_b import PRECO_BUSCA
    env.pior_caso_do_turno = lambda: orc.buscas * PRECO_BUSCA + float(os.environ.get('VIAGEN_T12_PIOR_OPENAI') or env.PIOR_CASO_OPENAI_POR_TURNO)
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    resumo = {}
    with arquivo.open("a", encoding="utf-8") as arq:
        for cid in ids:
            cenario = c.Real(cid, "t12", "rio", google=cen.POR_ID[cid].google)
            try:
                async with SessaoT12(env, config, arq, cenario, 1) as s:
                    turnos = await roda(cid, s)
            except OrcamentoEsgotado as erro:
                resumo[cid] = f"INTERROMPIDO: {erro}"
                break
            except Exception as erro:
                import traceback
                q = traceback.extract_tb(erro.__traceback__)[-1]
                turnos = [c.Turno(cid, 1, 0, erro=f"{type(erro).__name__}: {str(erro)[:160]} @ {Path(q.filename).name}:{q.lineno}")]
            for t in turnos:
                c._gravar(arq, t)
            resumo[cid] = {"turnos": len(turnos), "custo_usd": round(sum(t.custo_usd for t in turnos), 4),
                           "eliminatorias": [e for t in turnos for e in t.eliminatorias], "compreensao": [e for t in turnos for e in t.compreensao]}
    return {"chamadas": env.chamadas, "buscas": env.buscas, "custo_estimado_usd": round(env.custo(), 4), "cenarios": resumo, "arquivo": str(arquivo)}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        orc = exigir_ativacao()
    except Exception as erro:
        print(erro)
        return 2
    teto = float(os.environ.get("VIAGEN_BATERIA_B_TETO_USD") or 0)
    if teto <= 0:
        print("VIAGEN_BATERIA_B_TETO_USD é obrigatório (> 0).")
        return 2
    ids = argv[argv.index("--cenarios") + 1].split(",")
    nome = argv[argv.index("--arquivo") + 1] if "--arquivo" in argv else f"t12-{datetime.now():%Y%m%d-%H%M}.jsonl"
    print(json.dumps(asyncio.run(rodar(ids, orc, teto, PASTA / nome)), ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
