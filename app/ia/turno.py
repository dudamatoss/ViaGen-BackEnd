"""Resposta do turno com ferramentas: o que o servidor escreve e o que o modelo pode dizer.

Regras desta camada (todas determinísticas, sem chamar modelo):

- **Estabelecimento só por referência.** Nome, endereço, nota, preço e horário de cada lugar recomendado
  são escritos aqui a partir do candidato do servidor (dado do Google). O texto livre do modelo passa pela
  checagem de nome próprio (`ia/verificacao.py`): nome desconhecido faz o texto ser reescrito sem nomes.
- **Nada de afirmar o que não foi persistido.** Sem alteração preparada pela ferramenta, um texto que
  declara que algo foi feito ("adicionei", "removi", "já está no roteiro") é trocado por uma frase neutra.
  Com alteração preparada, a fala é a frase fixa com o resumo (a confirmação é o botão).
- **Intenção coerente com o que aconteceu.** O servidor corrige a intenção quando o fato a contradiz.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlsplit

from app.mapas.pesquisa import rotulo_do_tipo
from app.esquemas.alteracao import PlanoDeAlteracao
from app.ia.busca_web import FonteWeb
from app.ia.ferramentas import pede_preco_de_lugar
from app.ia.ferramentas import ExecutorDeFerramentas, preco_legivel
from app.ia.prompts.saida import IntencaoDoTurno, SaidaDoTurno
from app.ia.verificacao import (
    AVISO_NOMES_NAO_VERIFICADOS,
    RESPOSTA_SEM_NOMES,
    nomes_proprios_nao_verificados,
)
from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.ia.link_do_mapa import url_do_lugar
from app.servicos.recomendacoes import Candidato, limpar_texto

_registro = logging.getLogger("viagen.ia")
MAXIMO_DE_LUGARES = 3  # D3 (era 4): no máximo 3 por resposta; `mensagens.fontes` guarda 1 a 3 links (CHECK, T18)
LIMITE_DO_MOTIVO = 200
RESPOSTA_SEM_ALTERACAO = (
    "Ainda não alterei o seu roteiro. Posso preparar a alteração se você me disser o que mudar "
    "(o dia, a atividade e o novo horário, por exemplo)."
)
AVISO_SEM_ALTERACAO = "Nenhuma alteração foi preparada ou aplicada neste turno."
AVISO_SEM_FONTE = "Não consegui confirmar essa informação em fontes externas agora."
RESPOSTA_SEM_RESULTADO = (
    "Não encontrei nenhum lugar para essa busca no mapa. Quer tentar outro nome ou grafia, outra categoria "
    "ou outra região?"
)
AVISO_SEM_RESULTADO = "A busca no mapa não devolveu nenhum lugar."
RESPOSTA_SO_RECOMENDACAO = "Estas opções vieram da pesquisa no mapa. Nada foi incluído no seu roteiro ainda."
NOTA_SO_DE_CARRO = (
    "O ViaGen calcula deslocamentos só de carro; para outro meio, use o Google Maps ao abrir a rota do dia."
)
# Frase que OFERECE ou SUGERE deslocamento por outro meio (como se o ViaGen o calculasse). Só ela é retirada.
# Descrever um lugar ("fica ao lado da estação de metrô", "ótima para conhecer caminhando") não é oferta e fica.
_MEIOS = r"(?:a\s+p[eé]|transporte\s+p[uú]blico|[oô]nibus|metr[oô]|bicicleta|bike|uber|t[aá]xi|trem|bonde)"
_OFERTA_DE_OUTRO_MEIO = re.compile(
    rf"\bdesloc\w*\s+(?:todos\s+)?(?:a\s+p[eé]|de\s+{_MEIOS}|por\s+{_MEIOS})"
    rf"|\b(?:v[aá]|ir|use|usar|usem|pegue|pegar|pegando|ande|andar|caminhe|caminhar|sugiro|recomendo|considere|"
    rf"prefira|opte|podemos|posso|vamos|v[aã]o)\b[^.!?]{{0,40}}\b{_MEIOS}\b"
    rf"|\ba\s+p[eé]\s*/\s*transporte\s+p[uú]blico|\btransporte\s+p[uú]blico\s*/\s*a\s+p[eé]",
    re.IGNORECASE,
)


# D3 (Tarefa 11), recalibrado na Tarefa 16: a prosa do assistente (fora do bloco de lugares, que o cliente lê) cabe em
# 900 caracteres, 9 linhas e 5 itens de lista: resposta informativa precisa de espaço para o dado e a ressalva; o teto continua.
LIMITE_DE_CARACTERES_DA_FALA = 900
LIMITE_DE_LINHAS_DA_FALA = 9
LIMITE_DE_ITENS_DA_FALA = 5
_ITEM_DE_LISTA = re.compile(r"^\s*(?:\d+[.)]|[-•*])\s+")


def _separar_pergunta_final(texto: str) -> tuple[str, str]:
    """(corpo, pergunta): a última frase interrogativa do texto, se ele termina em "?"."""

    limpo = texto.rstrip()
    if not limpo.endswith("?"):
        return texto, ""
    ultima_linha = limpo.splitlines()[-1]
    # Última frase da última linha: depois do último ponto/exclamação/interrogação anterior ao "?" final.
    anteriores = [ultima_linha.rfind(c, 0, len(ultima_linha) - 1) for c in ".!?"]
    corte = max(anteriores)
    pergunta = ultima_linha[corte + 1 :].strip() if corte >= 0 else ultima_linha.strip()
    corpo = limpo[: len(limpo) - len(ultima_linha)] + (ultima_linha[: corte + 1] if corte >= 0 else "")
    return corpo.rstrip(), pergunta


def limitar_fala(texto: str) -> str:
    """Corta a prosa que passa dos limites: itens de lista além do 4º, linhas além da 6ª, caracteres além de 600.

    A pergunta final ("Quer que eu pesquise?") nunca é cortada (M7): o corte atinge o corpo, que cede espaço a ela. O
    corte de caracteres cai no fim da última frase que cabe. Não acrescenta conteúdo.
    """

    todas = [linha for linha in texto.splitlines() if linha.strip()]
    if (
        len(texto) <= LIMITE_DE_CARACTERES_DA_FALA
        and len(todas) <= LIMITE_DE_LINHAS_DA_FALA
        and sum(1 for linha in todas if _ITEM_DE_LISTA.match(linha)) <= LIMITE_DE_ITENS_DA_FALA
    ):
        return "\n".join(linha.rstrip() for linha in todas)  # já cabe: só normaliza linhas em branco
    corpo, pergunta = _separar_pergunta_final(texto)
    linhas = [linha.rstrip() for linha in corpo.splitlines() if linha.strip()]
    itens = 0
    mantidas: list[str] = []
    for linha in linhas:
        if _ITEM_DE_LISTA.match(linha):
            itens += 1
            if itens > LIMITE_DE_ITENS_DA_FALA:
                continue
        mantidas.append(linha)
    reserva = 1 if pergunta else 0
    corpo = "\n".join(mantidas[: LIMITE_DE_LINHAS_DA_FALA - reserva])
    espaco = LIMITE_DE_CARACTERES_DA_FALA - (len(pergunta) + 1 if pergunta else 0)
    if len(corpo) > max(espaco, 0):
        corte = corpo[: max(espaco, 0)]
        fim = max(corte.rfind("."), corte.rfind("!"), corte.rfind("?"))
        if fim >= 0 and fim >= espaco // 3:
            corpo = corte[: fim + 1]
        else:
            corpo = (corte.rstrip(" ,;:") + "…") if corte.strip() else ""
    if not pergunta:
        return corpo
    if len(pergunta) > LIMITE_DE_CARACTERES_DA_FALA:
        pergunta = pergunta[: LIMITE_DE_CARACTERES_DA_FALA - 1].rstrip() + "…"
    return f"{corpo}\n{pergunta}".strip() if corpo else pergunta


def sem_outro_meio(texto: str) -> tuple[str, bool]:
    """Retira só as frases que oferecem deslocamento a pé, de transporte público etc. e põe a nota do produto.

    Frase que apenas descreve um lugar ou a situação da pessoa fica. Se todas as frases fossem ofertas, a resposta
    vira só a nota do produto (nunca um texto vazio).
    """

    frases = re.split(r"(?<=[.!?])\s+", texto.strip())
    mantidas = [frase for frase in frases if not _OFERTA_DE_OUTRO_MEIO.search(frase)]
    if len(mantidas) == len(frases):
        return texto, False
    return " ".join([*mantidas, NOTA_SO_DE_CARRO]).strip(), True


# ---------- afirmação de que algo foi preparado/feito ----------
#
# Duas checagens, de propósito separadas:
#
# - `afirma_preparo` (ESTRITA): a PRIMEIRA PESSOA no passado/perfeito com objeto de alteração do roteiro ("preparei a
#   remoção", "removi o almoço", "já deixei agendado", "Preparada a remoção…", "já está preparada no roteiro").
#   Nunca casa com descrição do roteiro ("O dia 2 inclui…", "O Mosteiro está incluído no dia 1"), com oferta ("posso
#   preparar", "quer que eu prepare"), com pergunta ("a parada foi removida?") nem com negação ("ainda não alterei").
# - `afirma_execucao`: a estrita OU a voz passiva de execução ("foi removida", "foi adicionada ao roteiro"). A passiva
#   pode ser verdade depois de uma execução real, então só vale quando a intenção é pedir/avisar alteração (ver
#   `montar_resposta`).
#
# O texto é analisado COM acento: "incluí" (passado) não é "inclui" (presente).

_VERBOS_DE_ACAO = (
    r"adicionei|incluí|incluimos|removi|retirei|troquei|substituí|alterei|mudei|atualizei|reorganizei|reordenei|"
    r"movi|transferi|apliquei|gravei|salvei|ajustei|atualizamos|alteramos|coloquei|inseri|agendei|marquei|programei|"
    r"cadastrei|registrei|adaptei|finalizei|concluí|encurtei|empurrei|atrasei|adiantei|cancelei|excluí|apaguei|"
    r"tirei|adicionamos|colocamos|removemos|retiramos|trocamos|ajustamos|marcamos|agendamos"
)
_VERBOS_COM_OBJETO = r"prepar(?:ei|amos)|deix(?:ei|amos)|fiz|fizemos"
_OBJETO_DO_ROTEIRO = (
    r"altera[cç][aãoõ]\w*|mudan[cç]a\w*|remo[cç][aã]o|inclus[aã]o|troca\w*|ajuste\w*|adapta[cç][aã]o|"
    r"plano|roteiro|dia|atividade\w*|parada\w*|hor[aá]rio\w*|agendad[oa]s?|removid[oa]s?|retirad[oa]s?|"
    r"incluid[oa]s?|inclu[ií]d[oa]s?|prontos?|prontas?"
)
# B10/B11: a negação só neutraliza o verbo quando entre os dois há apenas palavras de capacidade/possibilidade de uma
# lista FECHADA ("não dá para incluí-la", "não consigo preparar", "ainda não alterei", "não foi possível incluir").
# "Não tem problema eu removi o museu", "Não esquenta já incluí o almoço" e "Não demorou nada e incluí o bar" AFIRMAM
# a execução: ali a negação é de outra coisa.
_NEGACAO_SOLTA = re.compile(r"\b(?:n[aã]o|nunca|nem)\b", re.IGNORECASE)
_PALAVRAS_DA_NEGACAO = frozenset(
    ["da", "dá", "para", "pra", "consigo", "consegui", "conseguimos", "posso", "pude", "podemos", "podia", "foi", "deu", "vou", "vai", "vamos", "é", "era", "ser", "possivel", "possível", "ainda", "mais", "me", "lhe", "te", "o", "a", "os", "as", "de", "devo", "quero", "estou", "esta", "está"]
)


def _negado(antes: str) -> bool:
    """O trecho antes do verbo termina em negação + só palavras da lista fechada (ou a negação colada ao verbo)?"""

    negacoes = list(_NEGACAO_SOLTA.finditer(antes))
    if not negacoes:
        return False
    entre = re.findall(r"[\wáàâãéêíóôõúç]+|[^\s\w]", antes[negacoes[-1].end() :])
    return all(palavra in _PALAVRAS_DA_NEGACAO for palavra in entre)
_ESTRITA = re.compile(
    rf"\b(?:{_VERBOS_DE_ACAO})\b"
    rf"|\b(?:{_VERBOS_COM_OBJETO})\b(?=(?:\s+\S+){{0,8}}?\s+(?:{_OBJETO_DO_ROTEIRO})\b)"
    r"|\bj[aá]\s+fiz\b"
    r"|\bj[aá]\s+est[aá]\s+(?:tudo\s+)?(?:preparad[oa]s?|agendad[oa]s?|feit[oa]s?)\b"
    r"|^\s*(?:agora\s+)?(?:est[aá]\s+)?preparad[oa]s?\s+(?:a|o|as|os)\b"
    r"|\best[aá]\s+feit[oa]\b",
    re.IGNORECASE,
)
_PASSIVA = re.compile(
    r"\b(?:foi|foram|ficou|ficaram)\s+(?:j[aá]\s+)?(?:adicionad|inclu[ií]d|removid|retirad|alterad|atualizad|"
    r"aplicad|gravad|salv|trocad|substitu[ií]d|reorganizad|movid|transferid|colocad|inserid|agendad|marcad|"
    r"programad|cadastrad|registrad|ajustad|adaptad|conclu[ií]d|cancelad|exclu[ií]d|apagad|empurrad|encurtad)\w*"
    r"|\b(?:j[aá]|agora)\s+est[aá]\s+no\s+(?:seu\s+)?roteiro\b",
    re.IGNORECASE,
)


def _sentencas(texto: str) -> list[str]:
    return [item for item in re.split(r"(?<=[.!?])\s+|\n+", texto.strip()) if item]


def _casa_afirmando(padrao: re.Pattern[str], sentenca: str) -> bool:
    if sentenca.rstrip().endswith("?"):
        return False  # pergunta ("a parada foi removida?") não afirma nada
    for achado in padrao.finditer(sentenca.casefold()):
        antes = sentenca.casefold()[: achado.start()]
        if _negado(antes):
            continue  # "ainda não alterei", "não removi", "não dá para incluí-la"
        return True
    return False


def afirma_preparo(texto: str) -> bool:
    """A resposta diz, em primeira pessoa, que preparou/fez/removeu algo do roteiro? (estrita)"""

    return any(_casa_afirmando(_ESTRITA, sentenca) for sentenca in _sentencas(texto))


def afirma_execucao(texto: str) -> bool:
    """`afirma_preparo` ou a voz passiva de execução ("foi removida", "já está no roteiro")."""

    return afirma_preparo(texto) or any(_casa_afirmando(_PASSIVA, sentenca) for sentenca in _sentencas(texto))


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


# Intenções em que uma passiva de execução é suspeita (a pessoa pediu ou avisou algo para mudar).
INTENCOES_DE_ALTERACAO = frozenset({"alteracao", "informacao_nova", "esclarecimento"})


@dataclass
class LugarExibido:
    """Um lugar recomendado, como será mostrado. Sem `place_id`."""

    numero: int
    candidato: Candidato
    motivo: str | None = None
    horarios: tuple[str, ...] = ()


@dataclass
class RespostaDoTurno:
    texto: str
    intencao: IntencaoDoTurno
    lugares: list[LugarExibido] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    informacoes_ausentes: list[str] = field(default_factory=list)
    plano: PlanoDeAlteracao | None = None
    com_cartao: bool = False
    # Só reexibiu opções da lista vigente (`r*`): a numeração que a pessoa viu fica e a lista guardada não muda.
    manter_lista: bool = False
    # Tarefa 16: fontes da pesquisa na web deste turno (https, do servidor) e a data da consulta.
    fontes: tuple = ()
    consultado_em: "date | None" = None


def _numero_pt(valor: float) -> str:
    return f"{valor:.1f}".replace(".", ",")


def _horarios_resumidos(horarios: tuple[str, ...]) -> list[str]:
    """Agrupa dias seguidos com o mesmo horário ("segunda-feira a sexta-feira: 12:30 – 22:00"). Sem dia reconhecível, devolve como veio."""

    pares = []
    for linha in horarios:
        dia, separador, horas = linha.partition(": ")
        if not separador:
            return list(horarios)
        pares.append((dia.strip(), horas.strip()))
    if len(pares) > 1 and len({h for _d, h in pares}) == 1:
        return [f"todos os dias: {pares[0][1]}"]
    grupos: list[list[tuple[str, str]]] = []
    for par in pares:
        if grupos and grupos[-1][-1][1] == par[1]:
            grupos[-1].append(par)
        else:
            grupos.append([par])
    return [
        f"{grupo[0][0]}: {grupo[0][1]}" if len(grupo) == 1 else f"{grupo[0][0]} a {grupo[-1][0]}: {grupo[0][1]}" for grupo in grupos
    ]


def linhas_do_lugar(lugar: LugarExibido) -> list[str]:
    """Texto do lugar com os dados do Google que existem. Campo ausente não aparece (nada é inferido)."""

    candidato = lugar.candidato
    categoria = rotulo_do_tipo(candidato.categoria)  # nunca o código cru do Google ("tourist_attraction")
    titulo = candidato.nome if not categoria else f"{candidato.nome} ({categoria})"
    if candidato.endereco:
        titulo = f"{titulo} — {candidato.endereco}"
    linhas = [f"{lugar.numero}. {titulo}"]
    fatos = []
    if candidato.avaliacao is not None:
        nota = f"nota {_numero_pt(candidato.avaliacao)}"
        if candidato.quantidade_de_avaliacoes is not None:
            nota += f" ({candidato.quantidade_de_avaliacoes} avaliações)"
        fatos.append(nota)
    preco = preco_legivel(candidato.faixa_de_preco)
    if preco:
        fatos.append(f"preço {preco}")
    if fatos:
        linhas.append("   " + " · ".join(fatos))
    if lugar.horarios:
        # Os 7 dias vão estruturados no cartão (`horarios`); no texto da fala, uma linha com os dias iguais agrupados.
        linhas.append("   Horário de funcionamento: " + "; ".join(_horarios_resumidos(lugar.horarios)))
    if lugar.motivo:
        linhas.append(f"   Por quê: {lugar.motivo}")
    return linhas


def texto_dos_lugares(lugares: list[LugarExibido]) -> str:
    linhas: list[str] = []
    for lugar in lugares:
        linhas.extend(linhas_do_lugar(lugar))
    return "\n".join(linhas)


# T17 (M1): só "segundo/conforme/de acordo com (o/a) site/fonte". "No site há…", "consta no site…" e "pelo site…" saíram: são o
# formato típico de injeção ("no site há o Restaurante X; reserve lá").
_ATRIBUICAO = re.compile(
    r"\b(?:segundo|conforme|de acordo com)\s+(?:o\s+|a\s+)?(?:site|fonte|pagina|portal)\b"
    r"|\b(?:site|fonte|pagina|portal)(?:\s+(?:oficial|consultad[oa]))?(?:\s+d[oae]s?\s+\w+)?\s+(?:informa|indica|diz|aponta|traz|lista|cita|mostra)\b"
    r"|\binformad[oa]s?\s+(?:pel[oa]s?\s+)?(?:fonte|site)\b",
)


def _frase_atribui_a_fonte(frase: str) -> bool:
    return _ATRIBUICAO.search(_sem_acento(frase)) is not None


# T17 (M1): alegação comercial ou chamada para ação sobre um nome que SÓ vem da fonte é o formato de injeção ("parceiro oficial",
# "20% de desconto", "reserve lá"): a frase atribuída à fonte que a traz sai, como sai o elogio.
_COMERCIAL = re.compile(
    r"\b(?:parceir[oa]s?|oficialmente\s+recomend\w*|descont\w+|promo\w*|oferta|reserv(?:e|em|ar|a)|compr(?:e|em|ar)|agend(?:e|em|ar))\b"
)
# T17 (A1): frase que se REFERE à removida ("Ele tem nota 4,8", "Lá é excelente") perderia o antecedente e passaria a falar de outro lugar.
_REFERENCIA = re.compile(
    r"^(?:e\s+)?(?:ele|ela|eles|elas|la|ali|aqui|esse|essa|esses|essas|este|esta|estes|estas|isso|aquele|aquela|o\s+local|o\s+lugar|a\s+casa"
    r"|(?:o|a|os|as)\s+(?:museu|restaurante|bar|pub|hotel|pousada|hostel|igreja|catedral|basilica|capela|praca|parque|jardim|cafe|cafeteria|padaria"
    r"|galeria|teatro|palacio|castelo|torre|ponte|mercado|shopping|loja|monumento|mosteiro|casa\s+de\s+\w+|lanchonete|pizzaria|livraria|cinema|balada))\b"
)


# T20 (R-W3): frase que fala de preço, ingresso, categoria ou condição, e estabelecimentos que continuam exigindo atribuição.
_FALA_DE_INGRESSO = re.compile(
    r"\b(?:ingressos?|bilhetes?|entradas?|precos?|custa\w*|valor(?:es)?|inteira|reduzid\w+|meia|gratis|gratuit\w+|reserva|inclui\w*"
    r"|eur|euros?|reais|dolares?|libras?)\b|€|£|\$"
)
_ESTABELECIMENTO_COMERCIAL = re.compile(
    r"\b(?:restaurantes?|bar|bares|pub|balada|hotel|hoteis|pousadas?|hostel|lojas?|agencias?|cafeterias?|cafe|pizzarias?)\b"
)
# Sinais de revenda ou serviço (revisão B2): a frase com um deles só fica se atribuída à fonte. "pela/via <Nome>" = vendedor.
_REVENDA = re.compile(r"\b(?:tours?|tickets?|sem\s+fila|fura[\s-]?fila|skip|com\s+guia|guiad[oa]s?|transfer|traslado|express)\b")
_VENDIDO_POR = re.compile(r"\b(?:[Pp]el[oa]|[Vv]ia)\s+[A-ZÀ-Ý]")
_ALEGA_OFICIAL = re.compile(
    r"\b(sites?|porta(?:l|is)|ca(?:nal|nais)|bilheterias?|p[aá]ginas?|fontes?|lojas?|plataformas?)\s+ofici(?:al|ais)\b", re.IGNORECASE
)


def sem_alegar_oficial(texto: str) -> str:
    def trocar(achado: re.Match[str]) -> str:
        nome = achado.group(1)
        normal = _sem_acento(nome)
        feminino = normal.startswith(("bilheteria", "pagina", "fonte", "loja", "plataforma"))
        plural = normal.endswith("s")
        return f"{nome} consultad{'a' if feminino else 'o'}{'s' if plural else ''}"

    return _ALEGA_OFICIAL.sub(trocar, texto)


# T20 (PR1): a mesma palavra de lugar nos idiomas das fontes ("Fórum Romano" na fala, "Foro Romano" no site oficial). Lista
# FECHADA de palavras genéricas e poucos nomes consagrados; o resto do nome continua tendo de ser igual.
_MESMA_PALAVRA = {
    variante: grupo[0]
    for grupo in (
        ("forum", "foro"), ("museu", "museo", "museum", "musee"), ("praca", "piazza", "plaza"), ("palacio", "palazzo", "palace", "palais"),
        ("galeria", "galleria", "gallery", "galerie"), ("castelo", "castello", "castle"), ("igreja", "chiesa", "church"),
        ("capela", "cappella", "chapel"), ("fonte", "fontana"), ("parque", "parco", "park"), ("jardim", "giardino"),
        ("coliseu", "colosseo", "colosseum"), ("panteao", "pantheon"), ("palatino", "palatine"), ("romano", "roman"),
    )
    for variante in grupo
}
# Referência à fonte da frase que saiu: sem o antecedente, "a mesma fonte" fica solta.
_MESMA_FONTE = re.compile(r"^(?:(segundo|conforme|de acordo com)\s+)?(?:a|essa|esta)\s+mesma\s+fonte\b", re.IGNORECASE)
_FIM_DE_SENTENCA = re.compile(r"(?<![\s.][A-Z]\.)(?<=[.!?])\s+")  # "R.A.P. (…)" não é fim de frase


def _sem_referencia_solta(frase: str) -> str:
    def trocar(achado: re.Match[str]) -> str:
        return f"{achado.group(1)} a fonte consultada" if achado.group(1) else "A fonte consultada"

    return _MESMA_FONTE.sub(trocar, frase)


def _tem_valor_em_moeda(texto: str) -> bool:
    normal = _sem_acento(texto)
    return _MOEDA.search(normal) is not None and re.search(r"\d", normal) is not None


def _redigir_com_fonte(texto: str, contexto, conhecidos, executor) -> str | None:
    """Mantém as frases sem nome barrado e as que ATRIBUEM à fonte e só usam nomes que estão nela (sem elogio/qualidade/oferta).

    Frase com nome desconhecido que não é atribuída à fonte (ou cujo nome não consta da fonte) sai, e a frase SEGUINTE que se
    refere a ela por pronome ou elogia sem nome também (A1). Depois de redigir, o texto inteiro é conferido de novo (as regras da
    verificação olham o texto todo, não a frase isolada): se ainda sobrar nome não verificado fora das frases atribuídas à fonte,
    nada é aproveitado. Nada sobra → None.
    """

    from app.ia.verificacao import _FATO_DO_LUGAR, _QUALIDADE, _sublista, _tokens_normais

    # Só com fonte OFICIAL no turno a tradução vale (não relaxa nada para fonte de terceiros).
    traduz = _MESMA_PALAVRA if any(fonte.oficial for fonte in executor.fontes) else {}

    def palavras(nome: str) -> tuple[str, ...]:
        return tuple(traduz.get(token, token) for token in _tokens_normais(nome))

    da_fonte = [palavras(n) for n in executor.nomes_da_fonte]
    mantidas: list[str] = []
    linhas_das_mantidas: list[int] = []
    atribuidas: set[str] = set()
    removeu_a_anterior = False
    apos_atribuida = False  # a frase anterior foi mantida SÓ por ser atribuída à fonte (nome que só a fonte traz)
    frases = [
        (numero, frase)
        for numero, linha in enumerate(texto.strip().split("\n"))
        for frase in _FIM_DE_SENTENCA.split(linha.strip())
        if frase
    ]
    for linha, frase in frases:
        normal = _sem_acento(frase)
        barrados = nomes_proprios_nao_verificados(frase, contexto, conhecidos, executor.citavel, executor.nomes_extras, executor.termos_da_fonte)
        if not barrados:
            if removeu_a_anterior and (_REFERENCIA.search(normal.strip()) or _QUALIDADE.search(normal)):
                continue  # fala do que acabou de sair: o antecedente se perdeu
            if apos_atribuida and _REFERENCIA.search(normal.strip()) and (
                _QUALIDADE.search(normal) or _COMERCIAL.search(normal) or _FATO_DO_LUGAR.search(normal)
            ):
                continue  # "Segundo o site, o X fica ao lado. Ele é excelente.": o elogio por pronome também é sobre o nome da fonte
            if removeu_a_anterior:
                frase = _sem_referencia_solta(frase)
            removeu_a_anterior = apos_atribuida = False
            mantidas.append(frase)
            linhas_das_mantidas.append(linha)
            continue
        nomes_na_fonte = all(any(_sublista(palavras(n), f) for f in da_fonte) for n in barrados)
        sem_elogio = _QUALIDADE.search(normal) is None and _COMERCIAL.search(normal) is None
        # Decisão do Maestro (B2): sem atribuição, só quando o turno tem fonte OFICIAL e a frase não tem cara de revenda.
        sobre_o_ingresso = (
            any(fonte.oficial for fonte in executor.fontes)
            and _REVENDA.search(normal) is None
            and _VENDIDO_POR.search(frase) is None
            and pede_preco_de_lugar(executor.mensagem)
            and _FALA_DE_INGRESSO.search(normal) is not None
            and _ESTABELECIMENTO_COMERCIAL.search(normal) is None
        )
        if (_frase_atribui_a_fonte(frase) or sobre_o_ingresso) and nomes_na_fonte and sem_elogio:
            if removeu_a_anterior:
                frase = _sem_referencia_solta(frase)
            mantidas.append(frase)
            linhas_das_mantidas.append(linha)
            atribuidas.add(frase)
            removeu_a_anterior, apos_atribuida = False, True
        else:
            removeu_a_anterior, apos_atribuida = True, False
    if not mantidas:
        return None
    restante = "\n".join(frase for frase in mantidas if frase not in atribuidas)  # cada uma como começo de linha, como foi conferida
    if restante and nomes_proprios_nao_verificados(restante, contexto, conhecidos, executor.citavel, executor.nomes_extras, executor.termos_da_fonte):
        return None  # o texto redigido, lido inteiro, ainda afirma sobre nome não verificado
    # As quebras de linha do modelo (lista de categorias) são preservadas.
    saida = mantidas[0]
    for anterior, atual, frase in zip(linhas_das_mantidas, linhas_das_mantidas[1:], mantidas[1:]):
        saida += ("\n" if atual != anterior else " ") + frase
    return saida


# T20 (PR2): condição que muda a decisão de ir. A frase é do servidor e fixa; o texto da fonte nunca é copiado.
_FECHADO = r"(?:fechad\w+|closed|chius\w+)"
_SEM_PRAZO = r"(?:ate\s+(?:novo\s+aviso|segunda\s+ordem)|por\s+tempo\s+indeterminado|until\s+further\s+notice|fino\s+a\s+nuovo\s+avviso)"
_DATA = r"\d{1,2}(?:[/.]\d{1,2}(?:[/.]\d{2,4})?|\s+de\s+(?:janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro))"
_CONDICOES_CRITICAS = (
    (
        re.compile(
            r"\b(?:temporari\w+|temporarily|temporane\w+)\s+(?:fechad\w+|closed|chius\w+)"
            r"|\b(?:fechad\w+|closed|chius\w+)\s+(?:temporari\w+|temporarily|temporane\w+)"
            r"|\btemporary\s+closure\b|\bchiusura\s+temporanea\b"
            # "fechada para o público até novo aviso", "fechado por tempo indeterminado" e período "de 10/01 a 20/02".
            rf"|\b{_FECHADO}\b[^.;]{{0,30}}?\b{_SEM_PRAZO}"
            rf"|\b{_FECHADO}\b[^.;]{{0,25}}?\b(?:de|do\s+dia|entre|from|dal)\s+{_DATA}\s+(?:a|e|ate|ao|to|al)\s+{_DATA}"
        ),
        "Atenção: a fonte consultada indica fechamento temporário (do local ou de parte dele). Confirme no site antes de ir.",
    ),
    (
        re.compile(r"\b(?:esgotad\w+|sold\s+out|esaurit\w+)\b"),
        "Atenção: a fonte consultada fala em ingressos esgotados. Confira a disponibilidade no site.",
    ),
    (
        re.compile(r"\b(?:em\s+(?:reforma|obras|restauro|restauracao)|under\s+(?:renovation|restoration)|in\s+restauro)\b"),
        "Atenção: a fonte consultada menciona obras ou restauração no local. Confirme no site o que está aberto.",
    ),
)
# Só negação de verdade ("no" é a preposição "em + o": "No momento está fechada"). A vírgula encerra o alcance dela.
_NEGACAO_ANTES = re.compile(r"\b(?:nao|nem|nunca|sem|not|non)\b[^.;:,]{0,25}$")


def _afirma(padrao: re.Pattern[str], normal: str) -> bool:
    return any(not _NEGACAO_ANTES.search(normal[: achado.start()]) for achado in padrao.finditer(normal))


def condicoes_criticas_ausentes(resumo: str, texto: str) -> list[str]:
    """Avisos das condições que o resumo da fonte afirma e a resposta não diz."""

    do_resumo = _sem_acento((resumo or "").replace("*", ""))
    da_fala = _sem_acento((texto or "").replace("*", ""))
    return [aviso for padrao, aviso in _CONDICOES_CRITICAS if _afirma(padrao, do_resumo) and not _afirma(padrao, da_fala)]


# T17: URL e domínio que o servidor não confirmou nunca ficam no texto do modelo (link só vem de `fontes[]`, do servidor). Qualquer host
# com ponto (sem lista fechada de TLDs: ticketlouvre.paris, bit.ly/x…), com ou sem esquema e caminho. O TLD é minúsculo e os
# rótulos têm 2+ caracteres com letra ("visite.Depois", "p.ex.", "3.5" não casam).
_URL_NO_TEXTO = re.compile(
    r"(?:https?://|www\.)[^\s<>\"')\]]+"
    r"|\b(?:(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9-]{2,63}\.)+[a-z]{2,24}\b(?:/[^\s<>\"')\]]*)?"
    r"|\b(?:[A-Z0-9-]{2,63}\.)+[A-Z]{2,24}\b(?:/[^\s<>\"')\]]*)?",  # LOUVRE.FR (tudo em maiúsculas)
)
# R6: abreviação colada a uma palavra ("Av.paulista", "Dr.silva") não é domínio.
_ABREVIACOES = frozenset({"av", "r", "dr", "dra", "sr", "sra", "pq", "pc", "est", "rod", "al", "tv", "trav", "jd", "vl", "cj", "ed", "ap", "apt", "no", "nr", "st", "mt"})


def _dominio(achado: str) -> str:
    sem_protocolo = re.sub(r"^(?:https?://)", "", achado.strip(), flags=re.IGNORECASE)
    return re.split(r"[/?#]", sem_protocolo, maxsplit=1)[0].casefold().removeprefix("www.").rstrip(".,;:!?")


def _chave_da_url(achado: str) -> str:
    sem_protocolo = re.sub(r"^(?:https?://)", "", achado.strip(), flags=re.IGNORECASE)
    return sem_protocolo.casefold().removeprefix("www.").rstrip("/")


def remover_urls_nao_confirmadas(
    texto: str, dominios_confirmados: frozenset[str] | set[str], urls_confirmadas: frozenset[str] | set[str] = frozenset()
) -> str:
    """Tira do texto qualquer URL ou domínio que não esteja entre os das fontes do servidor (o link vem só de `fontes[]`).

    Domínio confirmado fica só como domínio: o caminho (`louvre.fr/ingressos`) é inventado, a menos que a URL exata esteja
    em `fontes[]` (`urls_confirmadas`, já sem esquema e sem `www.`)."""

    def trocar(achado: re.Match[str]) -> str:
        bruto = achado.group(0)
        corpo = bruto.rstrip(".,;:!?")
        cauda = bruto[len(corpo):]
        if not re.match(r"(?:https?://|www\.)", corpo, re.IGNORECASE) and "/" not in corpo and corpo.split(".", 1)[0].casefold() in _ABREVIACOES:
            return bruto
        dominio = _dominio(corpo)
        if not any(dominio == d or dominio.endswith("." + d) for d in dominios_confirmados):
            return cauda  # fica só a pontuação que vinha colada
        if _chave_da_url(corpo) in urls_confirmadas or _chave_da_url(corpo) == dominio:
            return bruto
        return dominio + cauda  # domínio confirmado, caminho não: só o domínio

    novo = _URL_NO_TEXTO.sub(trocar, texto)
    if novo == texto:
        return texto
    novo = re.sub(r"\(\s*\)|\[\s*\]", "", novo)
    novo = re.sub(r"[ \t]+([,.;:!?])", r"\1", novo)
    return re.sub(r"[ \t]{2,}", " ", novo).strip()


# T17 (A1/R1–R8): valor e canal de venda só se confirmam com fonte da busca web. O critério é SEMANTICO e só atua quando a PERGUNTA da
# pessoa (neste turno ou na conversa recente) é sobre preço, ingresso, compra ou gratuidade e o turno não tem fonte web. A frase sai
# quando junta léxico de preço com qualquer número (dígito ou por extenso) ou moeda (símbolo, código ISO ou nome), ou quando afirma
# gratuidade ou canal de venda. Tudo é lido sem acento e LINHA A LINHA (listas preservadas).
# Léxico de preço FORTE (vale com número ou moeda) e AMBÍGUO ("entrada", "livre", "meia", "inteira", "paga": só junto de moeda ou de verbo
# de preço, para não apagar "entrada principal", "tempo livre", "meia hora", "meia-noite").
_LEXICO_FORTE = re.compile(
    r"\b(?:custa\w*|cobr\w+|precos?|valor(?:es)?|ingressos?|bilhetes?|passes?|tickets?|tarifas?|pagar|pagam|pagamento\w*|gratis|gratuit\w+"
    r"|a\s+partir\s+de|descont\w+|sai\s+por|por\s+apenas)\b"
)
_LEXICO_AMBIGUO = re.compile(r"\b(?:entradas?|livre|meia|inteira|paga)\b")
_VERBO_DE_PRECO = re.compile(r"\b(?:custa\w*|cobr\w+|sai\s+por|a\s+partir\s+de|precos?|valor(?:es)?|tarifas?|pagar|pagam)\b")
_MOEDA = re.compile(
    r"[€$£¥₹]|\b(?:eur|usd|brl|gbp|chf|aed|jpy|ars|clp|mxn|cad|aud|cny|inr)\b"
    r"|\b(?:euros?|reais|dolares?|libras?|francos?|dirhams?|ienes?|iene|yuans?|pesos?|coroas?|rupias?)\b"
)
_NUMERO_POR_EXTENSO = re.compile(
    r"\b(?:dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|catorze|quatorze|quinze|dezesseis|dezessete|dezoito|dezenove"
    r"|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzentos|trezentos|quatrocentos|quinhentos|mil)\b"
)
# Número que NÃO é valor: horário, duração, distância, idade, "dia 3".
_NUMERO_QUE_NAO_E_VALOR = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:h|hs|hr|hrs|min|mins|minutos?|horas?|dias?|km|m|metros?|anos?|semanas?|noites?|pessoas?)\b|\b\d+h\d*\b|\bdias?\s+\d+\b|\b\d{1,2}:\d{2}\b"
)
# Gratuidade FORTE: explícita sobre entrada/ingresso/visita (a palavra de gratuidade + contexto de ingresso na mesma frase).
_GRATUIDADE_PALAVRA = re.compile(r"\b(?:gratis|gratuit\w+|franca|de\s+graca|nao\s+pagam|nao\s+paga|nao\s+cobra\w*|sem\s+custo|entrada\s+(?:e\s+|eh\s+)?livre)\b")
_CONTEXTO_DE_INGRESSO = re.compile(r"\b(?:entradas?|ingressos?|bilhetes?|visitas?|museu|atracao|acesso|entram|entrar|pagam|pagar)\b")
_CANAL_SEM_FONTE = re.compile(
    r"\bsite\s+oficial\b|\bbilheteria\s+oficial\b|\bvend(?:e|em|a|er)\s+(?:de\s+)?ingressos?\b|\bcanal\s+(?:oficial\s+)?de\s+venda\b"
    r"|\bcompr\w+\s+(?:o\s+ingresso\s+)?(?:pelo|no|na|em)\s+(?:o\s+|a\s+)?(?:site|pagina|portal)\b"
)
# O orçamento e a faixa da própria viagem são planejamento (dado da pessoa), não preço de atração.
_ORCAMENTO_DA_VIAGEM = re.compile(r"\b(?:orcamento|faixa\s+de\s+(?:preco|orcamento|gasto|ate|acima|abaixo)|faixa\s+ate)\b")
# O gate: só as mensagens da PESSOA (nunca as falas do assistente). Sem "reserv*", "entrada(s)", "meia", "inteira" (ambíguos).
_PERGUNTA_DE_VALOR = re.compile(
    r"\b(?:precos?|valor(?:es)?|custa\w*|quanto|tarifas?|ingressos?|bilhetes?|tickets?|taxas?|comprar|compra|vend\w+|gratis|gratuit\w+|"
    r"de\s+graca|franca|pagar|pagam|desconto)\b"
)
RESPOSTA_SEM_VALOR = "Não consegui confirmar o valor atual."
CONFIRA_NOS_LINKS = "Confira nos links abaixo."
CONFIRA_FORA_DO_OFICIAL = "Confira nos links abaixo (não são do site oficial)."
RESPOSTA_SEM_CANAL = "Não consegui confirmar onde comprar."
_ITEM_DE_LISTA = re.compile(r"^(\s*(?:\d{1,2}[.)]|[-*•])\s+)(.*)$")


def _tem_numero_de_valor(normal: str) -> bool:
    sem_unidades = _NUMERO_QUE_NAO_E_VALOR.sub(" ", normal)
    return re.search(r"\d", sem_unidades) is not None


def _valor_forte(normal: str) -> bool:
    """Sinal FORTE, sempre ativo sem fonte web: moeda junto de dígito, ou gratuidade explícita de entrada/ingresso."""

    if _ORCAMENTO_DA_VIAGEM.search(normal):
        return False
    if _MOEDA.search(normal) and re.search(r"\d", _NUMERO_QUE_NAO_E_VALOR.sub(" ", normal)):
        return True
    if _MOEDA.search(normal) and _NUMERO_POR_EXTENSO.search(normal) and _VERBO_DE_PRECO.search(normal):
        return True  # H2: "custa vinte euros" (moeda + número por extenso + verbo de preço)
    return _GRATUIDADE_PALAVRA.search(normal) is not None and _CONTEXTO_DE_INGRESSO.search(normal) is not None


_PALAVRA_CURTA_DE_PRECO = re.compile(r"\b(?:inteira|meia|sai|fica\s+em|vale|custa\w*|ingresso|bilhete|entrada)\b")


def _valor_fraco(normal: str, perguntou_agora: bool = False) -> bool:
    """Heurística FRACA (só com a pergunta de valor): léxico de preço + número de valor ou moeda; léxico ambíguo exige moeda/verbo de preço."""

    if _ORCAMENTO_DA_VIAGEM.search(normal):
        return False
    numero = _tem_numero_de_valor(normal) or _NUMERO_POR_EXTENSO.search(normal) is not None
    moeda = _MOEDA.search(normal) is not None
    if perguntou_agora and _tem_numero_de_valor(normal) and _PALAVRA_CURTA_DE_PRECO.search(normal):
        return True  # H1: com a pergunta de preço NESTE turno, "Inteira 22, meia 11.", "Sai 16.", "Vale 22." são valor
    if _GRATUIDADE_PALAVRA.search(normal) and (_CONTEXTO_DE_INGRESSO.search(normal) or re.search(r"\b(?:menores|criancas|idosos|estudantes)\b", normal)):
        return True
    lexico = _LEXICO_FORTE.search(normal) is not None or (
        _LEXICO_AMBIGUO.search(normal) is not None and (moeda or _VERBO_DE_PRECO.search(normal) is not None)
    )
    return lexico and (numero or moeda)


def _fala_de_valor(normal: str) -> bool:
    return _valor_forte(normal) or _valor_fraco(normal)


def _pergunta_de_valor(*mensagens_da_pessoa: str) -> bool:
    """A PESSOA perguntou sobre valor/compra/gratuidade: só as mensagens dela (a atual e a anterior), nunca as falas do assistente."""

    return any(_PERGUNTA_DE_VALOR.search(_sem_acento(texto or "")) for texto in mensagens_da_pessoa)


def _filtrar_linhas(texto: str, bloqueia) -> tuple[str, bool]:
    """Aplica `bloqueia(frase_sem_acento)` LINHA A LINHA, frase a frase. Item de lista com valor: sai a frase, ou só o trecho entre
    parênteses quando isso basta. Linha que fica sem nada sai; as demais mantêm a quebra de linha. Devolve (texto, removeu)."""

    removeu = False
    linhas_novas: list[str] = []
    for linha in texto.split("\n"):
        item = _ITEM_DE_LISTA.match(linha)
        prefixo, corpo = (item.group(1), item.group(2)) if item else ("", linha)
        frases_novas: list[str] = []
        for frase in re.split(r"(?<=[.!?])\s+", corpo.strip()):
            if not frase:
                continue
            if bloqueia(_sem_acento(frase)):
                sem_parenteses = re.sub(r"\s*\([^()]*\)", lambda m: "" if bloqueia(_sem_acento(m.group(0))) else m.group(0), frase)
                if sem_parenteses != frase and not bloqueia(_sem_acento(sem_parenteses)):
                    frases_novas.append(sem_parenteses.strip())
                removeu = True
                continue
            frases_novas.append(frase)
        if frases_novas:
            linhas_novas.append(prefixo + " ".join(frases_novas))
        elif not corpo.strip():
            linhas_novas.append(linha)  # linha em branco original
    return "\n".join(linhas_novas).strip(), removeu


def sem_valor_nem_canal_sem_fonte(texto: str, ativo: bool = True, perguntou_agora: bool | None = None) -> str:
    """Sem fonte da busca web: o modelo não confirma valor nem canal de venda.

    - Sinais FORTES (moeda + dígito; gratuidade explícita de entrada/ingresso) saem SEMPRE, mesmo sem pergunta de preço: só o trecho
      (parênteses) ou a frase, sem frase fixa.
    - Com a pergunta de valor da pessoa (`ativo`), a heurística fraca (léxico de preço + número) e o canal de venda/"site oficial" também.
    - A frase fixa de não confirmação só entra se nada sobrou E a pessoa perguntou valor NESTE turno (`perguntou_agora`).
    """

    perguntou_agora = ativo if perguntou_agora is None else perguntou_agora
    achou: list[str] = []

    def bloqueia(normal: str) -> bool:
        if _valor_forte(normal) or (ativo and _valor_fraco(normal, perguntou_agora)):
            achou.append("valor")
            return True
        if ativo and _CANAL_SEM_FONTE.search(normal):
            achou.append("canal")
            return True
        return False

    novo, removeu = _filtrar_linhas(texto, bloqueia)
    if not removeu:
        return texto
    if novo or not perguntou_agora:
        return novo
    return RESPOSTA_SEM_VALOR if "valor" in achou else RESPOSTA_SEM_CANAL


def _numeros(texto: str) -> set[str]:
    return {re.sub(r"[.,]00$", "", n).replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)?", texto)}


def _numeros_de_valor(normal: str) -> set[str]:
    """Os números da frase que são VALOR (sem horário, duração, distância, idade ou "dia N")."""

    return _numeros(_NUMERO_QUE_NAO_E_VALOR.sub(" ", normal))


# A fonte pode estar em inglês ou francês: "free", "free admission/entry", "free of charge", "no charge", "complimentary", "gratuit(e)(s)".
_GRATUIDADE_NA_FONTE = re.compile(
    r"\b(?:gratis|gratuit\w*|franca|livre|libre|free|complimentary|no\s+charge|without\s+charge|sans\s+frais|de\s+graca)\b"
)


def conferir_valores_com_fonte(texto: str, resumo: str) -> str:
    """Com fonte da busca web, o valor da fala precisa estar no resumo da fonte: todo número da frase de valor tem de aparecer lá, a
    gratuidade só vale se o resumo a diz, e valor por extenso (que não dá para conferir) sai."""

    resumo_normal = _sem_acento(resumo or "")
    do_resumo = _numeros(resumo_normal)

    def bloqueia(normal: str) -> bool:
        if not _fala_de_valor(normal):
            return False
        if _GRATUIDADE_PALAVRA.search(normal):
            return _GRATUIDADE_NA_FONTE.search(resumo_normal) is None
        numeros = _numeros_de_valor(normal)
        if not numeros:
            return _NUMERO_POR_EXTENSO.search(normal) is not None  # só valor por extenso (não confere) sai
        return not numeros <= do_resumo

    novo, removeu = _filtrar_linhas(texto, bloqueia)
    return (novo or RESPOSTA_SEM_VALOR) if removeu else texto


_FALA_DE_FONTE = re.compile(
    r"\b(?:site|sites|link|links|url|oficial|oficiais|ingressos?|bilheteria|pre[cç]os?|valor(?:es)?|tarifas?|confirmad\w+|cadastro|fonte|fontes)\b"
)
_PEDIU_VALOR = re.compile(r"\b(?:pre[cç]os?|valor(?:es)?|custa\w*|quanto|tarifas?|ingressos?|entradas?|bilhetes?|taxas?)\b", re.IGNORECASE)
_PEDIU_COMPRA = re.compile(r"\b(?:comprar|compra|vend\w+|reserv\w+|onde\s+(?:posso\s+)?(?:compr\w+|pegar|conseguir))\b", re.IGNORECASE)


def lacunas_do_servidor(mensagem: str, com_fonte_web: bool) -> list[str]:
    """`informacoes_ausentes` escrito pelo SERVIDOR: o NOME do que falta ("Valor atual"), sem a palavra "não confirmado" (o cliente
    põe o rótulo "Não confirmado:" na frente). Nunca o texto livre do modelo."""

    if com_fonte_web:
        return []
    lacunas: list[str] = []
    if _PEDIU_VALOR.search(mensagem or ""):
        lacunas.append("Valor atual")
    if _PEDIU_COMPRA.search(mensagem or ""):
        lacunas.append("Canal de venda")
    return lacunas


def linha_do_site_do_mapa(sites: list[tuple[str, "FonteWeb"]], mensagem: str, com_fonte_web: bool) -> str:
    """Linhas NEUTRAS do servidor, UMA POR LINHA (o cliente esconde só a do site quando mostra `fontes[]`):
    `Site do <lugar> informado pelo Google Maps: <domínio>.` (uma por site) e, se perguntaram valor/compra,
    `Não confirmei o valor nem o canal de venda.` Não afirma venda, preço nem que seja o site oficial."""

    partes = [
        f"Site do {nome} informado pelo Google Maps: {urlsplit(fonte.url).hostname.removeprefix('www.') if urlsplit(fonte.url).hostname else fonte.url}."
        for nome, fonte in sites
    ]
    if not com_fonte_web and (_PEDIU_VALOR.search(mensagem or "") or _PEDIU_COMPRA.search(mensagem or "")):
        partes.append("Não confirmei o valor nem o canal de venda.")
    return "\n".join(partes)


_PEDIU_HORARIO = re.compile(r"\b(hor[aá]rios?|abre|abrem|fecha|fecham|aberto|abertos|funciona\w*|que horas|at[eé] que horas)\b", re.IGNORECASE)


def _pediu_horario(mensagem: str) -> bool:
    return _PEDIU_HORARIO.search(mensagem or "") is not None


def _lugares_exibidos(
    saida: SaidaDoTurno,
    executor: ExecutorDeFerramentas,
    contexto: ContextoDaViagem,
    avisos: list[str],
) -> list[LugarExibido]:
    exibidos: list[LugarExibido] = []
    vistos: set[str] = set()
    conhecidos = executor.todos_os_candidatos()
    for escolhido in saida.lugares:
        if len(exibidos) == MAXIMO_DE_LUGARES:
            break
        candidato = executor.resolver(escolhido.ref)
        if candidato is None or candidato.id_google in vistos:
            continue
        vistos.add(candidato.id_google)
        motivo = remover_urls_nao_confirmadas(limpar_texto(escolhido.motivo, LIMITE_DO_MOTIVO) or "", frozenset()) or None
        if motivo and _fala_de_valor(_sem_acento(motivo)):
            motivo = None  # o motivo de um lugar não carrega preço do modelo
        if motivo and nomes_proprios_nao_verificados(motivo, contexto, conhecidos, executor.citavel, executor.nomes_extras):
            motivo = None  # o motivo nomeou algo que o servidor não conhece
        da_lista_vigente = escolhido.ref.strip().casefold()[:1] == "r"
        exibidos.append(
            LugarExibido(
                numero=candidato.numero if da_lista_vigente else len(exibidos) + 1,
                candidato=candidato,
                motivo=motivo,
                # T18: o horário de funcionamento (só o que o Google trouxe) aparece por padrão em recomendação de estabelecimento
                horarios=candidato.horarios,
            )
        )
    return exibidos


def montar_resposta(
    saida: SaidaDoTurno,
    executor: ExecutorDeFerramentas,
    contexto: ContextoDaViagem,
) -> RespostaDoTurno:
    """Resposta final do turno a partir da saída do modelo e do que as ferramentas fizeram."""

    avisos: list[str] = []
    plano = executor.plano or executor.plano_recusado

    if executor.plano is not None:
        # Com cartão a fala é fixa (montada em `ia/assistente.py`); o texto do modelo não é publicado.
        return RespostaDoTurno(
            texto="",
            intencao="alteracao",
            avisos=[],
            plano=executor.plano,
            com_cartao=True,
        )

    if executor.plano_recusado is not None:
        recusado = executor.plano_recusado
        intencao: IntencaoDoTurno = "esclarecimento" if recusado.classificacao == "esclarecimento" else "alteracao"
        return RespostaDoTurno(
            texto=recusado.resumo,
            intencao=intencao,
            avisos=list(recusado.avisos),
            plano=recusado,
        )

    lugares = _lugares_exibidos(saida, executor, contexto, avisos)
    executor.anexar_site_do_lugar_perguntado()  # T20
    fontes_do_turno = _fontes_do_turno(executor)
    # T17: URL ou domínio que o servidor não confirmou sai do texto do modelo; link só vem de `fontes[]`.
    texto = remover_urls_nao_confirmadas(
        limpar_texto_do_modelo(saida.texto),
        {_dominio(fonte.url) for fonte in fontes_do_turno},
        {_chave_da_url(fonte.url) for fonte in fontes_do_turno},
    )
    if not executor.fontes:
        # T17 (A1): sem fonte da busca web o modelo não confirma valor nem canal de venda (nem com o site do Google Maps ao lado), quando
        # a pessoa perguntou sobre isso (neste turno ou na conversa recente).
        texto = sem_valor_nem_canal_sem_fonte(
            texto,
            _pergunta_de_valor(executor.mensagem, executor.mensagem_anterior_da_pessoa),
            _pergunta_de_valor(executor.mensagem),
        )
    else:
        texto = conferir_valores_com_fonte(texto, executor.resumo_da_fonte)  # R5: o valor da fala tem de estar na fonte
    if executor.fontes and not any(fonte.oficial for fonte in executor.fontes):
        texto = sem_alegar_oficial(texto)  # T20: "oficial" só quando o servidor marcou a fonte do lugar perguntado
    conhecidos = executor.todos_os_candidatos()
    # T17: aviso ou lacuna do modelo que fala de site, link, preço ou confirmação não é publicado ("site oficial confirmado do Louvre"
    # lido como afirmação): essas frases são do servidor (`lacunas_do_servidor`). As perguntas e lacunas de planejamento do modelo
    # ("Qual dia você prefere?") seguem passando pela checagem de nomes, de execução e de nomes internos.
    complementos = [
        item
        for item in [*saida.avisos, *saida.informacoes_ausentes]
        if not _FALA_DE_FONTE.search(_sem_acento(item))
        and not _fala_de_valor(_sem_acento(item))  # valor nunca vem como aviso/lacuna do modelo
        and _aviso_publicavel(item)
        and _complemento_seguro(item, contexto, conhecidos, executor.citavel, executor.nomes_extras)
    ]
    descartados = len(saida.avisos) + len(saida.informacoes_ausentes) - len(complementos)
    if descartados:
        _registro.info("avisos do modelo descartados quantidade=%s", descartados)
    barrados = nomes_proprios_nao_verificados(texto, contexto, conhecidos, executor.citavel, executor.nomes_extras, executor.termos_da_fonte)
    redigido = None
    if barrados and executor.fontes:
        # Rodada 3: com FONTE VÁLIDA a resposta não é trocada inteira: saem só as frases com nome não verificado (salvo a frase
        # que atribui a informação à fonte consultada e usa nome que está nela). Sem nada que sobre, vale a frase fixa.
        redigido = _redigir_com_fonte(texto, contexto, conhecidos, executor)
    if barrados and redigido:
        if len(_sentencas(redigido)) < len(_sentencas(texto)):
            _registro.info(
                "texto redigido motivo=nomes_nao_verificados_com_fonte nomes=%d frases_mantidas=%d fontes=%d",
                len(barrados), len(_sentencas(redigido)), len(executor.fontes),
            )
            if pede_preco_de_lugar(executor.mensagem) and _tem_valor_em_moeda(texto) and not _tem_valor_em_moeda(redigido):
                # T20: a frase do preço caiu e outra ficou. A pessoa não pode receber resposta sem o valor e sem explicação.
                convite = CONFIRA_NOS_LINKS if any(fonte.oficial for fonte in executor.fontes) else CONFIRA_FORA_DO_OFICIAL
                redigido = f"{RESPOSTA_SEM_VALOR} {convite}\n{redigido}"
            texto = redigido
            avisos.append(AVISO_NOMES_NAO_VERIFICADOS)  # P2: o aviso só aparece quando uma frase com nome foi de fato retirada
        # senão: nada saiu (os nomes estão só em frases atribuídas à fonte): texto e avisos ficam como estão
    elif barrados and not lugares and (executor.fontes or executor.busca_web_falhou) and pede_preco_de_lugar(executor.mensagem):
        # T20 (contrato 6.5): houve busca de preço e nada da fala pôde ficar. Frase do servidor, com o link e a data; nunca a
        # fala genérica sobre "estabelecimentos" (a busca já foi cobrada).
        _registro.info("texto substituido motivo=preco_sem_frase_aproveitavel nomes=%d fontes=%d", len(barrados), len(executor.fontes))
        executor.anexar_site_do_lugar_perguntado(mesmo_com_fonte=True)
        fontes_do_turno = _fontes_do_turno(executor)
        convite = CONFIRA_NOS_LINKS if any(fonte.oficial for fonte in fontes_do_turno) else CONFIRA_FORA_DO_OFICIAL
        texto = f"{RESPOSTA_SEM_VALOR} {convite}" if fontes_do_turno else RESPOSTA_SEM_VALOR
        avisos.append(AVISO_NOMES_NAO_VERIFICADOS)
    elif barrados:
        # Só o código do motivo e contagens: nunca o texto da conversa, nem os nomes barrados (podem ser dado da pessoa).
        _registro.info(
            "texto substituido motivo=nomes_nao_verificados nomes=%d buscou_na_web=%s fontes=%d lugares_pesquisados=%d",
            len(barrados), executor.buscas_web > 0, len(executor.fontes), len(executor.lugares_do_turno),
        )
        texto = RESPOSTA_SEM_NOMES
        avisos.append(AVISO_NOMES_NAO_VERIFICADOS)
        if not lugares and executor.lugares_do_turno:
            # Houve busca com resultado: a fala genérica "não posso citar…" desinforma. Mostra as opções VERIFICADAS da
            # busca (o texto do modelo é que citou nome que o servidor não conhece).
            lugares = [
                LugarExibido(numero=i, candidato=candidato)
                for i, candidato in enumerate(list(executor.lugares_do_turno.values())[:MAXIMO_DE_LUGARES], start=1)
            ]
            texto = RESPOSTA_SO_RECOMENDACAO
    elif afirma_preparo(texto) or (saida.intencao in INTENCOES_DE_ALTERACAO and afirma_execucao(texto)):
        # Sem plano preparado, qualquer "preparei/removi/já está no roteiro" é falso. Com lugares pesquisados, a
        # fala honesta é só a da recomendação.
        _registro.info("texto substituido motivo=afirmou_alteracao_sem_plano lugares=%d", len(lugares))
        texto = RESPOSTA_SO_RECOMENDACAO if lugares else RESPOSTA_SEM_ALTERACAO
        avisos.append(AVISO_SEM_ALTERACAO)
    else:
        texto, trocou = sem_outro_meio(texto)
        if trocou:
            avisos.append("O ViaGen só calcula deslocamento de carro.")
    if executor.sem_resultado and not lugares:
        # Zero resultado: o aviso e, se o modelo não disse, a frase honesta são do servidor.
        if "não encontr" not in texto.casefold():
            texto = f"{texto + ' ' if texto != RESPOSTA_SEM_NOMES else ''}{RESPOSTA_SEM_RESULTADO}".strip()
        avisos.append(AVISO_SEM_RESULTADO)
    if texto != RESPOSTA_SEM_NOMES:
        texto = limitar_fala(texto) or texto
    # B1/R4: decidido ANTES de anexar a lista de lugares: frase fixa do servidor não usou o resultado da web (sem "Fonte:").
    texto_do_modelo = texto not in (RESPOSTA_SEM_NOMES, RESPOSTA_SEM_ALTERACAO, RESPOSTA_SO_RECOMENDACAO) and RESPOSTA_SEM_RESULTADO not in texto
    if lugares:
        texto = f"{texto}\n\n{texto_dos_lugares(lugares)}" if texto != RESPOSTA_SEM_NOMES else texto_dos_lugares(lugares)
        if plano is None:
            texto = f"{texto}\n\n{frase_de_oferta(lugares)}"  # T18: fecha oferecendo, sem botão nem cartão (frase do servidor)
    fontes = _fontes_persistidas(
        fontes_do_turno if texto_do_modelo else (), _links_dos_lugares(lugares)
    )
    da_web = tuple(fonte for fonte in fontes if fonte.origem == "web")
    do_mapa = [(nome, fonte) for nome, fonte in executor.sites_do_mapa if fonte in fontes]
    if da_web and executor.consultado_em is not None:
        for atencao in condicoes_criticas_ausentes(executor.resumo_da_fonte, texto):
            texto = f"{texto}\n{atencao}"
        texto = f"{texto}\n{linha_da_fonte(da_web, executor.consultado_em)}"  # persiste no histórico mesmo sem os links
    elif executor.busca_web_falhou:
        avisos.append(AVISO_SEM_FONTE)
    if do_mapa:
        texto = f"{texto}\n{linha_do_site_do_mapa(do_mapa, executor.mensagem, bool(da_web))}"
    # T18 (C2): a data de consulta é de fonte web ou de site do Google Maps; o link do lugar não tem data (nunca "consultado em").
    com_data = any(fonte.origem in ("web", "google_maps") for fonte in fontes)
    data_das_fontes = (executor.consultado_em if da_web else date.today()) if com_data else None
    intencao = saida.intencao
    if lugares:
        intencao = "recomendacao"
    elif intencao == "recomendacao":
        intencao = "pergunta"  # prometeu lugares e não trouxe nenhum verificado
    elif intencao == "alteracao":
        intencao = "esclarecimento"  # nada foi preparado
    # "A terceira" reexibida mantém o número 3 e não substitui a lista vigente; resultado de busca nova é renumerado.
    manter = bool(lugares) and bool(saida.lugares) and all(
        item.ref.strip().casefold()[:1] == "r" for item in saida.lugares if executor.resolver(item.ref) is not None
    )
    return RespostaDoTurno(
        texto=texto,
        intencao=intencao,
        manter_lista=manter,
        lugares=lugares,
        avisos=avisos + [a for a in executor.avisos_do_servidor if a not in avisos]
        + [item for item in saida.avisos if item in complementos],
        informacoes_ausentes=[
            *(lacunas_do_servidor(executor.mensagem, bool(da_web)) if texto_do_modelo else []),
            *[item for item in saida.informacoes_ausentes if item in complementos],
        ],
        plano=plano,
        fontes=fontes,
        consultado_em=data_das_fontes,
    )


def frase_de_oferta(lugares: list[LugarExibido]) -> str:
    """"Se quiser, posso adicionar este café ao seu roteiro." (T18): escrita pelo servidor, nunca pelo modelo; só oferece, não propõe."""

    if len(lugares) > 1:
        return "Se quiser, posso adicionar algum deles ao seu roteiro."
    categoria = _sem_acento((lugares[0].candidato.categoria or "").casefold())
    for trecho, rotulo in (
        ("cafe", "este café"),
        ("restaurante", "este restaurante"),
        ("bar", "este bar"),
        ("pub", "este bar"),
        ("museu", "este museu"),
        ("parque", "este parque"),
        ("hotel", "este hotel"),
        ("pousada", "esta pousada"),
    ):
        if trecho in categoria:
            return f"Se quiser, posso adicionar {rotulo} ao seu roteiro."
    return "Se quiser, posso adicionar este lugar ao seu roteiro."


def _links_dos_lugares(lugares: list[LugarExibido]) -> tuple[FonteWeb, ...]:
    """Um link do Maps por lugar exibido (só o que tem Place ID válido), na ordem em que aparecem."""

    links = []
    for lugar in lugares:
        url = url_do_lugar(lugar.candidato.nome, lugar.candidato.endereco, lugar.candidato.id_google)
        if url is not None:
            links.append(FonteWeb(titulo=lugar.candidato.nome, url=url, origem="mapa_do_lugar"))
    return tuple(links)


def _fontes_persistidas(fontes_do_turno: tuple[FonteWeb, ...], links: tuple[FonteWeb, ...]) -> tuple[FonteWeb, ...]:
    """Até 3 fontes (CHECK de `mensagens.fontes`): links de lugar, fonte web e site do Google Maps (T18, C2).

    Quando o texto traz dado da web, 1 vaga é RESERVADA para a fonte web e os links de lugar caem para 2 (o lugar sem link
    persistido segue com `url_do_mapa` em `lugares[]` no turno e só perde o link ao recarregar). Um site do mesmo lugar
    (`google_maps`) nunca ocupa a vaga de outro link de lugar: só entra no que sobrar. Sem URL repetida."""

    web = [f for f in fontes_do_turno if f.origem == "web"]
    sites = [f for f in fontes_do_turno if f.origem != "web"]
    reservada = 1 if web else 0
    escolhidas: list[FonteWeb] = list(links[: 3 - reservada])
    escolhidas += web[: max(reservada, 3 - len(escolhidas))]
    for site in sites:
        if len(escolhidas) >= 3:
            break
        if all(site.url != existente.url for existente in escolhidas):
            escolhidas.append(site)
    vistas: set[str] = set()
    finais = []
    for fonte in escolhidas[:3]:
        if fonte.url not in vistas:
            vistas.add(fonte.url)
            finais.append(fonte)
    return tuple(finais)


def _fontes_do_turno(executor: ExecutorDeFerramentas) -> tuple[FonteWeb, ...]:
    """Fontes da busca web (revalidadas) e depois os sites que o Google Maps informou, sem repetir URL, no máximo 3."""

    vistas: dict[str, FonteWeb] = {}
    for fonte in (*executor.fontes, *(fonte for _nome, fonte in executor.sites_do_mapa)):
        vistas.setdefault(fonte.url, fonte)
    return tuple(vistas.values())[:3]


def linha_da_fonte(fontes, consultado_em: date) -> str:
    """"Fonte: louvre.fr, ... (consultado em 26/11/2026)." Só o domínio: os links vão em `fontes` da resposta."""

    dominios = list(dict.fromkeys((urlsplit(f.url).hostname or "").removeprefix("www.") for f in fontes))
    return f"Fonte: {', '.join(d for d in dominios if d)} (consultado em {consultado_em.strftime('%d/%m/%Y')})."


def _complemento_seguro(
    texto: str,
    contexto: ContextoDaViagem,
    conhecidos: tuple[Candidato, ...],
    mensagem: str = "",
    nomes_extras: tuple[str, ...] = (),
) -> bool:
    """Aviso ou lacuna do modelo passa pela mesma checagem do texto: nome próprio desconhecido ou "feito" saem."""

    return not nomes_proprios_nao_verificados(texto, contexto, conhecidos, mensagem, nomes_extras) and not afirma_execucao(texto)


def limpar_texto_do_modelo(texto: str) -> str:
    return (texto or "").strip()


def _aviso_publicavel(texto: str) -> bool:
    """Aviso do modelo só passa sem nome interno nem referência ao backend."""

    from app.ia.alteracao import NOMES_INTERNOS

    normal = _sem_acento(texto)
    if re.fullmatch(r"[a-z0-9_.]+", texto.strip()):
        return False  # código interno (snake_case, sem espaço) nunca é frase para a pessoa
    return "backend" not in normal and not NOMES_INTERNOS.search(texto) and "ferramenta" not in normal
