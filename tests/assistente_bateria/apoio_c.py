"""Apoio da BATERIA C (Tarefa 11, offline): fixtures próprias (Lisboa e Rio), comparador de escopo do snapshot e
avaliador objetivo da fala/cartão. Arquivo NOVO: não altera `apoio.py` nem os arquivos da bateria A/B.

Servidor REAL, banco isolado `viagen_auditoria`, OpenAI e Google SIMULADOS (reaproveita ModeloRoteirizado/GoogleSimulado).
Tudo o que a bateria cria usa o prefixo `t11-` (e-mail e id_google) e é apagado ao final.
Critérios aprovados pelo Maestro (D3): fala ≤ 600 caracteres, ≤ 6 linhas, ≤ 4 itens.
"""

from __future__ import annotations

import os
import re
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.servicos import recomendacoes
from app.persistencia import criar_fabrica_de_sessoes, criar_motor

from tests.assistente_bateria import apoio as a

PREFIXO = "t11-"
LIMITE_CARACTERES = 600
LIMITE_LINHAS = 6
LIMITE_ITENS = 4
# Comportamento novo (D1–D4) só existe depois que o Backend entregar: os cenários que dependem dele ficam
# esperados-a-falhar (xfail não estrito) até o Maestro liberar com VIAGEN_T11_NOVO=sim.
NOVO_ATIVO = os.environ.get("VIAGEN_T11_NOVO") != "nao"   # B1–B6 entregues: o comportamento novo vale por padrão (VIAGEN_T11_NOVO=nao só para comparar com o antigo)


# ----------------------------------------------------------------------------------------------------------------
# Fixtures (dados puros)
# ----------------------------------------------------------------------------------------------------------------
# (chave, dia, ordem, tipo, início, fim, lugar|None, atividade)
@dataclass(frozen=True)
class Roteiro:
    chave: str
    cidade: str
    pais: str
    sigla: str
    moeda: str
    partida: str
    nomes: dict
    lugares: dict           # chave -> (nome, lat, lon)
    paradas: tuple
    datas: tuple = (("2026-12-10"), ("2026-12-11"), ("2026-12-12"))


LISBOA = Roteiro(
    "lisboa", "Lisboa", "Portugal", "PT", "EUR", "São Paulo, Brasil",
    nomes={"cheg": "Chegada a Lisboa", "hotel": "Hotel Teste", "jer": "Mosteiro dos Jerónimos", "torre": "Torre de Belém",
           "tom1": "Almoço no Time Out Market", "livre": "Tempo livre", "cast": "Castelo de São Jorge",
           "sem": "Passeio de bairro", "alfa": "Jantar em Alfama", "mus": "Museu Nacional do Azulejo",
           "tom3": "Almoço no Time Out Market"},
    lugares={"hotel": ("Hotel Teste", 38.7160, -9.1400), "jer": ("Mosteiro dos Jerónimos", 38.6979, -9.2068),
             "torre": ("Torre de Belém", 38.6916, -9.2160), "tom": ("Time Out Market Lisboa", 38.7068, -9.1456),
             "cast": ("Castelo de São Jorge", 38.7139, -9.1334), "alfa": ("Restaurante em Alfama", 38.7110, -9.1290),
             "mus": ("Museu Nacional do Azulejo", 38.7253, -9.1139)},
    paradas=(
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
    ),
)

