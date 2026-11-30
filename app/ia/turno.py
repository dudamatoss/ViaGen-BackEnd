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

from app.esquemas.alteracao import PlanoDeAlteracao
from app.ia.ferramentas import ExecutorDeFerramentas, preco_legivel
from app.ia.prompts.saida import IntencaoDoTurno, SaidaDoTurno
from app.ia.verificacao import (
    AVISO_NOMES_NAO_VERIFICADOS,
    RESPOSTA_SEM_NOMES,
    nomes_proprios_nao_verificados,
)
from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.servicos.recomendacoes import Candidato, limpar_texto

_registro = logging.getLogger("viagen.ia")
MAXIMO_DE_LUGARES = 4  # D3: no máximo 4 itens por resposta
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


def linhas_do_lugar(lugar: LugarExibido) -> list[str]:
    """Texto do lugar com os dados do Google que existem. Campo ausente não aparece (nada é inferido)."""

    candidato = lugar.candidato
    titulo = candidato.nome if not candidato.categoria else f"{candidato.nome} ({candidato.categoria})"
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
        linhas.append("   Horário de funcionamento: " + "; ".join(lugar.horarios))
    if lugar.motivo:
        linhas.append(f"   Por quê: {lugar.motivo}")
    return linhas


def texto_dos_lugares(lugares: list[LugarExibido]) -> str:
    linhas: list[str] = []
    for lugar in lugares:
        linhas.extend(linhas_do_lugar(lugar))
    return "\n".join(linhas)


_ATRIBUICAO = re.compile(
    r"\b(?:segundo|conforme|de acordo com|consta (?:no|na)|pelo|no|na)\s+(?:o\s+|a\s+)?(?:site|fonte|pagina|portal)\b"
    r"|\b(?:site|fonte|pagina|portal)(?:\s+oficial)?(?:\s+d[oae]s?\s+\w+)?\s+(?:informa|indica|diz|aponta|traz|lista|cita|mostra)\b"
    r"|\binformad[oa]s?\s+(?:pel[oa]s?\s+)?(?:fonte|site)\b",
)


def _frase_atribui_a_fonte(frase: str) -> bool:
    return _ATRIBUICAO.search(_sem_acento(frase)) is not None


def _redigir_com_fonte(texto: str, contexto, conhecidos, executor) -> str | None:
    """Mantém as frases sem nome barrado e as que ATRIBUEM à fonte e só usam nomes que estão nela (sem elogio/qualidade).

    Frase com nome desconhecido que não é atribuída à fonte (ou cujo nome não consta da fonte) sai. Nada sobra → None.
    """

    from app.ia.verificacao import _QUALIDADE, _sublista, _tokens_normais

    da_fonte = [tuple(_tokens_normais(n)) for n in executor.nomes_da_fonte]
    mantidas: list[str] = []
    for frase in _sentencas(texto):
        barrados = nomes_proprios_nao_verificados(frase, contexto, conhecidos, executor.citavel, executor.nomes_extras)
        if not barrados:
            mantidas.append(frase)
            continue
        nomes_na_fonte = all(any(_sublista(tuple(_tokens_normais(n)), f) for f in da_fonte) for n in barrados)
        sem_elogio = _QUALIDADE.search(_sem_acento(frase)) is None
        if _frase_atribui_a_fonte(frase) and nomes_na_fonte and sem_elogio:
            mantidas.append(frase)
    return " ".join(mantidas) if mantidas else None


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
        motivo = limpar_texto(escolhido.motivo, LIMITE_DO_MOTIVO) or None
        if motivo and nomes_proprios_nao_verificados(motivo, contexto, conhecidos, executor.citavel, executor.nomes_extras):
            motivo = None  # o motivo nomeou algo que o servidor não conhece
        da_lista_vigente = escolhido.ref.strip().casefold()[:1] == "r"
        exibidos.append(
            LugarExibido(
                numero=candidato.numero if da_lista_vigente else len(exibidos) + 1,
                candidato=candidato,
                motivo=motivo,
                # R-6: horário de funcionamento só aparece se a pessoa perguntou (o modelo marcava sem ser pedido)
                horarios=candidato.horarios if escolhido.mostrar_horarios and _pediu_horario(executor.mensagem) else (),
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
    texto = limpar_texto_do_modelo(saida.texto)
    conhecidos = executor.todos_os_candidatos()
    complementos = [
        item
        for item in [*saida.avisos, *saida.informacoes_ausentes]
        if _aviso_publicavel(item) and _complemento_seguro(item, contexto, conhecidos, executor.citavel, executor.nomes_extras)
    ]
    descartados = len(saida.avisos) + len(saida.informacoes_ausentes) - len(complementos)
    if descartados:
        _registro.info("avisos do modelo descartados quantidade=%s", descartados)
    barrados = nomes_proprios_nao_verificados(texto, contexto, conhecidos, executor.citavel, executor.nomes_extras)
    redigido = None
    if barrados and executor.fontes:
        # Rodada 3: com FONTE VÁLIDA a resposta não é trocada inteira: saem só as frases com nome não verificado (salvo a frase
        # que atribui a informação à fonte consultada e usa nome que está nela). Sem nada que sobre, vale a frase fixa.
        redigido = _redigir_com_fonte(texto, contexto, conhecidos, executor)
    if barrados and redigido:
        _registro.info(
            "texto redigido motivo=nomes_nao_verificados_com_fonte nomes=%d frases_mantidas=%d fontes=%d",
            len(barrados), len(_sentencas(redigido)), len(executor.fontes),
        )
        texto = redigido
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
    fontes = tuple(executor.fontes) if texto_do_modelo else ()
    if fontes and executor.consultado_em is not None:
        texto = f"{texto}\n{linha_da_fonte(fontes, executor.consultado_em)}"  # persiste no histórico mesmo sem os links
    elif executor.busca_web_falhou:
        avisos.append(AVISO_SEM_FONTE)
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
        informacoes_ausentes=[item for item in saida.informacoes_ausentes if item in complementos],
        plano=plano,
        fontes=fontes,
        consultado_em=executor.consultado_em if fontes else None,
    )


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
    return "backend" not in normal and not NOMES_INTERNOS.search(texto) and "ferramenta" not in normal
