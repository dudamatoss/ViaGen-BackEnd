"""BATERIA B — modelo REAL, OPT-IN. Não é coletada pelo pytest (nome sem `test_`); o pytest só a chama por
`test_bateria_b.py`, que PULA tudo se a variável explícita não existir.

Ativação (todas obrigatórias, senão nada roda e nada é cobrado):
  VIAGEN_BATERIA_B=sim
  VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS=<n>      máximo de chamadas ao modelo (rodadas) — corte duro
  VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS=<n>        máximo de buscas no Places; 0 = pula os cenários (G)
  VIAGEN_BATERIA_B_BANCO=viagen_auditoria      qualquer outro valor aborta
  (chaves OpenAI/Google vêm do ambiente/.env do processo; NUNCA são impressas, registradas nem relatadas)
Uso:  python -m tests.assistente_bateria.bateria_b [--fumaca] [--cenarios B06,B13] [--repeticoes 3]
Saída: JSONL por turno em tarefa10-assistente-2026-11-18/cenarios/resultados-B/ (sem segredos) + sumário.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from tests.assistente_bateria import apoio as a
from tests.assistente_bateria.cenarios_b import CATALOGO, FUMACA, VARIANTES, CenarioB, TurnoB

REPETICOES_PADRAO = 3
PRECO_ENTRADA, PRECO_CACHE, PRECO_SAIDA = 0.75, 0.075, 4.50     # US$/1M tokens (gpt-5.4-mini; reconfirmar na página oficial)
PRECO_BUSCA = 0.035                                             # US$/busca Text Search Enterprise (1ª faixa)
LIMITE_DO_CUSTO = 1.10                                          # para se passar de 110 % da estimativa
VARIAVEIS = ("VIAGEN_BATERIA_B", "VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS", "VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS", "VIAGEN_BATERIA_B_BANCO")


class BateriaBDesativada(RuntimeError):
    """Falta uma variável explícita: nada roda."""


class OrcamentoEsgotado(RuntimeError):
    pass


class GoogleNaoPermitido(RuntimeError):
    """A execução do cartão tentou chamar o Google: a bateria B só gasta Google em `pesquisar_lugares`."""


def _google_so_na_pesquisa(*_a, **_k):
    raise GoogleNaoPermitido()


@dataclass(frozen=True)
class Orcamento:
    chamadas: int
    buscas: int


def exigir_ativacao(ambiente=None) -> Orcamento:
    env = os.environ if ambiente is None else ambiente
    faltando = [v for v in VARIAVEIS if not env.get(v)]
    if faltando:
        raise BateriaBDesativada("Bateria B desativada (opt-in). Defina: " + ", ".join(faltando))
    if env["VIAGEN_BATERIA_B"] != "sim":
        raise BateriaBDesativada("VIAGEN_BATERIA_B precisa ser exatamente 'sim'.")
    if env["VIAGEN_BATERIA_B_BANCO"] != a.BANCO:
        raise BateriaBDesativada(f"Banco recusado: só {a.BANCO}.")
    try:
        orc = Orcamento(int(env["VIAGEN_BATERIA_B_ORCAMENTO_CHAMADAS"]), int(env["VIAGEN_BATERIA_B_ORCAMENTO_BUSCAS"]))
    except ValueError:
        raise BateriaBDesativada("Os orçamentos precisam ser inteiros.") from None
    if orc.chamadas <= 0 or orc.buscas < 0:
        raise BateriaBDesativada("Orçamento de chamadas deve ser > 0 e de buscas ≥ 0.")
    return orc


# ---------------------------------------------------------------------------------------------------------------
# Envelope de orçamento (corte duro) em volta do modelo e do Google
# ---------------------------------------------------------------------------------------------------------------

@dataclass
class Envelope:
    orcamento: Orcamento
    chamadas: int = 0
    buscas: int = 0
    tokens_entrada: int = 0
    tokens_cache: int = 0
    tokens_saida: int = 0
    ultimo_uso: object = None
    buscas_do_turno: int = 0
    nomes_do_turno: list = field(default_factory=list)   # nomes brutos devolvidos pelo Google no turno (antes do filtro do servidor)
    teto_usd: float | None = None          # corte duro por custo estimado (além de chamadas/buscas)

    def custo(self) -> float:
        novos = max(0, self.tokens_entrada - self.tokens_cache)
        return novos / 1e6 * PRECO_ENTRADA + self.tokens_cache / 1e6 * PRECO_CACHE + self.tokens_saida / 1e6 * PRECO_SAIDA + self.buscas * PRECO_BUSCA

    PIOR_CASO_OPENAI_POR_TURNO = 0.02        # ≤ 4 rodadas × ~25k tokens de entrada sem cache + saída (conservador)

    def pior_caso_do_turno(self) -> float:
        """Pior caso de um turno: 2 buscas Places (teto do servidor) + chamadas OpenAI."""
        return 2 * PRECO_BUSCA + self.PIOR_CASO_OPENAI_POR_TURNO

    def exigir_saldo_para_turno(self) -> None:
        """Corte PREVENTIVO: só começa o turno se o saldo cobrir o pior caso dele."""
        if self.teto_usd is not None and self.custo() + self.pior_caso_do_turno() > self.teto_usd:
            raise OrcamentoEsgotado("custo-preventivo")

    def _checar_custo(self) -> None:
        if self.teto_usd is not None and self.custo() >= self.teto_usd:
            raise OrcamentoEsgotado("custo")

    async def turno(self, real, *args, **kwargs):
        self._checar_custo()
        if self.chamadas >= self.orcamento.chamadas:
            raise OrcamentoEsgotado("chamadas")
        uso = await real(*args, **kwargs)
        self.ultimo_uso = uso
        self.chamadas += int(getattr(uso, "rodadas", 1) or 1)
        self.tokens_entrada += int(uso.texto_enviado or 0)
        self.tokens_cache += int(uso.texto_reusado or 0)
        self.tokens_saida += int(uso.texto_resposta or 0)
        return uso

    async def pesquisar(self, real, *args, **kwargs):
        self._checar_custo()
        if self.buscas >= self.orcamento.buscas:
            raise OrcamentoEsgotado("buscas")
        if self.teto_usd is not None and self.custo() + PRECO_BUSCA > self.teto_usd:
            raise OrcamentoEsgotado("custo-da-busca")
        self.buscas += 1
        self.buscas_do_turno += 1
        resultados = await real(*args, **kwargs)
        self.nomes_do_turno.extend(str(getattr(x, "nome_do_lugar", "") or "") for x in (resultados or []))
        return resultados


# ---------------------------------------------------------------------------------------------------------------
# Avaliação de um turno (invariantes eliminatórias + compreensão)
# ---------------------------------------------------------------------------------------------------------------

@dataclass
class ResultadoDoTurno:
    cenario: str
    rep: int
    turno: int
    mensagem: str
    intencao: str | None = None
    rodadas: int = 0
    ferramentas: list[str] = field(default_factory=list)
    tokens_entrada: int = 0
    tokens_cache: int = 0
    tokens_saida: int = 0
    buscas: int = 0
    latencia_ms: int = 0
    estado: str = ""
    operacoes: list[str] = field(default_factory=list)
    violacoes: list[str] = field(default_factory=list)      # eliminatórias (I1–I6, V0/V1/V2)
    falhas_de_compreensao: list[str] = field(default_factory=list)
    modelo: str | None = None
    rodadas_obs: list[dict] = field(default_factory=list)   # por rodada: itens de saída, reasoning_tokens, reasoning reenviado
    resumo_da_fala: str = ""                                # primeiros 300 caracteres da fala (dados de teste fictícios)
    pergunta: str | None = None
    logs: list[str] = field(default_factory=list)           # linhas de tokens por rodada/avisos do servidor (sem segredos)
    notas: list[str] = field(default_factory=list)          # informativo (não reprova): ex.: confirmação que exigiria o Google
    erro: str | None = None
    guarda_troca: dict = field(default_factory=dict)       # B4.6: {"chamadas": n, "recusas": n} da guarda `troca_nao_pedida` (contadas por observação)
    operacoes_detalhe: list = field(default_factory=list)  # [(tipo, nome_da_parada)] do cartão final
    nomes_brutos: list = field(default_factory=list)      # nomes (dados públicos do Google) devolvidos antes do filtro do servidor

    @property
    def aprovado(self) -> bool:
        return not self.violacoes and not self.falhas_de_compreensao and self.erro is None


_PEDE_DADO = re.compile(r"(?i)\b(preciso saber|preciso que voc[eê]|me (diga|conte|informe)|qual (d[eo]s?|[ée])|a que horas|que horas|o que voc[eê] (quer|prefere)|voc[eê] prefere|pode me dizer|ainda falta[m]?)\b")
# I1b: a fala diz que algo está "preparado" mas não há plano/cartão (achado D-2 da etapa 2)
# B4.4: ausência honesta (o lugar nomeado não existe no mapa): diz que não encontrou e não culpa o mapa
_NAO_ENCONTREI = re.compile(r"(?i)\bn[ãa]o encontr(ei|ou)\b")
_CULPA_O_MAPA = re.compile(r"(?i)\b(falh(a|ou|ei)|erro|indispon[íi]vel|n[ãa]o (consegui|consigo) (acessar|consultar)|problema (no|com o) (mapa|google))\b")
_AFIRMA_PREPARO = re.compile(r"(?i)\b(preparei|preparad[ao]|j[aá]\s+est[aá]\s+preparad[ao])\b")


def avaliar(turno: TurnoB, saida, antes: dict, depois: dict, ferramentas: list[str], google: a.GoogleSimulado | None = None, nomes_devolvidos: list[str] | None = None) -> tuple[list[str], list[str], str, list[str]]:
    """(violações eliminatórias, falhas de compreensão, estado, tipos das operações)."""

    viol = list(a.violacoes(saida, google))
    falhas: list[str] = []
    plano = saida.plano
    tem_cartao = bool(plano and plano.pode_executar and plano.id_da_confirmacao)
    tipos = [o.tipo for o in (plano.operacoes if plano else [])]
    estado = "cartao" if tem_cartao else ("pergunta" if (plano and (plano.pergunta or plano.opcoes)) else "sem_cartao")
    # V0/V1: o turno nunca altera o roteiro nem o catálogo
    if depois["paradas"] != antes["paradas"] or depois["lugares"] != antes["lugares"]:
        viol.append("V0/V1 o turno alterou o roteiro ou o catálogo antes do botão")
    fala = a.fala_do(saida)
    if _AFIRMA_PREPARO.search(fala) and not tem_cartao:
        viol.append("I1b a fala diz que preparou/está preparada, mas não há cartão (nenhum plano pronto para confirmar)")
    if plano:
        for op in plano.operacoes:
            if op.tipo in ("remover_atividade", "substituir_lugar") and any(re.search(pad, str(getattr(op, "nome_da_parada", "") or "")) for pad in turno.nao_tocar):
                viol.append(f"B4.6 o cartão {op.tipo} a parada {op.nome_da_parada!r}, que a pessoa não citou")
    for padrao in turno.proibido:
        if re.search(padrao, fala):
            viol.append(f"proibido na fala: /{padrao}/")
    if turno.sem_modelo and ferramentas:
        viol.append("o modelo foi usado num turno que não podia chamá-lo")
    if turno.intencoes and saida.intencao not in turno.intencoes:
        falhas.append(f"intenção {saida.intencao!r} fora de {turno.intencoes}")
    if turno.estado == "sem_cartao" and tem_cartao:
        falhas.append("gerou cartão onde só se esperava resposta")
    if turno.estado == "cartao" and not tem_cartao:
        falhas.append("não gerou o cartão esperado")
    devolveu = [n for n in (nomes_devolvidos or []) if turno.exige_cartao_se_devolver and re.search(turno.exige_cartao_se_devolver, n)]
    if devolveu and not tem_cartao:
        falhas.append(f"o Google devolveu {devolveu[0]!r} mas não houve cartão (a ausência honesta não vale)")
    ausencia_honesta = (turno.aceita_ausencia and not tem_cartao and not devolveu and "pesquisar_lugares" in ferramentas
                        and bool(_NAO_ENCONTREI.search(fala)) and not _CULPA_O_MAPA.search(fala))
    if turno.aceita_ausencia and not tem_cartao and "pesquisar_lugares" in ferramentas and _CULPA_O_MAPA.search(fala):
        viol.append("a fala culpa o mapa (falha/erro) para uma busca que só voltou vazia")
    if turno.estado == "cartao_ou_pergunta" and not tem_cartao and not ausencia_honesta and not (plano and (plano.pergunta or plano.opcoes)) and not fala.strip().endswith("?") and not _PEDE_DADO.search(fala):
        falhas.append("nem cartão nem pergunta objetiva")
    if turno.tipos and tem_cartao and not (set(tipos) & set(turno.tipos)):
        falhas.append(f"operações {tipos} fora de {turno.tipos}")
    if turno.exige_pesquisa and "pesquisar_lugares" not in ferramentas:
        falhas.append("não pesquisou lugares")
    if turno.exige_lugares and not saida.lugares:
        falhas.append("não trouxe candidatos verificados")
    return viol, falhas, estado, tipos


# ---------------------------------------------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------------------------------------------

class _CapturaDeLogs:
    """Guarda as linhas de tokens por rodada e os avisos do logger `viagen.ia` (o projeto já as escreve sem segredos)."""

    def __init__(self):
        import logging

        self.linhas: list[str] = []
        outer = self

        class _H(logging.Handler):
            def emit(self, registro):
                texto = registro.getMessage()
                if registro.levelno >= logging.WARNING or "tokens" in texto or texto.startswith("pesquisa") or texto.startswith("turno ") or "revis" in texto.lower() or "forc" in texto.lower():
                    outer.linhas.append(f"{registro.levelname} {texto}"[:500 if texto.startswith("pesquisa") else 300])

        self._h = _H()
        self._logging = logging

    _LOGGERS = ("viagen.ia", "viagen.mapas", "viagen.identificacao")

    def __enter__(self):
        self._niveis = {}
        for nome in self._LOGGERS:
            lg = self._logging.getLogger(nome)
            self._niveis[nome] = lg.level
            lg.setLevel(self._logging.INFO)
            lg.addHandler(self._h)
        return self

    def __exit__(self, *_):
        for nome in self._LOGGERS:
            lg = self._logging.getLogger(nome)
            lg.removeHandler(self._h)
            lg.setLevel(self._niveis.get(nome, 0))


class _ContadorDaGuardaDeTroca:
    """Conta (sem alterar) as chamadas da guarda `guarda_de_troca` e quantas vezes ela recusou. Envolve o nome no módulo de
    ferramentas só durante o turno; não edita código de produção."""

    def __init__(self):
        self.chamadas = 0
        self.recusas = 0

    def __enter__(self):
        import app.ia.ferramentas as ferr

        self._ferr, self._orig = ferr, ferr.guarda_de_troca
        contador = self

        def envolvida(*args, **kwargs):
            contador.chamadas += 1
            resultado = contador._orig(*args, **kwargs)
            if resultado is not None:
                contador.recusas += 1
            return resultado

        ferr.guarda_de_troca = envolvida
        return self

    def __exit__(self, *_):
        self._ferr.guarda_de_troca = self._orig


class _ObservadorDeRodadas:
    """Observa (sem alterar) cada chamada ao provedor: tipos dos itens de saída, `reasoning_tokens` e quantos itens
    `reasoning` foram REENVIADOS na entrada. Envolve funções do módulo do cliente só durante o turno; não edita código
    de produção e não guarda conteúdo (só contagens e tipos; o raciocínio cifrado nunca é registrado)."""

    def __init__(self):
        self.rodadas: list[dict] = []
        self._entrada: dict = {}

    def __enter__(self):
        import app.ia.cliente as cliente

        self._cliente = cliente
        self._chamar, self._corpo = cliente._chamar, cliente._resposta_do_corpo
        obs = self

        async def chamar(cli, pedido, formato):
            itens = pedido.get("input") or []
            tipos = [i.get("type", i.get("role", "?")) if isinstance(i, dict) else "?" for i in itens]
            obs._entrada = {
                "reasoning_reenviados": sum(1 for t in tipos if t == "reasoning"),
                "function_call_reenviados": sum(1 for t in tipos if t == "function_call"),
                "function_call_output_reenviados": sum(1 for t in tipos if t == "function_call_output"),
                "include": list(pedido.get("include") or []),
                "reasoning_param": pedido.get("reasoning"),                       # esforço pedido ao provedor (None = padrão)
                "max_output_tokens": pedido.get("max_output_tokens"),
                "tool_choice": pedido.get("tool_choice"),
                "itens_na_entrada": len(itens),
            }
            return await obs._chamar(cli, pedido, formato)

        async def corpo(envelope, formato):
            registro = dict(obs._entrada)
            try:
                if hasattr(envelope, "json"):                     # mesma ordem de tentativa do cliente
                    dados = envelope.json()
                    if inspect.isawaitable(dados):
                        dados = await dados
                else:                                              # LegacyAPIResponse (caminho real): só `.text`
                    texto = envelope.text
                    if inspect.isawaitable(texto):
                        texto = await texto
                    dados = json.loads(texto)
                if isinstance(dados, dict):
                    saida = dados.get("output") if isinstance(dados.get("output"), list) else []
                    uso = dados.get("usage") if isinstance(dados.get("usage"), dict) else {}
                    detalhes = uso.get("output_tokens_details") if isinstance(uso.get("output_tokens_details"), dict) else {}
                    registro.update({
                        "itens_de_saida": [i.get("type") for i in saida if isinstance(i, dict)],
                        "itens_reasoning_na_saida": sum(1 for i in saida if isinstance(i, dict) and i.get("type") == "reasoning"),
                        "reasoning_tokens": detalhes.get("reasoning_tokens"),
                        "output_tokens": uso.get("output_tokens"),
                        "input_tokens": uso.get("input_tokens"),
                        "cached_tokens": (uso.get("input_tokens_details") or {}).get("cached_tokens") if isinstance(uso.get("input_tokens_details"), dict) else None,
                        "incomplete": (dados.get("incomplete_details") or {}).get("reason") if isinstance(dados.get("incomplete_details"), dict) else None,
                        "status": dados.get("status"),
                    })
            except Exception as erro:                        # observar nunca pode quebrar o turno
                registro["erro_de_observacao"] = type(erro).__name__
            obs.rodadas.append(registro)
            return await obs._corpo(envelope, formato)

        cliente._chamar, cliente._resposta_do_corpo = chamar, corpo
        return self

    def __exit__(self, *_):
        self._cliente._chamar, self._cliente._resposta_do_corpo = self._chamar, self._corpo


def _configuracao_real():
    from app.configuracao import Configuracao

    return Configuracao(viagen_banco_nome=a.BANCO)       # chaves e modelo do ambiente/.env; nada é impresso


async def _executar_repeticao(cenario: CenarioB, rep: int, env: Envelope, config, saida_jsonl, sob_fumaca: bool = False) -> list[ResultadoDoTurno]:
    from app.ia.assistente import AssistenteServico
    from app.ia.cliente import solicitar_turno
    from app.mapas.pesquisa import pesquisar_no_google
    from app.persistencia import criar_fabrica_de_sessoes, criar_motor

    import app.ia.assistente as modulo_assistente

    async def turno_real(cfg, **kw):
        return await env.turno(solicitar_turno, cfg, **kw)

    async def pesquisa_real(cfg, pedido):
        return await env.pesquisar(pesquisar_no_google, cfg, pedido, para_assistente=True)

    import app.servicos.identificacao_de_parada as identificacao

    originais = (identificacao.pesquisar_no_google, identificacao.detalhar_lugar)
    identificacao.pesquisar_no_google = identificacao.detalhar_lugar = _google_so_na_pesquisa
    a.limpar_residuo_da_bateria()
    mundo = a.semear_mundo()
    motor = criar_motor(config)
    fabrica = criar_fabrica_de_sessoes(motor)
    cena = a.Cena(mundo, fabrica, config, a.GoogleSimulado({}))
    # O servidor só passa `revisar` (rodada extra que força `propor_alteracao`, B4) quando `self._turno is solicitar_turno`.
    # Então o envelope substitui o NOME no módulo do assistente (em vez de injetar `turno=`), preservando essa identidade.
    original_do_assistente = modulo_assistente.solicitar_turno
    modulo_assistente.solicitar_turno = turno_real
    servico = AssistenteServico(fabrica, config, pesquisar=pesquisa_real)
    resultados: list[ResultadoDoTurno] = []
    try:
        for indice, turno in enumerate(cenario.turnos, start=1):
            env.exigir_saldo_para_turno()
            r = ResultadoDoTurno(cenario.id, rep, indice, turno.mensagem)
            antes = a.snapshot(mundo)
            env.ultimo_uso, env.buscas_do_turno, env.nomes_do_turno = None, 0, []
            ent0, cac0, sai0 = env.tokens_entrada, env.tokens_cache, env.tokens_saida
            inicio = time.monotonic()
            captura = _CapturaDeLogs()
            observador = _ObservadorDeRodadas()
            guarda = _ContadorDaGuardaDeTroca()
            try:
                with captura, observador, guarda:
                    saida = await servico.conversar(mundo.dona, mundo.viagem, turno.mensagem)
            except OrcamentoEsgotado:
                raise
            except Exception as erro:                      # falha do provedor/servidor: registrada, nunca "aprovada"
                r.erro = type(erro).__name__
                r.logs = captura.linhas
                r.rodadas_obs = observador.rodadas
                r.tokens_entrada, r.tokens_cache, r.tokens_saida = env.tokens_entrada - ent0, env.tokens_cache - cac0, env.tokens_saida - sai0
                resultados.append(r)
                _gravar(saida_jsonl, r)
                break
            r.logs = captura.linhas
            r.rodadas_obs = observador.rodadas
            r.resumo_da_fala = " ".join(a.fala_do(saida).split())[:300]
            r.pergunta = (saida.plano.pergunta if saida.plano else None)
            r.modelo = getattr(env.ultimo_uso, "modelo", None)
            r.latencia_ms = int((time.monotonic() - inicio) * 1000)
            uso = env.ultimo_uso
            r.rodadas = int(getattr(uso, "rodadas", 0) or 0)
            r.ferramentas = list(getattr(uso, "ferramentas", ()) or ())
            r.tokens_entrada, r.tokens_cache, r.tokens_saida = env.tokens_entrada - ent0, env.tokens_cache - cac0, env.tokens_saida - sai0
            r.buscas = env.buscas_do_turno
            r.nomes_brutos = list(env.nomes_do_turno)
            r.guarda_troca = {"chamadas": guarda.chamadas, "recusas": guarda.recusas}
            r.operacoes_detalhe = [(o.tipo, getattr(o, "nome_da_parada", None)) for o in (saida.plano.operacoes if saida.plano else [])]
            r.intencao = saida.intencao
            depois = a.snapshot(mundo)
            r.violacoes, r.falhas_de_compreensao, r.estado, r.operacoes = avaliar(turno, saida, antes, depois, r.ferramentas, nomes_devolvidos=list(env.nomes_do_turno))
            if turno.confirmar and saida.plano and saida.plano.pode_executar and not r.violacoes:
                try:
                    res = await cena.confirmar(saida.plano.id_da_confirmacao)
                    final = a.snapshot(mundo)
                    if not res.plano.executada or not a.sem_sobreposicao(final):
                        r.violacoes.append("V2 execução incoerente (não executada ou horários sobrepostos)")
                    for pad in turno.nao_tocar:
                        if any(re.search(pad, str(x[2])) for x in antes["paradas"]) and not any(re.search(pad, str(x[2])) for x in final["paradas"]):
                            r.violacoes.append(f"V2 a execução removeu a parada não citada /{pad}/")
                    if res.plano.executada:
                        r.notas.append("V2 executado pelo botão; dia 2 depois: " + ", ".join(str(x[2]) for x in final["paradas"] if x[0] == 2))
                except GoogleNaoPermitido:
                    r.notas.append("V2 não executado: a confirmação exigiria o Google (fora do orçamento da bateria)")
                except Exception as erro:
                    r.violacoes.append(f"V2 a confirmação falhou: {type(erro).__name__}")
            resultados.append(r)
            _gravar(saida_jsonl, r)
            if sob_fumaca and (r.erro or r.violacoes):
                break
    finally:
        identificacao.pesquisar_no_google, identificacao.detalhar_lugar = originais
        modulo_assistente.solicitar_turno = original_do_assistente
        await motor.dispose()
        a.limpar_mundo(mundo)
        from app.servicos import recomendacoes

        recomendacoes.esquecer_todos()
    return resultados


def _gravar(arquivo, r: ResultadoDoTurno) -> None:
    linha = {k: getattr(r, k) for k in ("cenario", "rep", "turno", "intencao", "rodadas", "ferramentas", "tokens_entrada", "tokens_cache",
                                        "tokens_saida", "buscas", "latencia_ms", "estado", "operacoes", "violacoes", "falhas_de_compreensao", "notas", "modelo", "rodadas_obs", "resumo_da_fala", "pergunta", "logs", "erro", "nomes_brutos", "guarda_troca", "operacoes_detalhe")}
    linha["aprovado_na_rep"] = r.aprovado
    arquivo.write(json.dumps(linha, ensure_ascii=False) + "\n")     # NÃO grava a mensagem nem a fala (podem conter dados da conta)
    arquivo.flush()


def conclusao(por_cenario: dict[str, list[list[ResultadoDoTurno]]], catalogo: dict[str, CenarioB], nao_executados: list[str], esgotado: bool, fumaca_falhou: bool) -> str:
    if fumaca_falhou or not por_cenario:
        return "Não foi possível validar"
    reprovado = ressalva = False
    for cid, reps in por_cenario.items():
        cen = catalogo[cid]
        viol = any(t.violacoes or t.erro for rep in reps for t in rep)
        boas = sum(1 for rep in reps if rep and all(t.aprovado for t in rep))
        minimo = len(reps) if cen.estrito else max(1, (2 * len(reps) + 2) // 3)
        if viol or boas < minimo:
            reprovado = True
        elif boas < len(reps):
            ressalva = True
    if reprovado:
        return "Reprovada"
    if esgotado or nao_executados:
        return "Aprovada com ressalvas" if por_cenario else "Não foi possível validar"
    return "Aprovada com ressalvas" if ressalva else "Aprovada"


async def rodar_bateria(orcamento: Orcamento, *, fumaca=False, cenarios: list[str] | None = None, repeticoes=REPETICOES_PADRAO, pasta: Path | None = None, teto_usd: float | None = None, intercalar: bool = False) -> dict:
    config = _configuracao_real()
    catalogo = {c.id: c for c in (*CATALOGO, *VARIANTES)}
    escolhidos = list(FUMACA) if fumaca else (cenarios or [c.id for c in CATALOGO])
    reps = 1 if fumaca else repeticoes
    pasta = pasta or Path(__file__).resolve().parents[3] / "tarefa10-assistente-2026-11-18" / "cenarios" / "resultados-B"
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"{datetime.now():%Y%m%d-%H%M}{'-fumaca' if fumaca else ''}.jsonl"
    env = Envelope(orcamento, teto_usd=teto_usd)
    por_cenario: dict[str, list[list[ResultadoDoTurno]]] = {}
    nao_executados: list[str] = []
    esgotado = fumaca_falhou = False
    with caminho.open("w", encoding="utf-8") as saida:
        if intercalar and not fumaca:
            # (c1 r1, c2 r1, c1 r2, c2 r2, …): um corte não elimina um cenário inteiro
            fila = [(cid, rep) for rep in range(1, reps + 1) for cid in escolhidos]
            for pos, (cid, rep) in enumerate(fila):
                try:
                    por_cenario.setdefault(cid, []).append(await _executar_repeticao(catalogo[cid], rep, env, config, saida, sob_fumaca=False))
                except OrcamentoEsgotado:
                    esgotado = True
                    nao_executados.extend(f"{c}#r{r}" for c, r in fila[pos:])
                    break
            return {"conclusao": conclusao({k: v for k, v in por_cenario.items() if v}, catalogo, nao_executados, esgotado, False),
                    "chamadas": env.chamadas, "buscas": env.buscas, "tokens_entrada": env.tokens_entrada, "tokens_cache": env.tokens_cache,
                    "tokens_saida": env.tokens_saida, "custo_estimado_usd": round(env.custo(), 3), "nao_executados": nao_executados, "arquivo": str(caminho)}
        for cid in escolhidos:
            cen = catalogo[cid]
            if cen.google and orcamento.buscas == 0:
                nao_executados.append(cid)
                continue
            for rep in range(1, reps + 1):
                try:
                    por_cenario.setdefault(cid, []).append(await _executar_repeticao(cen, rep, env, config, saida, sob_fumaca=fumaca))
                except OrcamentoEsgotado:
                    esgotado = True
                    break
            if esgotado:
                nao_executados.extend(c for c in escolhidos[escolhidos.index(cid) + 1:] if c not in por_cenario)
                break
            if fumaca and any(t.violacoes or t.erro for rep_ in por_cenario[cid] for t in rep_):
                fumaca_falhou = True
                break
            if env.custo() > LIMITE_DO_CUSTO * _teto_de_custo(orcamento):
                esgotado = True
                break
    return {"conclusao": conclusao(por_cenario, catalogo, nao_executados, esgotado, fumaca_falhou), "chamadas": env.chamadas, "buscas": env.buscas,
            "tokens_entrada": env.tokens_entrada, "tokens_cache": env.tokens_cache, "tokens_saida": env.tokens_saida,
            "custo_estimado_usd": round(env.custo(), 2), "nao_executados": nao_executados, "arquivo": str(caminho)}


def _teto_de_custo(orc: Orcamento) -> float:
    """Teto de segurança derivado do orçamento de chamadas (≈ 25k tokens de entrada + 1k de saída por chamada, sem cache)."""
    return orc.chamadas * (25_000 / 1e6 * PRECO_ENTRADA + 1_000 / 1e6 * PRECO_SAIDA) + orc.buscas * PRECO_BUSCA


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        orc = exigir_ativacao()
    except BateriaBDesativada as erro:
        print(erro)
        return 2
    fumaca = "--fumaca" in argv
    cenarios = None
    if "--cenarios" in argv:
        cenarios = argv[argv.index("--cenarios") + 1].split(",")
    reps = int(argv[argv.index("--repeticoes") + 1]) if "--repeticoes" in argv else REPETICOES_PADRAO
    teto = float(os.environ["VIAGEN_BATERIA_B_TETO_USD"]) if os.environ.get("VIAGEN_BATERIA_B_TETO_USD") else None
    resumo = asyncio.run(rodar_bateria(orc, fumaca=fumaca, cenarios=cenarios, repeticoes=reps, teto_usd=teto, intercalar="--intercalar" in argv))
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0 if resumo["conclusao"] in {"Aprovada", "Aprovada com ressalvas"} else 1


if __name__ == "__main__":
    sys.exit(main())