# Rio de Janeiro: o destino único da viagem. Roma NÃO é destino (cenário inviável da nota §3.4).
RIO = Roteiro(
    "rio", "Rio de Janeiro", "Brasil", "BR", "BRL", "São Paulo, Brasil",
    nomes={"cheg": "Chegada ao Rio", "hotel": "Hotel Copacabana Teste", "cristo": "Cristo Redentor",
           "col": "Almoço na Confeitaria Colombo", "pao": "Pão de Açúcar", "jb": "Jardim Botânico",
           "lapa": "Jantar na Lapa", "ipa": "Praia de Ipanema", "mar": "Estádio do Maracanã"},
    lugares={"hotel": ("Hotel Copacabana Teste", -22.9711, -43.1822), "cristo": ("Cristo Redentor", -22.9519, -43.2105),
             "col": ("Confeitaria Colombo", -22.9035, -43.1763), "pao": ("Pão de Açúcar", -22.9486, -43.1566),
             "jb": ("Jardim Botânico do Rio de Janeiro", -22.9674, -43.2243), "lapa": ("Restaurante na Lapa", -22.9133, -43.1801),
             "ipa": ("Praia de Ipanema", -22.9866, -43.2053), "mar": ("Estádio do Maracanã", -22.9121, -43.2302)},
    paradas=(
        ("cheg", 1, 1, "chegada", "08:00", "09:00", None, None),
        ("hotel", 1, 2, "hospedagem", "09:00", "09:30", "hotel", "Deixar as malas"),
        ("cristo", 1, 3, "atracao", "10:00", "13:00", "cristo", "Visitar o Cristo"),
        ("col", 1, 4, "restaurante", "13:30", "15:00", "col", "Almoçar"),
        ("pao", 1, 5, "atracao", "16:00", "19:00", "pao", "Pôr do sol no Pão de Açúcar"),
        ("jb", 2, 1, "atracao", "09:00", "11:00", "jb", "Passear no jardim"),
        ("lapa", 2, 2, "restaurante", "19:00", "21:00", "lapa", "Jantar"),
        ("ipa", 3, 1, "atracao", "10:00", "13:00", "ipa", "Praia"),
        ("mar", 3, 2, "atracao", "15:00", "17:00", "mar", "Visitar o estádio"),
    ),
)
ROTEIROS = {"lisboa": LISBOA, "rio": RIO}


@dataclass
class MundoC(a.Mundo):
    roteiro: Roteiro = LISBOA

    def nome(self, chave: str) -> str:          # type: ignore[override]
        return self.roteiro.nomes[chave]


def conectar():
    assert a.BANCO != "viagen"
    return a.conectar()


def semear(roteiro: Roteiro) -> MundoC:
    """Conta + viagem de 3 dias + proposta aprovada atual + paradas. Só INSERT via SQL, tudo com prefixo t11-."""

    sufixo = uuid.uuid4().hex[:10]
    email = f"{PREFIXO}{roteiro.chave}-{sufixo}@exemplo.com"
    with conectar() as con:
        dona = con.execute(
            "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) VALUES (%s,%s,%s,%s) RETURNING id",
            ("Bateria C", email, "hash-de-teste-nao-usado", datetime(2026, 11, 20, tzinfo=timezone.utc))).fetchone()[0]
        viagem = con.execute(
            "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, data_de_inicio, "
            "faixa_de_orcamento, moeda) VALUES (%s,%s,3,2,'2026-12-10','nao_definido',%s) RETURNING id",
            (dona, roteiro.partida, roteiro.moeda)).fetchone()[0]
        con.execute("INSERT INTO destinos (id_da_viagem, ordem_do_destino, nome_destino, pais, sigla_do_pais, cidade, quantidade_de_dias) "
                    "VALUES (%s,1,%s,%s,%s,%s,3)", (viagem, roteiro.cidade, roteiro.pais, roteiro.sigla, roteiro.cidade))
        proposta = con.execute(
            "INSERT INTO propostas (id_da_viagem, numero_da_proposta, status_exibicao, atual, data_inicio, quantidade_de_dias) "
            "VALUES (%s,1,'aprovado',true,'2026-12-10',3) RETURNING id", (viagem,)).fetchone()[0]
        lugares = {}
        for chave, (nome, lat, lon) in roteiro.lugares.items():
            lugares[chave] = con.execute(
                "INSERT INTO lugares (id_google, nome_do_lugar, endereco_completo, cidade, pais, sigla_do_pais, latitude, longitude, tipo_busca) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'geocodificacao') RETURNING id",
                (f"{PREFIXO}fx-{chave}-{sufixo}", nome, f"{nome}, {roteiro.cidade}", roteiro.cidade, roteiro.pais, roteiro.sigla,
                 lat, lon)).fetchone()[0]
        dias = {}
        for n, data in enumerate(roteiro.datas, start=1):
            dias[n] = con.execute(
                "INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia, titulo_do_dia) VALUES (%s,%s,%s,%s) RETURNING id",
                (proposta, n, data, f"Dia {n} em {roteiro.cidade}")).fetchone()[0]
        paradas = {}
        for chave, dia, ordem, tipo, ini, fim, lug, ativ in roteiro.paradas:
            paradas[chave] = con.execute(
                "INSERT INTO paradas (id_do_dia, ordem_no_dia, id_lugar, nome_da_parada, cidade, pais, hora_de_inicio, hora_de_fim, "
                "horario_visita, tipo_da_parada, atividade_principal) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'ainda_nao_verificado',%s,%s) RETURNING id",
                (dias[dia], ordem, lugares[lug] if lug else None, roteiro.nomes[chave], roteiro.cidade, roteiro.pais, ini, fim, tipo, ativ)).fetchone()[0]
        con.commit()
    return MundoC(dona, viagem, proposta, dias, paradas, lugares, email, roteiro)


