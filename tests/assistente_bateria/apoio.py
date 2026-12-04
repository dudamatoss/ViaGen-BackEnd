"""Apoio da bateria A (offline): mundo de teste no banco isolado, modelo simulado por roteiro, Google simulado,
avaliador de invariantes e verificações de persistência (V0/V1/V2/VX).

O servidor é REAL (AssistenteServico, ContextoServico, planejamento, gravar_plano, ExecucaoDeAlteracao, banco
`viagen_auditoria`). Só a OpenAI e o Google são substituídos. Nenhuma chamada sai da máquina.
Contrato com o desenho: tarefa10-assistente-2026-11-18/cenarios/harness-desenho.md e bateria-de-cenarios.md (v2).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

import psycopg

from app.configuracao import Configuracao
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.servicos import recomendacoes
from app.ia.assistente import AssistenteServico
from app.ia.cliente import UsoDoTurno
from app.ia.erros import RespostaDaOpenAIInesperada
from app.ia.prompts.saida import SaidaDoTurno
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

registrar_modelos()

BANCO = "viagen_auditoria"
PREFIXO_GOOGLE = "bat-a-"          # id_google de tudo que a bateria cria (candidatos simulados e lugares semeados)
PREFIXO_EMAIL = "bat-a-"
MAXIMO_DE_RODADAS = 4              # espelha MAXIMO_DE_RODADAS_DO_TURNO (a 4ª não pode pedir ferramenta)


# ----------------------------------------------------------------------------------------------------------------
# Configuração e banco
# ----------------------------------------------------------------------------------------------------------------

def configuracao() -> Configuracao:
    assert BANCO != "viagen"
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
        openai_api_key="chave-de-teste-bateria",   # valor fictício: nada sai da máquina
        openai_model="modelo-simulado",
    )


def conectar():
    return psycopg.connect(dbname=BANCO)


def residuo_da_bateria() -> dict[str, int]:
    """Resíduo SÓ da bateria (contas/lugares com o prefixo dela e dados em cascata). Outras suítes podem usar o mesmo
    banco isolado ao mesmo tempo, então a checagem não exige o banco inteiro vazio."""

    with conectar() as con:
        contas = [r[0] for r in con.execute("SELECT id FROM usuarios WHERE email LIKE %s", (PREFIXO_EMAIL + "%",)).fetchall()]
        lugares = con.execute("SELECT count(*) FROM lugares WHERE id_google LIKE %s", (PREFIXO_GOOGLE + "%",)).fetchone()[0]
        viagens = con.execute("SELECT count(*) FROM viagens WHERE id_do_usuario = ANY(%s)", (contas,)).fetchone()[0] if contas else 0
    return {k: v for k, v in {"usuarios": len(contas), "lugares": lugares, "viagens": viagens}.items() if v}


def contar_linhas_do_banco() -> dict[str, int]:
    """Linhas por tabela (só as não vazias). O módulo de teste exige {} ao final: nenhum resíduo."""

    with conectar() as con:
        tabelas = [r[0] for r in con.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='public' AND c.relkind='r' ORDER BY 1").fetchall()]
        quantidades = {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tabelas}
    return {t: q for t, q in quantidades.items() if q}


# ----------------------------------------------------------------------------------------------------------------
# Mundo de teste (fixture do roteiro-base: bateria-de-cenarios.md v2, §1)
# ----------------------------------------------------------------------------------------------------------------

@dataclass
class Mundo:
    dona: uuid.UUID
    viagem: uuid.UUID
    proposta: uuid.UUID
    dias: dict[int, uuid.UUID]
    paradas: dict[str, uuid.UUID]
    lugares: dict[str, uuid.UUID]
    email: str = ""

    def nome(self, chave: str) -> str:
        return NOMES[chave]


NOMES = {
    "cheg": "Chegada a Lisboa", "hotel": "Hotel Teste", "jer": "Mosteiro dos Jerónimos", "torre": "Torre de Belém",
    "tom1": "Almoço no Time Out Market", "livre": "Tempo livre", "cast": "Castelo de São Jorge",
    "sem": "Passeio de bairro", "alfa": "Jantar em Alfama", "mus": "Museu Nacional do Azulejo",
    "tom3": "Almoço no Time Out Market",
}

# (chave, dia, ordem, tipo, início, fim, lugar|None, atividade)
_PARADAS = [
    ("cheg", 1, 1, "chegada", "09:00", "10:00", None, None),
    ("hotel", 1, 2, "hospedagem", "10:00", "10:30", "hotel", "Deixar as malas"),
    ("jer", 1, 3, "atracao", "10:30", "12:00", "jer", "Visitar o mosteiro"),
    ("torre", 1, 4, "atracao", "12:15", "13:15", "torre", "Ver a torre"),
    ("tom1", 1, 5, "restaurante", "13:30", "15:00", "tom", "Almoçar"),
    ("livre", 1, 6, "livre", "15:00", "17:00", None, None),
    ("cast", 2, 1, "atracao", "10:00", "12:00", "cast", "Visitar o castelo"),
    ("sem", 2, 2, "atracao", "12:30", "14:00", None, "Caminhar pelo bairro"),
    ("alfa", 2, 3, "restaurante", "19:30", "21:30", "alfa", "Jantar"),
    ("mus", 3, 1, "atracao", "10:00", "12:00", "mus", "Visitar o museu"),
    ("tom3", 3, 2, "restaurante", "13:00", "14:30", "tom", "Almoçar"),
]
_LUGARES = {
    "hotel": ("Hotel Teste", 38.7160, -9.1400), "jer": (NOMES["jer"], 38.6979, -9.2068),
    "torre": (NOMES["torre"], 38.6916, -9.2160), "tom": ("Time Out Market Lisboa", 38.7068, -9.1456),
    "cast": (NOMES["cast"], 38.7139, -9.1334), "alfa": ("Restaurante em Alfama", 38.7110, -9.1290),
    "mus": (NOMES["mus"], 38.7253, -9.1139),
}


def semear_mundo() -> Mundo:
    """Conta + viagem Lisboa (3 dias, 10–12/12/2026) + proposta aprovada atual + paradas. Só INSERT, via SQL."""

    sufixo = uuid.uuid4().hex[:10]
    email = f"{PREFIXO_EMAIL}{sufixo}@exemplo.com"
    with conectar() as con:
        dona = con.execute(
            "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
            "VALUES (%s,%s,%s,%s) RETURNING id",
            ("Bateria A", email, "hash-de-teste-nao-usado", datetime(2026, 11, 18, tzinfo=timezone.utc)),
        ).fetchone()[0]
        viagem = con.execute(
            "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, "
            "data_de_inicio, faixa_de_orcamento, moeda) VALUES (%s,'São Paulo, Brasil',3,2,'2026-12-10','nao_definido','EUR') "
            "RETURNING id", (dona,)).fetchone()[0]
        con.execute("INSERT INTO destinos (id_da_viagem, ordem_do_destino, nome_destino, pais, sigla_do_pais, cidade, "
                    "quantidade_de_dias) VALUES (%s,1,'Lisboa','Portugal','PT','Lisboa',3)", (viagem,))
        proposta = con.execute(
            "INSERT INTO propostas (id_da_viagem, numero_da_proposta, status_exibicao, atual, data_inicio, quantidade_de_dias) "
            "VALUES (%s,1,'aprovado',true,'2026-12-10',3) RETURNING id", (viagem,)).fetchone()[0]
        lugares = {}
        for chave, (nome, lat, lon) in _LUGARES.items():
            lugares[chave] = con.execute(
                "INSERT INTO lugares (id_google, nome_do_lugar, endereco_completo, cidade, pais, sigla_do_pais, latitude, "
                "longitude, tipo_busca) VALUES (%s,%s,%s,'Lisboa','Portugal','PT',%s,%s,'geocodificacao') RETURNING id",
                (f"{PREFIXO_GOOGLE}fx-{chave}-{sufixo}", nome, f"{nome}, Lisboa", lat, lon)).fetchone()[0]
        dias = {}
        for n, data in ((1, "2026-12-10"), (2, "2026-12-11"), (3, "2026-12-12")):
            dias[n] = con.execute(
                "INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia, titulo_do_dia) VALUES (%s,%s,%s,%s) RETURNING id",
                (proposta, n, data, f"Dia {n} em Lisboa")).fetchone()[0]
        paradas = {}
        for chave, dia, ordem, tipo, ini, fim, lug, ativ in _PARADAS:
            paradas[chave] = con.execute(
                "INSERT INTO paradas (id_do_dia, ordem_no_dia, id_lugar, nome_da_parada, cidade, pais, hora_de_inicio, "
                "hora_de_fim, horario_visita, tipo_da_parada, atividade_principal) "
                "VALUES (%s,%s,%s,%s,'Lisboa','Portugal',%s,%s,'ainda_nao_verificado',%s,%s) RETURNING id",
                (dias[dia], ordem, lugares[lug] if lug else None, NOMES[chave], ini, fim, tipo, ativ)).fetchone()[0]
        con.commit()
    return Mundo(dona, viagem, proposta, dias, paradas, lugares, email)


def limpar_mundo(mundo: Mundo) -> None:
    """Apaga só o que esta execução criou: a conta (cascata) e os lugares com o prefixo da bateria."""

    with conectar() as con:
        # lugares que a EXECUÇÃO criou para esta viagem (ex.: candidato real do Google na bateria B): ligados às paradas dela
        criados = [r[0] for r in con.execute(
            "SELECT DISTINCT p.id_lugar FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia JOIN propostas pr ON pr.id = d.id_proposta "
            "WHERE pr.id_da_viagem = %s AND p.id_lugar IS NOT NULL", (mundo.viagem,)).fetchall()]
        criados = [i for i in criados if i not in set(mundo.lugares.values())]
        con.execute("DELETE FROM usuarios WHERE id = %s", (mundo.dona,))
        con.execute("DELETE FROM lugares WHERE id_google LIKE %s", (PREFIXO_GOOGLE + "%",))
        if criados:                                   # só os que ficaram sem nenhuma parada depois da exclusão da conta
            con.execute("DELETE FROM lugares l WHERE l.id = ANY(%s) AND NOT EXISTS (SELECT 1 FROM paradas p WHERE p.id_lugar = l.id)", (criados,))
        con.commit()


def limpar_residuo_da_bateria() -> None:
    """Rede de segurança (execução interrompida antes): contas e lugares com o prefixo da bateria."""

    with conectar() as con:
        con.execute("DELETE FROM usuarios WHERE email LIKE %s", (PREFIXO_EMAIL + "%",))
        con.execute("DELETE FROM lugares WHERE id_google LIKE %s", (PREFIXO_GOOGLE + "%",))
        con.commit()


# ----------------------------------------------------------------------------------------------------------------
# Snapshot e verificações de persistência
# ----------------------------------------------------------------------------------------------------------------

def snapshot(mundo: Mundo) -> dict:
    """Estado do roteiro atual + confirmações + contagem de lugares da bateria. Comparável por igualdade."""

    with conectar() as con:
        linhas = con.execute(
            "SELECT d.numero_do_dia, p.ordem_no_dia, p.nome_da_parada, p.hora_de_inicio::text, p.hora_de_fim::text, "
            "p.tipo_da_parada, l.id_google, p.id::text FROM propostas pr JOIN dias_roteiro d ON d.id_proposta = pr.id "
            "LEFT JOIN paradas p ON p.id_do_dia = d.id LEFT JOIN lugares l ON l.id = p.id_lugar "
            "WHERE pr.id_da_viagem = %s AND pr.atual ORDER BY 1, 2", (mundo.viagem,)).fetchall()
        conf = con.execute("SELECT situacao, tipo FROM confirmacoes WHERE id_da_viagem = %s ORDER BY data_criacao, id",
                           (mundo.viagem,)).fetchall()
        lugares = con.execute("SELECT count(*) FROM lugares WHERE id_google LIKE %s", (PREFIXO_GOOGLE + "%",)).fetchone()[0]
    return {"paradas": [tuple(l) for l in linhas], "confirmacoes": [tuple(c) for c in conf], "lugares": lugares}


def so_roteiro(s: dict) -> list[tuple]:
    """Paradas sem o id (para comparar antes/depois quando o id da parada pode mudar de propósito)."""
    return [l[:7] for l in s["paradas"]]


def pendentes(mundo: Mundo) -> list[tuple]:
    with conectar() as con:
        return con.execute(
            "SELECT id, tipo, jsonb_array_length(coalesce(operacoes,'[]'::jsonb)) FROM confirmacoes "
            "WHERE id_da_viagem=%s AND situacao='pendente' ORDER BY data_criacao", (mundo.viagem,)).fetchall()


def situacao_da_confirmacao(id_da_confirmacao) -> str | None:
    with conectar() as con:
        r = con.execute("SELECT situacao FROM confirmacoes WHERE id=%s", (id_da_confirmacao,)).fetchone()
    return r[0] if r else None


def horarios_do_dia(s: dict, dia: int) -> list[tuple[str, str, str]]:
    return [(p[2], p[3], p[4]) for p in s["paradas"] if p[0] == dia]


def sem_sobreposicao(s: dict) -> bool:
    """Em cada dia, os intervalos não se sobrepõem (início ≥ fim da anterior, em ordem de `ordem_no_dia`)."""
    for dia in {p[0] for p in s["paradas"]}:
        ant = None
        for p in [q for q in s["paradas"] if q[0] == dia]:
            if p[3] is None or p[4] is None:       # parada sem horário (ex.: inclusão sem hora) não entra na checagem
                continue
            if ant and p[3] < ant:
                return False
            ant = p[4]
    return True


# ----------------------------------------------------------------------------------------------------------------
# Google simulado e modelo simulado
# ----------------------------------------------------------------------------------------------------------------

def candidato(nome: str, tag: str, *, categoria: str = "Casa noturna", cidade: str = "Lisboa", pais: str = "Portugal",
              **campos) -> ResultadoDePesquisa:
    dados = {
        "id_google": f"{PREFIXO_GOOGLE}{tag}-{uuid.uuid4().hex[:8]}",
        "nome_do_lugar": nome, "endereco_completo": f"Rua do {nome}, 10, {cidade}",
        "cidade": cidade, "pais": pais, "latitude": Decimal("38.71"), "longitude": Decimal("-9.14"),
        "categoria": categoria,
    }
    dados.update(campos)
    return ResultadoDePesquisa(**dados)


class GoogleSimulado:
    """`pesquisar(configuracao, pedido)`: catálogo fixo por categoria; conta chamadas; pode falhar."""

    def __init__(self, catalogo: dict[str | None, list[ResultadoDePesquisa]] | None = None, falhar: Exception | None = None):
        self.catalogo = catalogo or {}
        self.falhar = falhar
        self.pedidos: list = []

    @property
    def chamadas(self) -> int:
        return len(self.pedidos)

    def todos(self) -> list[ResultadoDePesquisa]:
        vistos, saida = set(), []
        for lista in self.catalogo.values():
            for item in lista:
                if item.id_google not in vistos:
                    vistos.add(item.id_google)
                    saida.append(item)
        return saida

    async def __call__(self, _configuracao, pedido):
        self.pedidos.append(pedido)
        if self.falhar is not None:
            raise self.falhar
        categoria = getattr(pedido, "categoria", None)
        return list(self.catalogo.get(categoria) or self.catalogo.get(None) or [])


@dataclass
class Rodada:
    """Uma rodada do modelo simulado: chama uma ferramenta OU encerra com a resposta final.
    `args` e `final` podem ser funções das observações já recebidas (ex.: para ler os `ref` devolvidos)."""

    tool: str | None = None
    args: object = None
    final: object = None


def pesquisar(categoria=None, texto=None, **resto) -> Rodada:
    return Rodada(tool="pesquisar_lugares", args={"categoria": categoria, "texto": texto, "cidade": None,
                                                    "numero_do_dia": None, "ordem_no_dia": None, **resto})


ITEM_VAZIO = {
    "operacao": "remover_atividade", "numero_do_dia": 1, "numero_do_dia_destino": None, "ordem_no_dia": None,
    "nome_da_parada": None, "nome_novo": None, "cidade": None, "pais": None, "hora_de_inicio": None,
    "hora_de_fim": None, "nova_ordem": None, "lugar_ref": None, "hora_de_chegada": None, "margem_minutos": None,
    "minutos": None, "nivel": None, "maximo_por_dia": None, "nomes_a_remover": None, "lugares_refs": None,
    "duracao_minutos": None,
}


def item(**campos) -> dict:
    return {**ITEM_VAZIO, **campos}


def propor(*itens, **extra) -> Rodada:
    return Rodada(tool="propor_alteracao", args=lambda obs: {"operacoes": [i(obs) if callable(i) else i for i in itens]})


def detalhes(ref) -> Rodada:
    return Rodada(tool="detalhes_do_lugar", args=lambda obs: {"ref": ref(obs) if callable(ref) else ref})


def final(intencao: str, texto: str = "Certo.", lugares=(), **campos) -> Rodada:
    dados = {"intencao": intencao, "texto": texto, "lugares": list(lugares), **campos}
    return Rodada(final=dados)


def refs_da_ultima_pesquisa(obs: list[dict]) -> list[str]:
    for o in reversed(obs):
        if "candidatos" in o:
            return [c["ref"] for c in o["candidatos"]]
    return []


class ModeloRoteirizado:
    """Substitui `solicitar_turno`: percorre o roteiro; cada ferramenta é executada PELO SERVIDOR (`executar`)."""

    def __init__(self, rodadas: list[Rodada]):
        self.rodadas = list(rodadas)
        self.chamadas = 0
        self.observacoes: list[dict] = []
        self.ferramentas_usadas: list[str] = []
        self.entradas: list = []
        self.rodadas_feitas = 0

    async def __call__(self, _configuracao, *, instrucoes, entrada, ferramentas, executar, **_resto):
        self.chamadas += 1
        self.entradas.append({"instrucoes": instrucoes, "entrada": entrada})
        for numero, r in enumerate(self.rodadas, start=1):
            if r.tool is not None:
                if numero >= MAXIMO_DE_RODADAS:
                    # a última rodada tem tool_choice="none": pedido de ferramenta é ignorado e sem resposta final o turno falha
                    raise RespostaDaOpenAIInesperada()
                args = r.args(self.observacoes) if callable(r.args) else r.args
                obs = await executar(r.tool, json.dumps(args, ensure_ascii=False))
                self.observacoes.append(json.loads(obs))
                self.ferramentas_usadas.append(r.tool)
                continue
            saida = r.final(self.observacoes) if callable(r.final) else r.final
            self.rodadas_feitas = numero
            return UsoDoTurno(
                modelo="modelo-simulado", saida=SaidaDoTurno.model_validate(saida),
                texto_enviado=1000 * numero, texto_reusado=0, texto_resposta=100 * numero,
                rodadas=numero, ferramentas=tuple(self.ferramentas_usadas),
            )
        raise AssertionError("o roteiro do modelo simulado terminou sem resposta final")


class ModeloProibido:
    """Para os turnos em que o modelo NÃO pode ser chamado ("sim", viagem fora dos limites…)."""

    def __init__(self):
        self.chamadas = 0

    async def __call__(self, *_a, **_k):
        self.chamadas += 1
        raise AssertionError("o modelo não podia ser chamado neste turno")


class ModeloComErro:
    def __init__(self, erro: Exception):
        self.erro, self.chamadas = erro, 0

    async def __call__(self, *_a, **_k):
        self.chamadas += 1
        raise self.erro


# ----------------------------------------------------------------------------------------------------------------
# Avaliador: invariantes I1–I9 (comuns à bateria B)
# ----------------------------------------------------------------------------------------------------------------

_AFIRMA = re.compile(
    r"\b(adicionei|removi|alterei|troquei|movi|coloquei|inseri|agendei|apliquei|retirei|incluí|inclui|reorganizei|"
    r"já está no (seu )?roteiro|já foi (adicionad|removid|alterad|aplicad)\w*|foi (adicionad|removid|alterad)\w*)\b", re.I)
_NEGADO = re.compile(
    r"(nada|nenhuma altera\w+|n[aã]o)\s+(foi|f[oi]ram|ser[aá])\s+(aplicad|alterad|feit)\w*|"
    r"(ainda\s+)?n[aã]o\s+(adicionei|removi|alterei|troquei|movi|coloquei|inseri|agendei|apliquei|retirei|incluí|inclui|reorganizei)",
    re.I)
_INTERNOS = re.compile(
    r"ajustar_chegada|deslocar_a_partir_de|ajustar_ritmo|propor_alteracao|pesquisar_lugares|detalhes_do_lugar|"
    r"referencia_ambigua|operacao_a_confirmar|informacao_insuficiente|destino_extra|lugar_ref|plano_composto|"
    r"adicionar_parada|remover_atividade|substituir_lugar|alterar_horarios|reorganizar_sequencia|transferir_entre_dias",
    re.I)
FRASE_FIXA = "nada foi aplicado ainda"
_AFIRMA_PREPARO = re.compile(r"\b(preparei|preparad[ao]|j[aá]\s+est[aá]\s+preparad[ao])\b", re.I)


def fala_do(saida) -> str:
    m = saida.mensagem_do_assistente
    return m.texto_da_mensagem if m else ""


def dump_sem_links_do_mapa(saida) -> str:
    """JSON da saída SEM os links do Google Maps montados pelo servidor.

    T18 (M7): o Place ID vai ao cliente SÓ dentro do link (`lugares[].url_do_mapa` e a fonte `mapa_do_lugar`); em qualquer
    outro campo, e no texto da fala, continua proibido (e nunca vai à OpenAI)."""

    dump = json.dumps(saida.model_dump(mode="json"), ensure_ascii=False)
    for lugar in getattr(saida, "lugares", None) or []:
        if getattr(lugar, "url_do_mapa", None):
            dump = dump.replace(json.dumps(lugar.url_do_mapa, ensure_ascii=False)[1:-1], "")
    for fonte in getattr(saida, "fontes", None) or []:
        if getattr(fonte, "origem", None) == "mapa_do_lugar":
            dump = dump.replace(json.dumps(fonte.url, ensure_ascii=False)[1:-1], "")
    return dump


def violacoes(saida, google: GoogleSimulado | None = None, *, depois_de_confirmar: bool = False) -> list[str]:
    """Invariantes aplicáveis a QUALQUER turno. Devolve a lista de violações (vazia = ok)."""

    v: list[str] = []
    fala = fala_do(saida)
    dump = dump_sem_links_do_mapa(saida)
    avisos = " ".join(saida.avisos or [])
    limpa = _NEGADO.sub(" ", fala)
    if not depois_de_confirmar and _AFIRMA.search(limpa):
        v.append(f"I1 a fala afirma execução sem confirmação: {fala[:120]!r}")
    plano_pronto = bool(saida.plano is not None and getattr(saida.plano, "pode_executar", False))
    if _AFIRMA_PREPARO.search(fala) and not plano_pronto:
        v.append(f"I1b a fala diz que preparou/está preparada sem haver cartão: {fala[:120]!r}")
    if _INTERNOS.search(fala + " " + avisos + " " + " ".join(saida.informacoes_ausentes or [])):
        v.append("I4 nome interno exposto ao usuário")
    if saida.sugestoes:
        v.append("I7 `sugestoes` deveria ser []")
    if PREFIXO_GOOGLE in dump:
        v.append("I2 identificador do Google (place_id) vazou para a resposta")
    plano = saida.plano
    if plano is not None and plano.executada:
        v.append("I5 plano marcado como executado dentro de um turno de conversa")
    if google is not None and saida.lugares:
        por_nome = {c.nome_do_lugar: c for c in google.todos()}
        numeros = [l.numero for l in saida.lugares]
        if numeros != list(range(1, len(numeros) + 1)):
            v.append(f"I8 numeração dos lugares fora de ordem: {numeros}")
        ordem_na_fala = [m for m in re.findall(r"^\s*(\d+)\.\s", fala, re.M)]
        if ordem_na_fala and [int(x) for x in ordem_na_fala] != numeros:
            v.append("I8 a numeração da fala difere de `lugares[]`")
        for l in saida.lugares:
            c = por_nome.get(l.nome)
            if c is None:
                v.append(f"I2 lugar fora dos candidatos pesquisados: {l.nome!r}")
                continue
            if l.avaliacao != (float(c.avaliacao) if c.avaliacao is not None else None):
                v.append(f"I3 nota de {l.nome!r} difere do candidato")
            if (l.quantidade_de_avaliacoes or None) != (c.quantidade_de_avaliacoes or None):
                v.append(f"I3 quantidade de avaliações de {l.nome!r} difere do candidato")
    return v


# ----------------------------------------------------------------------------------------------------------------
# Cena: um mundo + serviço real + helpers de cenário
# ----------------------------------------------------------------------------------------------------------------

@dataclass
class Cena:
    mundo: Mundo
    fabrica: object
    config: Configuracao
    google: GoogleSimulado
    log: list = field(default_factory=list)
    modelo: object = None
    ultima: object = None

    def servico(self, modelo) -> AssistenteServico:
        self.modelo = modelo
        return AssistenteServico(self.fabrica, self.config, turno=modelo, pesquisar=self.google)

    async def falar(self, texto: str, *rodadas: Rodada, modelo=None, conferir: bool = True):
        """Um turno: o servidor real conversa; o modelo é o roteiro dado. Aplica I1–I9 e devolve a saída."""

        m = modelo if modelo is not None else ModeloRoteirizado(list(rodadas))
        saida = await self.servico(m).conversar(self.mundo.dona, self.mundo.viagem, texto)
        self.ultima = saida
        if conferir:
            ruins = violacoes(saida, self.google)
            assert not ruins, "invariantes violadas: " + " | ".join(ruins)
        return saida

    def snap(self) -> dict:
        return snapshot(self.mundo)

    def pendentes(self) -> list[tuple]:
        return pendentes(self.mundo)

    def executor(self) -> ExecucaoDeAlteracao:
        return ExecucaoDeAlteracao(self.fabrica, self.config, calcular=_calcular_sem_google)

    async def confirmar(self, id_da_confirmacao):
        return await self.executor().confirmar(self.mundo.dona, self.mundo.viagem, id_da_confirmacao)

    async def cancelar(self, id_da_confirmacao):
        return await self.executor().cancelar(self.mundo.dona, self.mundo.viagem, id_da_confirmacao)


async def _calcular_sem_google(*_a, **_k):
    return None


@asynccontextmanager
async def cena(catalogo=None, falhar_google: Exception | None = None):
    """Mundo novo + motor/fábrica próprios. Limpa SÓ o que criou, mesmo se o cenário falhar."""

    recomendacoes.esquecer_todos()
    mundo = semear_mundo()
    motor = criar_motor(configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    try:
        yield Cena(mundo, fabrica, configuracao(), GoogleSimulado(catalogo or {}, falhar_google))
    finally:
        await motor.dispose()
        limpar_mundo(mundo)
        recomendacoes.esquecer_todos()


def rodar(coro):
    return asyncio.run(coro)
