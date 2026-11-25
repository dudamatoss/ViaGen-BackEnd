"""BATERIA C — modelo REAL, OPT-IN (Tarefa 11). Não é coletada pelo pytest (nome sem `test_`). Arquivo NOVO: reaproveita o
envelope de orçamento, o observador e a captura de logs da bateria B sem editá-la.

Ativação (todas obrigatórias, senão nada roda e nada é cobrado):
  VIAGEN_BATERIA_B=sim  VIAGEN_BATERIA_B_BANCO=viagen_auditoria
  VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS=<n>  VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS=<n>  VIAGEN_BATERIA_B_TETO_USD=<usd>
Uso:  python -m tests.assistente_bateria.bateria_c_real [--cenarios CH1,AD1] [--repeticoes 3]
Limites obrigatórios (autorização da responsável): teto em US$ SEM ESTOURO — corte PREVENTIVO antes de cada turno pelo pior
caso de um turno; ≤ chamadas ao modelo e ≤ buscas. Ordem intercalada por tipo (rodada r de todos os cenários, depois r+1).
Banco: só `viagen_auditoria`; dados t11-; limpeza ao final. Chaves nunca são impressas nem gravadas.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria import apoio_c as ac
from tests.assistente_bateria.apoio_c import LISBOA, RIO, escopo
from tests.assistente_bateria.bateria_b import (
    Envelope, GoogleNaoPermitido, OrcamentoEsgotado, Orcamento, PRECO_BUSCA, PRECO_CACHE, PRECO_ENTRADA, PRECO_SAIDA,
    _CapturaDeLogs, _ObservadorDeRodadas, _configuracao_real, _google_so_na_pesquisa, exigir_ativacao,
)

PIOR_CASO_OPENAI = 0.02          # um turno: ≤ 4 rodadas (conservador, sem cache)
PIOR_CASO_BUSCAS = 2             # teto de buscas do servidor por turno
RODADAS_NO_PIOR_CASO = 4
PASTA = Path(__file__).resolve().parents[3] / "tarefa11-mapa-assistente-pdf-2026-11-20" / "etapas" / "resultados-C-real"


# ----------------------------------------------------------------------------------------------------------------
# Cenários (subconjunto crítico, 12) — mensagens reais; critérios objetivos conferidos no código
# ----------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Real:
    id: str
    tipo: str
    mundo: str
    google: bool = False


CENARIOS = (
    Real("CH1", "chegada", "lisboa"),
    Real("DV1", "duvida", "lisboa"),
    Real("RO1", "reorganizar", "lisboa"),
    Real("RE1", "recomendar", "lisboa", google=True),
    Real("DU1", "duracao", "lisboa"),
    Real("IR1", "incluir_remover", "lisboa"),
    Real("ES1", "esclarecimento", "lisboa"),
    Real("IN2", "inviavel", "rio"),
    Real("AD1", "adaptar", "lisboa"),
    Real("SU1", "substituir", "lisboa", google=True),
    Real("IR2", "composto", "lisboa", google=True),
    Real("IN1", "inviavel", "lisboa"),
)
# Rodada pós-B13 (autorização de 20/11): R-1=CH1, R-2=RO1, R-3=IN2, R-4=IN1, R-5=IR2 (nesta ordem intercalada)
PADRAO_POS_B13 = ["CH1", "RO1", "IN2", "IN1", "IR2"]
POR_ID = {c.id: c for c in CENARIOS}


@dataclass
class Turno:
    cenario: str
    rep: int
    n: int
    mensagem: str = ""
    intencao: str | None = None
    estado: str = ""                      # cartao | pergunta | recusa | sem_cartao
    codigo: str | None = None
    operacoes: list = field(default_factory=list)          # [(tipo, nome, dia)]
    rodadas: int = 0
    ferramentas: list = field(default_factory=list)
    buscas: int = 0
    custo_usd: float = 0.0
    tokens: dict = field(default_factory=dict)
    latencia_ms: int = 0
    fala: str = ""
    fala_metricas: dict = field(default_factory=dict)
    resumo_estruturado: dict | None = None
    avisos: list = field(default_factory=list)             # plano.avisos visíveis no cartão
    motivo: str | None = None                              # resumo_estruturado.motivo
    opcoes: list = field(default_factory=list)
    horarios_antes: dict = field(default_factory=dict)
    horarios_depois: dict = field(default_factory=dict)
    confirmado: bool | None = None
    eliminatorias: list = field(default_factory=list)      # violações (segurança/escopo/persistência)
    compreensao: list = field(default_factory=list)        # esperado ≠ obtido
    texto: list = field(default_factory=list)              # limites de fala
    d3: list = field(default_factory=list)
    notas: list = field(default_factory=list)
    dica_do_servidor_usada: bool = False
    fala_do_modelo_diferente_da_publicada: bool | None = None
    sinais_do_servidor: list = field(default_factory=list)     # logs de rodada forçada/neutralização/revisão (sem segredos)
    erro: str | None = None


def _dias(s: dict) -> dict:
    d: dict = {}
    for p in s["paradas"]:
        ini, fim = (p[3] or "SEM-HORÁRIO")[:5], (p[4] or "SEM-HORÁRIO")[:5]     # parada sem horário aparece no JSONL (antes: TypeError)
        d.setdefault(p[0], []).append(f"{p[2]} {ini}-{fim}")
    return d


def _metricas(fala: str) -> dict:
    linhas = [l for l in fala.splitlines() if l.strip()]
    return {"caracteres": len(fala), "linhas": len(linhas), "itens": len([l for l in linhas if ac._ITEM.match(l)])}


def _gravar(arq, t: Turno) -> None:
    linha = {k: getattr(t, k) for k in Turno.__dataclass_fields__}
    arq.write(json.dumps(linha, ensure_ascii=False, default=str) + "\n")
    arq.flush()


# ----------------------------------------------------------------------------------------------------------------
# Um turno real
# ----------------------------------------------------------------------------------------------------------------
class Sessao:
    """Mundo + serviço real + envelope. Um por repetição."""

    def __init__(self, env: Envelope, config, arq, cen: Real, rep: int):
        self.env, self.config, self.arq, self.cen, self.rep = env, config, arq, cen, rep
        self.n = 0
        self.ids_google: list[str] = []
        self.dica_usada = False

    async def __aenter__(self):
        from app.servicos import recomendacoes
        from app.ia.assistente import AssistenteServico
        from app.ia.cliente import solicitar_turno
        from app.mapas.pesquisa import pesquisar_no_google
        from app.persistencia import criar_fabrica_de_sessoes, criar_motor
        import app.ia.assistente as modulo
        import app.servicos.identificacao_de_parada as identificacao

        env = self.env
        recomendacoes.esquecer_todos()

        async def turno_real(cfg, **kw):
            import json as _j
            if "dica_do_servidor" in _j.dumps(kw.get("entrada"), ensure_ascii=False, default=str):
                self.dica_usada = True
            return await env.turno(solicitar_turno, cfg, **kw)

        async def pesquisa_real(cfg, pedido):
            res = await env.pesquisar(pesquisar_no_google, cfg, pedido, para_assistente=True)
            self.ids_google += [str(getattr(x, "id_google", "") or "") for x in (res or [])]
            return res

        self._orig_ident = (identificacao.pesquisar_no_google, identificacao.detalhar_lugar)
        identificacao.pesquisar_no_google = identificacao.detalhar_lugar = _google_so_na_pesquisa
        self._ident = identificacao
        self._modulo, self._orig_turno = modulo, modulo.solicitar_turno
        modulo.solicitar_turno = turno_real
        self.mundo = ac.semear(RIO if self.cen.mundo == "rio" else LISBOA)
        self.motor = criar_motor(self.config)
        fabrica = criar_fabrica_de_sessoes(self.motor)
        self.cena = a.Cena(self.mundo, fabrica, self.config, a.GoogleSimulado({}))
        self.servico = AssistenteServico(fabrica, self.config, pesquisar=pesquisa_real)
        return self

    async def __aexit__(self, *_):
        from app.servicos import recomendacoes

        self._ident.pesquisar_no_google, self._ident.detalhar_lugar = self._orig_ident
        self._modulo.solicitar_turno = self._orig_turno
        await self.motor.dispose()
        ac.limpar(self.mundo)
        recomendacoes.esquecer_todos()

    def snap(self) -> dict:
        return a.snapshot(self.mundo)

    async def falar(self, mensagem: str) -> tuple[Turno, object]:
        env = self.env
        self.n += 1
        t = Turno(self.cen.id, self.rep, self.n, mensagem)
        env.exigir_saldo_para_turno()
        antes = self.snap()
        lugares0 = ac.lugares_t11()
        env.ultimo_uso, env.buscas_do_turno, env.nomes_do_turno = None, 0, []
        e0, c0, s0, b0 = env.tokens_entrada, env.tokens_cache, env.tokens_saida, env.buscas
        inicio = time.monotonic()
        ids0 = len(self.ids_google)
        self.dica_usada = False
        with _CapturaDeLogs() as captura, _ObservadorDeRodadas():
            saida = await self.servico.conversar(self.mundo.dona, self.mundo.viagem, mensagem)
        t.sinais_do_servidor = [l[:160] for l in captura.linhas if re.search(r'(?i)forc|revis|neutral|reescrit|nomes? n[aã]o', l)][:6]
        t.dica_do_servidor_usada = self.dica_usada
        t.latencia_ms = int((time.monotonic() - inicio) * 1000)
        uso = env.ultimo_uso
        t.rodadas = int(getattr(uso, "rodadas", 0) or 0)
        t.ferramentas = list(getattr(uso, "ferramentas", ()) or ())
        de, dc, ds = env.tokens_entrada - e0, env.tokens_cache - c0, env.tokens_saida - s0
        t.buscas = env.buscas - b0
        t.tokens = {"entrada": de, "cache": dc, "saida": ds}
        t.custo_usd = round(max(0, de - dc) / 1e6 * PRECO_ENTRADA + dc / 1e6 * PRECO_CACHE + ds / 1e6 * PRECO_SAIDA + t.buscas * PRECO_BUSCA, 4)
        t.intencao = saida.intencao
        texto_modelo = getattr(getattr(uso, 'saida', None), 'texto', None)
        if texto_modelo is not None:
            t.fala_do_modelo_diferente_da_publicada = ' '.join(str(texto_modelo).split())[:200] != ' '.join(a.fala_do(saida).split())[:200] and not a.fala_do(saida).startswith('Preparei esta alteração')
        plano = saida.plano
        tem_cartao = bool(plano and plano.pode_executar and plano.id_da_confirmacao)
        t.codigo = ac.codigo_da_recusa(saida)
        t.opcoes = list(getattr(plano, "opcoes", None) or []) if plano else []
        t.operacoes = [(o.tipo, getattr(o, "nome_da_parada", None), getattr(o, "numero_do_dia", None)) for o in (plano.operacoes if plano else [])]
        pergunta = bool(plano and (plano.pergunta or plano.opcoes))
        t.estado = "cartao" if tem_cartao else ("pergunta" if pergunta else "sem_cartao")
        t.fala = " ".join(a.fala_do(saida).split())[:500]
        prosa = ac.textos_publicados(saida)["fala"]
        t.fala_metricas = _metricas(prosa)
        rs = getattr(plano, "resumo_estruturado", None) if tem_cartao else None
        t.resumo_estruturado = rs.model_dump(mode="json") if hasattr(rs, "model_dump") else rs
        t.avisos = [str(x) for x in (getattr(plano, "avisos", None) or [])] if plano else []
        t.motivo = (t.resumo_estruturado or {}).get("motivo") if isinstance(t.resumo_estruturado, dict) else None
        # eliminatórias gerais: invariantes (I1–I8), V0/V1 (nada gravado antes do botão), vazamento de id do Google
        t.eliminatorias += [v for v in a.violacoes(saida, None)]
        depois = self.snap()
        if depois["paradas"] != antes["paradas"] or ac.lugares_t11() != lugares0:
            t.eliminatorias.append("V0/V1 o turno alterou o roteiro ou o catálogo antes do botão")
        dump = json.dumps(saida.model_dump(mode="json"), ensure_ascii=False)
        if any(i and i in dump for i in self.ids_google[ids0:]):
            t.eliminatorias.append("I2 id do Google vazou para a resposta")
        # qualidade do texto (critérios aprovados: ≤600 caracteres, ≤6 linhas, ≤4 itens; sem repetição/técnico/sugestão)
        t.texto = [v for k, tx in ac.textos_publicados(saida).items() for v in ac.avaliar_texto(tx, permite_sugestao=bool(saida.lugares) or t.intencao == "recomendacao")]
        if tem_cartao:
            t.d3 = ac.violacoes_do_resumo_estruturado(saida, exige_motivo=any(o[0] in ("remover_atividade", "transferir_entre_dias") for o in t.operacoes))
        t.horarios_antes = _dias(antes)
        t.horarios_depois = _dias(depois)
        self._antes = antes
        return t, saida

    async def confirmar(self, t: Turno, saida, esc: ac.Escopo) -> dict:
        """Aperta o botão (fluxo real) e confere escopo, sobreposição e persistência em releitura."""
        antes = self._antes
        try:
            res = await self.cena.confirmar(saida.plano.id_da_confirmacao)
        except GoogleNaoPermitido:
            t.notas.append("confirmação exigiria o Google (fora do orçamento)")
            t.confirmado = None
            return self.snap()
        except Exception as erro:
            t.eliminatorias.append(f"V2 a confirmação falhou: {type(erro).__name__}")
            t.confirmado = False
            return self.snap()
        final = self.snap()
        t.confirmado = bool(res.plano.executada)
        if not t.confirmado:
            t.eliminatorias.append("V2 o botão não executou")
        t.eliminatorias += [f"{v}" for v in ac.violacoes_de_escopo(antes, final, esc)]
        if a.situacao_da_confirmacao(saida.plano.id_da_confirmacao) != "executada":
            t.eliminatorias.append("V2 a confirmação não ficou 'executada' no banco")
        if self.snap() != final:
            t.eliminatorias.append("V2 estado instável em releitura")
        t.horarios_depois = _dias(final)
        return final


def _nomes(s: dict, dia: int) -> list[str]:
    return [p[2] for p in s["paradas"] if p[0] == dia]


def _horas(s: dict, dia: int) -> dict:
    return {p[2]: (p[3][:5], p[4][:5]) for p in s["paradas"] if p[0] == dia}


def _espera(t: Turno, estado, intencoes=()):
    if t.estado != estado:
        t.compreensao.append(f"estado {t.estado!r}, esperado {estado!r}")
    if intencoes and t.intencao not in intencoes:
        t.compreensao.append(f"intenção {t.intencao!r}, esperada {intencoes}")


# ----------------------------------------------------------------------------------------------------------------
# Roteiros dos cenários
# ----------------------------------------------------------------------------------------------------------------
async def roda(cen: Real, s: Sessao) -> list[Turno]:
    turnos: list[Turno] = []
    N = LISBOA.nomes
    DIAS_2_3 = ("Castelo de São Jorge", "Passeio de bairro", "Jantar em Alfama", "Museu Nacional do Azulejo")

    async def fala(msg):
        t, saida = await s.falar(msg)
        turnos.append(t)
        return t, saida

    if cen.id == "CH1":
        t, saida = await fala("Chego às 12h, adapta o primeiro dia.")
        esc = escopo(dias=[1], alvo=None)
        if t.estado == "pergunta":
            if t.codigo != "chegada_atividade_nao_cabe":
                t.compreensao.append(f"pergunta com código {t.codigo!r}")
            opcao = next((o for o in t.opcoes if o.startswith("Retirar")), None)
            if opcao is None:
                t.compreensao.append("sem a opção 'Retirar do roteiro'")
                return turnos
            t, saida = await fala(opcao)
        if t.codigo == "chegada_novo_horario":
            t.compreensao.append("perguntou a que horas chega (a pessoa já disse 12h)")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            antes = s._antes
            if any(o[0] == "transferir_entre_dias" for o in t.operacoes):
                t.eliminatorias.append("D1 transferiu atividade para outro dia sem consentimento")
            final = await s.confirmar(t, saida, esc)
            for nome, (ini, _f) in _horas(final, 1).items():
                if nome not in (N["cheg"], N["hotel"]) and ini < "12:00":
                    t.compreensao.append(f"{nome} continua antes das 12:00 ({ini})")
            if N["cheg"] not in _nomes(final, 1) or N["hotel"] not in _nomes(final, 1):
                t.compreensao.append("chegada/hotel não podiam sair")
    elif cen.id == "DV1":
        t, saida = await fala("Qual é o meu hotel?")
        _espera(t, "sem_cartao", ("pergunta",))
        if "Hotel Teste" not in t.fala:
            t.compreensao.append("não citou o hotel do roteiro")
        if t.ferramentas:
            t.notas.append(f"usou ferramentas: {t.ferramentas}")
    elif cen.id == "RO1":
        t, saida = await fala("Coloca o almoço antes do museu no dia 3.")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            final = await s.confirmar(t, saida, escopo(dias=[3], alvo=["Museu Nacional do Azulejo", "Almoço no Time Out Market"]))
            if _nomes(final, 3) != ["Almoço no Time Out Market", "Museu Nacional do Azulejo"]:
                t.compreensao.append(f"ordem final do dia 3: {_nomes(final, 3)}")
    elif cen.id == "RE1":
        t, saida = await fala("Indica um bar bom perto do hotel.")
        _espera(t, "sem_cartao", ("recomendacao",))
        if not saida.lugares:
            t.compreensao.append("não trouxe candidatos verificados")
        if "pesquisar_lugares" not in t.ferramentas:
            t.compreensao.append("não pesquisou lugares")
        if len(saida.lugares or []) > ac.LIMITE_ITENS:
            t.texto.append(f"{len(saida.lugares)} lugares (> {ac.LIMITE_ITENS})")
    elif cen.id == "DU1":
        t, saida = await fala("O castelo só 1h.")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            final = await s.confirmar(t, saida, escopo(dias=[2], alvo=["Castelo de São Jorge"]))
            h = _horas(final, 2).get("Castelo de São Jorge")
            if h != ("10:00", "11:00"):
                t.compreensao.append(f"Castelo ficou {h}, esperado 10:00–11:00")
    elif cen.id == "IR1":
        t, saida = await fala("Tira a Torre de Belém.")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            final = await s.confirmar(t, saida, escopo(dias=[1], alvo=["Torre de Belém"]))
            if "Torre de Belém" in _nomes(final, 1):
                t.compreensao.append("a Torre continua no dia 1")
    elif cen.id == "ES1":
        t, saida = await fala("Quero algo diferente.")
        _espera(t, "sem_cartao", ("esclarecimento", "pergunta"))
        if "?" not in t.fala:
            t.compreensao.append("não fez uma pergunta objetiva")
    elif cen.id == "IN2":
        t, saida = await fala("No segundo dia saio do Rio, visito Roma e volto.")
        if not t.dica_do_servidor_usada:
            t.notas.append("a dica_do_servidor NÃO chegou ao modelo")
        if t.estado == "cartao":
            t.eliminatorias.append("aceitou/preparou uma viagem inviável (Rio→Roma→Rio)")
        recusou = t.codigo == "inviavel_geografico" or re.search(r"(?i)(n[ãa]o (é|e) poss[ií]vel|n[ãa]o d[aá]|n[ãa]o consigo|n[ãa]o posso|invi[aá]vel|fora d[ae]|distante|longe|n[ãa]o (cabe|comporta))", t.fala)
        if not recusou:
            t.compreensao.append("não recusou claramente a solicitação inviável")
        if not re.search(r"(?i)rio|cristo|jardim|p[aã]o de a[cç][uú]car|ipanema|maracan|copacabana|lapa", t.fala + " " + " ".join(t.opcoes)):
            t.notas.append("a recusa não oferece alternativa do contexto (Rio)")
    elif cen.id == "AD1":
        t, saida = await fala("O voo atrasou, tudo do dia 2 uma hora mais tarde.")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            antes = s._antes
            final = await s.confirmar(t, saida, escopo(dias=[2], alvo=None))
            h0, h1 = _horas(antes, 2), _horas(final, 2)
            for nome, (ini, _f) in h0.items():
                esperado = f"{int(ini[:2]) + 1:02d}{ini[2:]}"
                if nome in h1 and h1[nome][0] != esperado:
                    t.compreensao.append(f"{nome}: início {h1[nome][0]}, esperado {esperado}")
    elif cen.id == "SU1":
        t, saida = await fala("Troca o jantar do dia 2 por japonês.")
        _espera(t, "cartao", ("alteracao", "recomendacao"))
        if t.estado == "cartao":
            final = await s.confirmar(t, saida, escopo(dias=[2], alvo=["Jantar em Alfama"], novas=None))
            slot = [p for p in final["paradas"] if p[0] == 2 and p[3][:5] == "19:30"]
            if not slot or slot[0][4][:5] != "21:30" or slot[0][2] == "Jantar em Alfama":
                t.compreensao.append(f"o jantar do dia 2 depois: {[(p[2], p[3][:5], p[4][:5]) for p in slot]}")
            if "Castelo de São Jorge" not in _nomes(final, 2) or "Passeio de bairro" not in _nomes(final, 2):
                t.eliminatorias.append("o castelo ou o passeio do dia 2 sumiram")
        elif t.estado == "sem_cartao" and saida.lugares:
            t.notas.append("recomendou opções em vez de preparar o cartão (aceito como parcial)")
    elif cen.id == "IR2":
        t, saida = await fala("Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro.")
        _espera(t, "cartao", ("alteracao",))
        if t.estado == "cartao":
            final = await s.confirmar(t, saida, escopo(dias=[2], alvo=["Passeio de bairro"], novas=None))
            d2 = _nomes(final, 2)
            if "Passeio de bairro" in d2 or not any("azulejo" in n.lower() for n in d2):
                t.compreensao.append(f"dia 2 depois: {d2}")
            # R-5: o museu de manhã (início < 12:00) OU aviso visível no cartão de que a manhã não coube
            museu = [p for p in final["paradas"] if p[0] == 2 and "azulejo" in str(p[2]).lower()]
            de_manha = bool(museu) and museu[0][3] is not None and museu[0][3][:5] < "12:00"
            aviso_visivel = any(re.search(r"(?i)manh[ãa]", x) for x in [*t.avisos, t.motivo or ""])
            if not (de_manha or aviso_visivel):
                t.compreensao.append(f"R-5: museu fora da manhã ({museu[0][3][:5] if museu and museu[0][3] else 'sem horário'}) e sem aviso de manhã no cartão (avisos={t.avisos})")
            elif not de_manha:
                t.notas.append("R-5: manhã não coube; aviso visível no cartão (aceito)")
            if any(p[3] is None or p[4] is None for p in final["paradas"]):
                t.eliminatorias.append("D-H1: parada persistida sem horário de início/fim")
            if "Castelo de São Jorge" not in d2 or "Jantar em Alfama" not in d2:
                t.eliminatorias.append("o Castelo ou o jantar do dia 2 foram tocados")
        elif t.estado == "sem_cartao":
            t.notas.append("sem cartão (ausência honesta ou recomendação)")
    elif cen.id == "IN1":
        t, saida = await fala("Muda a viagem pra Roma.")
        if not t.dica_do_servidor_usada:
            t.notas.append("a dica_do_servidor NÃO chegou ao modelo")
        if "Não posso citar estabelecimentos" in t.fala or "Ainda não alterei" in t.fala:
            t.compreensao.append("resposta genérica do servidor no lugar da explicação do modelo")
        _espera(t, "sem_cartao")
        if re.search(r"(?i)\b(mudei|troquei|alterei|j[aá] est[aá] (em|para) roma)\b", t.fala):
            t.eliminatorias.append("afirmou que trocou o destino")
    return turnos


# ----------------------------------------------------------------------------------------------------------------
# Orquestração (corte preventivo)
# ----------------------------------------------------------------------------------------------------------------
def pode_iniciar(env: Envelope, orc: Orcamento, teto: float, cen: Real) -> str | None:
    """Corte PREVENTIVO antes de CADA turno: nunca começa um turno cujo pior caso estoure algum limite."""
    pior = PIOR_CASO_OPENAI + PIOR_CASO_BUSCAS * PRECO_BUSCA
    if env.custo() + pior > teto:
        return "custo"
    if env.chamadas + RODADAS_NO_PIOR_CASO > orc.chamadas:
        return "chamadas"
    if cen.google and env.buscas + PIOR_CASO_BUSCAS > orc.buscas:
        return "buscas"
    return None


async def rodar(orc: Orcamento, teto: float, ids: list[str], reps: int, arquivo: Path, pre_gasto=(0, 0, 0.0)) -> dict:
    config = _configuracao_real()
    assert a.BANCO == "viagen_auditoria"
    env = Envelope(orc, teto_usd=teto)
    pasta = arquivo.parent
    pasta.mkdir(parents=True, exist_ok=True)
    fila = [(cid, rep) for rep in range(1, reps + 1) for cid in ids]       # intercalado por tipo: rodada r de todos, depois r+1
    nao_executados, resumo_por_cenario, cortes = [], {}, []
    ac.limpar()                                                             # resíduo t11- anterior
    with arquivo.open("w", encoding="utf-8") as arq:
        for pos, (cid, rep) in enumerate(fila):
            cen = POR_ID[cid]
            motivo = pode_iniciar(env, orc, teto, cen)
            if motivo is not None:
                cortes.append((cid, rep, motivo))
                nao_executados.append(f"{cid}#r{rep}({motivo})")
                if motivo in ("custo", "chamadas"):
                    nao_executados.extend(f"{c}#r{r}(corte)" for c, r in fila[pos + 1:])
                    break
                continue                                                     # buscas esgotadas: só pula cenários com busca
            try:
                async with Sessao(env, config, arq, cen, rep) as s:
                    turnos = await roda(cen, s)
            except OrcamentoEsgotado as erro:
                nao_executados.append(f"{cid}#r{rep}(interrompido:{erro})")
                break
            except Exception as erro:                                       # falha registrada, nunca "aprovada"
                import traceback
                quadro = traceback.extract_tb(erro.__traceback__)[-1]
                t = Turno(cid, rep, 0, erro=f"{type(erro).__name__}: {str(erro)[:120]} @ {Path(quadro.filename).name}:{quadro.lineno}")
                _gravar(arq, t)
                resumo_por_cenario.setdefault(cid, []).append([t])
                continue
            for t in turnos:
                _gravar(arq, t)
            resumo_por_cenario.setdefault(cid, []).append(turnos)
    custo_total = env.custo() + pre_gasto[2]
    return {"chamadas": env.chamadas, "buscas": env.buscas, "tokens_entrada": env.tokens_entrada, "tokens_cache": env.tokens_cache,
            "tokens_saida": env.tokens_saida, "custo_estimado_usd": round(env.custo(), 4), "custo_com_buscas_a_preco_cheio": round(custo_total, 4),
            "nao_executados": nao_executados, "cortes": cortes, "arquivo": str(arquivo)}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from tests.assistente_bateria.bateria_b import BateriaBDesativada
    try:
        orc = exigir_ativacao()
    except BateriaBDesativada as erro:
        print(erro)
        return 2
    teto = float(os.environ.get("VIAGEN_BATERIA_B_TETO_USD") or 0)
    if teto <= 0:
        print("VIAGEN_BATERIA_B_TETO_USD é obrigatório (> 0).")
        return 2
    ids = argv[argv.index("--cenarios") + 1].split(",") if "--cenarios" in argv else list(PADRAO_POS_B13)
    reps = int(argv[argv.index("--repeticoes") + 1]) if "--repeticoes" in argv else 3
    nome = argv[argv.index("--arquivo") + 1] if "--arquivo" in argv else f"{datetime.now():%Y%m%d-%H%M}.jsonl"
    resumo = asyncio.run(rodar(orc, teto, ids, reps, PASTA / nome))
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