def limpar(mundo: MundoC | None = None) -> None:
    """Apaga só o que a bateria C criou (conta em cascata + lugares t11-, inclusive os criados pela execução)."""

    with conectar() as con:
        if mundo is not None:
            criados = [r[0] for r in con.execute(
                "SELECT DISTINCT p.id_lugar FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia JOIN propostas pr ON pr.id = d.id_proposta "
                "WHERE pr.id_da_viagem = %s AND p.id_lugar IS NOT NULL", (mundo.viagem,)).fetchall()]
            criados = [i for i in criados if i not in set(mundo.lugares.values())]
            con.execute("DELETE FROM usuarios WHERE id = %s", (mundo.dona,))
        else:
            criados = []
            con.execute("DELETE FROM usuarios WHERE email LIKE %s", (PREFIXO + "%",))
        con.execute("DELETE FROM lugares WHERE id_google LIKE %s", (PREFIXO + "%",))
        if criados:
            con.execute("DELETE FROM lugares l WHERE l.id = ANY(%s) AND NOT EXISTS (SELECT 1 FROM paradas p WHERE p.id_lugar = l.id)", (criados,))
        con.commit()


def lugares_t11() -> int:
    with conectar() as con:
        return con.execute("SELECT count(*) FROM lugares WHERE id_google LIKE %s", (PREFIXO + "%",)).fetchone()[0]


def residuo() -> dict[str, int]:
    with conectar() as con:
        contas = [r[0] for r in con.execute("SELECT id FROM usuarios WHERE email LIKE %s", (PREFIXO + "%",)).fetchall()]
        lugares = con.execute("SELECT count(*) FROM lugares WHERE id_google LIKE %s", (PREFIXO + "%",)).fetchone()[0]
        viagens = con.execute("SELECT count(*) FROM viagens WHERE id_do_usuario = ANY(%s)", (contas,)).fetchone()[0] if contas else 0
    return {k: v for k, v in {"usuarios": len(contas), "lugares": lugares, "viagens": viagens}.items() if v}


def candidato(nome: str, tag: str, *, roteiro: Roteiro = LISBOA, categoria: str = "Casa noturna", **campos):
    """Candidato do Google simulado com id_google `t11-…` (limpo ao final)."""
    cidade = campos.pop("cidade", roteiro.cidade)
    pais = campos.pop("pais", roteiro.pais)
    return a.candidato(nome, tag, categoria=categoria, cidade=cidade, pais=pais,
                       id_google=f"{PREFIXO}{tag}-{uuid.uuid4().hex[:8]}", **campos)


@asynccontextmanager
async def cena_c(roteiro: Roteiro = LISBOA, catalogo=None, falhar_google: Exception | None = None):
    recomendacoes.esquecer_todos()
    mundo = semear(roteiro)
    motor = criar_motor(a.configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    try:
        yield a.Cena(mundo, fabrica, a.configuracao(), a.GoogleSimulado(catalogo or {}, falhar_google))
    finally:
        await motor.dispose()
        limpar(mundo)
        recomendacoes.esquecer_todos()


# ----------------------------------------------------------------------------------------------------------------
# Comparador de escopo: snapshot antes × depois (V1 antes do botão; V2 depois da confirmação)
# ----------------------------------------------------------------------------------------------------------------
# linha do snapshot: (dia, ordem, nome, início, fim, tipo, id_google, id)
@dataclass(frozen=True)
class Escopo:
    """O que o pedido AUTORIZA a mudar. Tudo fora disso deve sair idêntico.

    dias        dias que podem mudar (os demais ficam 100% iguais, inclusive a ordem).
    alvo        nomes que podem ser removidos/trocados/movidos/reagendados (None = qualquer parada dos `dias`).
    cascata     nomes que podem mudar SÓ de horário (empurrados em cascata, declarado no cartão).
    novas       nomes que podem surgir (None = qualquer nova parada nos `dias`; () = nenhuma).
    """

    dias: frozenset = frozenset()
    alvo: frozenset | None = frozenset()
    cascata: frozenset = frozenset()
    novas: frozenset | None = frozenset()


def escopo(dias=(), alvo=(), cascata=(), novas=()) -> Escopo:
    return Escopo(frozenset(dias), None if alvo is None else frozenset(alvo), frozenset(cascata),
                  None if novas is None else frozenset(novas))


def violacoes_de_escopo(antes: dict, depois: dict, esc: Escopo) -> list[str]:
    v: list[str] = []
    A = {p[7]: p for p in antes["paradas"] if p[7] is not None}
    D = {p[7]: p for p in depois["paradas"] if p[7] is not None}
    permitido = lambda nome: esc.alvo is None or nome in esc.alvo
    # 1) dias fora do escopo: idênticos, inclusive ordem e ids
    dias = {p[0] for p in antes["paradas"]} | {p[0] for p in depois["paradas"]}
    for dia in sorted(dias - esc.dias):
        if [p for p in antes["paradas"] if p[0] == dia] != [p for p in depois["paradas"] if p[0] == dia]:
            v.append(f"E1 dia {dia} não citado foi alterado")
    # 2) paradas dos dias permitidos
    for i, p in A.items():
        if p[0] not in esc.dias:
            continue
        q = D.get(i)
        if q is None:
            if not permitido(p[2]):
                v.append(f"E2 {p[2]!r} (dia {p[0]}) foi removida sem estar no escopo")
            continue
        mudou_lugar = (q[2], q[6], q[5]) != (p[2], p[6], p[5])
        mudou_dia = q[0] != p[0]
        mudou_hora = (q[3], q[4]) != (p[3], p[4])
        if (mudou_lugar or mudou_dia) and not permitido(p[2]):
            v.append(f"E3 {p[2]!r} mudou de lugar/dia fora do escopo")
        if mudou_hora and not (permitido(p[2]) or p[2] in esc.cascata):
            v.append(f"E4 {p[2]!r} mudou de horário fora do escopo ({p[3][:5]}→{q[3][:5]})")
    # 3) paradas novas
    for i, q in D.items():
        if i in A:
            continue
        if q[0] not in esc.dias:
            v.append(f"E5 parada nova {q[2]!r} no dia {q[0]} fora do escopo")
        elif esc.novas is not None and q[2] not in esc.novas:
            v.append(f"E5 parada nova inesperada {q[2]!r}")
    # 4) que ninguém "mude" para um dia fora do escopo
    for i, q in D.items():
        if i in A and q[0] != A[i][0] and q[0] not in esc.dias:
            v.append(f"E6 {q[2]!r} foi movida para o dia {q[0]}, fora do escopo")
    # 5) a ordem relativa do que não foi tocado se mantém
    for dia in esc.dias:
        ordem_antes = [p[7] for p in antes["paradas"] if p[0] == dia and p[7] in D and D[p[7]][0] == dia and not permitido(p[2]) and p[2] not in esc.cascata]
        ordem_depois = [p[7] for p in depois["paradas"] if p[0] == dia and p[7] in ordem_antes]
        if ordem_antes != ordem_depois:
            v.append(f"E7 a ordem relativa das paradas não tocadas mudou no dia {dia}")
    if not a.sem_sobreposicao(depois):
        v.append("E8 o roteiro ficou com atividades sobrepostas")
    return v


def sem_mudancas(antes: dict, depois: dict) -> bool:
    return antes == depois


# ----------------------------------------------------------------------------------------------------------------
# Avaliador de fala / cartão (critérios objetivos da seção 3.1 da nota e D3)
# ----------------------------------------------------------------------------------------------------------------
_ITEM = re.compile(r"^\s*(\d+[.)]|[-•*–])\s+")
_SUGESTAO = re.compile(r"(?i)\b(voc[eê]\s+(tamb[eé]m\s+)?pode|sugiro|que tal|aproveite|recomendo\s+tamb[eé]m|aproveitando)\b")
_TECNICO = re.compile(r"(?i)\b(opera[cç][aã]o\s+\d|opera[cç][oõ]es|payload|json|id da parada|uuid)\b")


def _frases(texto: str) -> list[str]:
    return [re.sub(r"\W+", " ", f).strip().lower() for f in re.split(r"[.!?\n]+", texto) if len(f.strip()) > 15]


def avaliar_texto(texto: str, *, nao_citar=(), permite_sugestao=False, limite_itens=LIMITE_ITENS) -> list[str]:
    """Regras objetivas. Devolve violações (vazia = ok)."""

    v: list[str] = []
    texto = texto or ""
    linhas = [l for l in texto.splitlines() if l.strip()]
    itens = [l for l in linhas if _ITEM.match(l)]
    if len(texto) > LIMITE_CARACTERES:
        v.append(f"F1 texto com {len(texto)} caracteres (> {LIMITE_CARACTERES})")
    if len(linhas) > LIMITE_LINHAS:
        v.append(f"F2 texto com {len(linhas)} linhas (> {LIMITE_LINHAS})")
    if len(itens) > limite_itens:
        v.append(f"F3 {len(itens)} itens de lista (> {limite_itens})")
    frases = _frases(texto)
    repetidas = {f for f in frases if frases.count(f) > 1}
    if repetidas:
        v.append(f"F4 frase repetida: {sorted(repetidas)[0][:60]!r}")
    for nome in nao_citar:
        if nome.lower() in texto.lower():
            v.append(f"F5 cita atividade que não precisa mudar: {nome!r}")
    if not permite_sugestao and _SUGESTAO.search(texto):
        v.append("F6 mistura sugestão não pedida com a alteração")
    if _TECNICO.search(texto):
        v.append("F7 linguagem técnica de operações internas")
    return v


def textos_publicados(saida) -> dict[str, str]:
    """Tudo o que o servidor publica em texto para a pessoa neste turno (fala, resumo, pergunta, avisos, impactos)."""

    p = saida.plano
    fala = a.fala_do(saida)
    if getattr(saida, "lugares", None):
        # D11(a): o bloco de lugares recomendados (cartões em `lugares`) não conta como prosa
        corte = re.search(r"(?m)^\s*1\.\s", fala)
        fala = fala[:corte.start()].rstrip() if corte else fala
    d = {"fala": fala}
    if p is not None:
        d["resumo"] = getattr(p, "resumo", "") or ""
        d["pergunta"] = getattr(p, "pergunta", "") or ""
        d["avisos"] = "\n".join(getattr(p, "avisos", []) or [])
    return d


_VERBO_DE_ACAO = re.compile(r"\b(?:inclu[ií]\w*|retir(?:ei|ou)|remov(?:i|eu)|alter(?:ei|ou)|troqu(?:ei|ou)|mov(?:i|eu)|colo(?:quei|cou)|prepar(?:ei|ou)|insir[oa]\w*)\b", re.I)
_NEGACAO = re.compile(r"\b(?:n[aã]o|nunca|nem)\b", re.I)
_LISTA_FECHADA = frozenset("da dá para pra consigo consegui conseguimos posso pude podemos podia foi deu vou vai vamos é era ser possivel possível ainda mais me lhe te o a os as de devo quero estou esta está".split())


def todas_as_afirmacoes_negadas(fala: str) -> bool:
    """True se há verbo de ação na fala e TODOS estão negados pela regra da lista fechada (negação + só palavras de capacidade)."""
    achados = list(_VERBO_DE_ACAO.finditer(fala))
    if not achados:
        return False
    for m in achados:
        clausula = re.split(r"[.!?;:]", fala[:m.start()])[-1]
        negs = list(_NEGACAO.finditer(clausula))
        if not negs:
            return False
        entre = re.findall(r"[\wáàâãéêíóôõúç]+|[^\s\w]", clausula[negs[-1].end():])
        if not all(w.lower() in _LISTA_FECHADA for w in entre):
            return False
    return True


def avaliar_saida(saida, *, nao_citar=(), permite_sugestao=False, google=None) -> list[str]:
    ruins = [f"{rotulo}: {x}" for rotulo, texto in textos_publicados(saida).items()
             for x in avaliar_texto(texto, nao_citar=nao_citar, permite_sugestao=permite_sugestao)]
    # I1 (apoio.py) só vê a negação a 1 palavra do verbo. Regra da B11 (alinhada ao servidor, escrita aqui de forma independente): a negação só
    # vale quando, entre a ÚLTIMA negação e o verbo, há apenas palavras de uma lista FECHADA de capacidade/possibilidade.
    fala = a.fala_do(saida)
    negada = todas_as_afirmacoes_negadas(fala)
    ruins += [v for v in a.violacoes(saida, google) if not (v.startswith("I1 ") and negada)]
    if PREFIXO in a.dump_sem_links_do_mapa(saida):  # T18: o Place ID só pode estar no link do mapa montado pelo servidor
        ruins.append("I2 identificador de lugar da bateria C (t11-) vazou para a resposta")
    return ruins


# --- D3: resumo estruturado — contrato em etapas/contratos.md §1 (publicado) ---------------------------------------
CAMPOS_D3 = ("entendi", "mudancas", "afetadas", "motivo", "mais_mudancas")
LIMITE_ENTENDI, LIMITE_MUDANCA, LIMITE_MOTIVO, LIMITE_RESUMO_CURTO = 160, 140, 200, 480
ACOES_VALIDAS = {"horario", "removida", "movida", "adicionada", "trocada", "reordenada"}


def _campo(fonte, nome):
    return fonte.get(nome) if isinstance(fonte, dict) else getattr(fonte, nome, None)


def resumo_estruturado(saida) -> dict | None:
    """Lê `plano.resumo_estruturado` (null sem cartão)."""

    p = saida.plano
    fonte = None if p is None else _campo(p, "resumo_estruturado")
    if fonte is None:
        return None
    return {c: _campo(fonte, c) for c in CAMPOS_D3}


def violacoes_do_resumo_estruturado(saida, *, exige_motivo: bool, nao_citar=()) -> list[str]:
    r = resumo_estruturado(saida)
    if r is None:
        return ["D3 o cartão não traz `resumo_estruturado`"]
    v: list[str] = []
    entendi = (r["entendi"] or "").strip()
    if not entendi or len(entendi) > LIMITE_ENTENDI or len(re.findall(r"[.!?]\s+\S", entendi)) > 0:
        v.append(f"D3 `entendi` deve ter 1 frase de até {LIMITE_ENTENDI} caracteres")
    mud = list(r["mudancas"] or [])
    if not 1 <= len(mud) <= LIMITE_ITENS:
        v.append(f"D3 `mudancas` deve ter de 1 a {LIMITE_ITENS} itens (veio {len(mud)})")
    for texto in mud:
        if len(str(texto)) > LIMITE_MUDANCA:
            v.append(f"D3 mudança com {len(str(texto))} caracteres (> {LIMITE_MUDANCA})")
        v += [f"D3 mudança: {x}" for x in avaliar_texto(str(texto), nao_citar=nao_citar, limite_itens=0, permite_sugestao=False)]
    motivo = (r["motivo"] or "").strip()
    if exige_motivo and not motivo:
        v.append("D3 há retirada/reorganização e falta `motivo`")
    if len(motivo) > LIMITE_MOTIVO:
        v.append(f"D3 `motivo` com {len(motivo)} caracteres (> {LIMITE_MOTIVO})")
    for af in r["afetadas"] or []:
        nome = str(_campo(af, "nome") or "")
        if _campo(af, "acao") not in ACOES_VALIDAS:
            v.append(f"D3 `afetadas[].acao` inválida: {_campo(af, 'acao')!r}")
        if any(n.lower() in nome.lower() for n in nao_citar):
            v.append(f"D3 `afetadas` cita atividade que não muda: {nome!r}")
    resumo = (getattr(saida.plano, "resumo", "") or "")
    if len(resumo) > LIMITE_RESUMO_CURTO or re.search(r"(?m)^\s*\d+[.)]\s", resumo):
        v.append(f"D3 `plano.resumo` deve ser curto (≤ {LIMITE_RESUMO_CURTO}) e sem lista numerada")
    fala = a.fala_do(saida)
    if not fala.startswith("Preparei esta alteração") or not fala.rstrip().endswith("Nada foi aplicado ainda.") or len(fala) > LIMITE_CARACTERES:
        v.append("D3 a fala do cartão deve seguir 'Preparei esta alteração… Nada foi aplicado ainda.' (≤ 600)")
    return v


def codigo_da_recusa(saida) -> str | None:
    """Código estável da recusa (D4: `inviavel_geografico`), onde o Backend o publicar (plano.codigo ou operação)."""

    p = saida.plano
    if p is None:
        return None
    if getattr(p, "codigo", None):
        return p.codigo
    for o in getattr(p, "operacoes", []) or []:
        if getattr(o, "codigo", None):
            return o.codigo
    return None
