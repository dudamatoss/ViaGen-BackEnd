"""Trava determinística do servidor (T18, B4): sugestão de estabelecimento NÃO vira proposta de alteração sozinha.

A regra roda em `ExecutorDeFerramentas._propor`, ANTES do plano, a partir da mensagem da pessoa e do estado da conversa
(nunca da `intencao`, que o modelo só devolve no fim do turno). Incluir ou trocar por um lugar PESQUISADO (`lugar_ref`
`b*`/`r*`) só passa com uma destas autorizações:

(a) verbo explícito de inclusão ou troca na mensagem atual, sem negação ("inclui o café", "troca pelo segundo");
(b) resposta afirmativa curta ("sim", "pode") logo depois de uma lista que o servidor mostrou e ofereceu incluir;
(c) clique estruturado (`incluir_lugar`/`escolher_opcao`), pergunta pendente respondida, hotel escolhido da lista ou encaixe
    automático de clique.

Não bloqueia voo, `informacao_nova`, remover/reordenar/ajustar horários nem hospedagem/aeroporto escolhidos.
"""

import re

from app.ia.alteracao import confirmacao_solta

# BE-3: "por" (preposição de "por favor", "por perto", "por aqui") NÃO é o verbo pôr; "pôr" só vale COM acento ou seguido de
# "no/na roteiro/dia". "Trocar" só vale com objeto do roteiro (artigo, "pelo/pela", "esse/essa"), nunca "trocar dinheiro".
_VERBO = re.compile(
    r"\b(inclu\w*|adicion\w*|acrescent\w*|colo(?:c|qu)\w*|encaix\w*|ins[ei]r\w*|substitu\w*|"
    r"põe|põem|pôr|ponh\w*|bota\w*|marc\w+ (?:no|na|para|pra) roteiro|"
    r"por\s+(?:no|na|nos|nas)\s+(?:roteiro|dia)|"
    r"tro(?:c|qu)\w*\s+(?!(?:(?:o|a|os|as)\s+)?(?:dinheiro|moedas?|d[oó]lar|d[oó]lares|euros?|reais)\b)(?:o|a|os|as|pelo|pela|pelos|pelas|esse|essa|isso|por)\b)",
    re.IGNORECASE,
)
_NEGACAO = re.compile(
    r"\b(n[aã]o|nunca|jamais|sem)\b[^.!?\n]{0,30}\b(inclu\w*|adicion\w*|acrescent\w*|colo(?:c|qu)\w*|encaix\w*|tro(?:c|qu)\w*|substitu\w*)",
    re.IGNORECASE,
)
_REFERE_OPCAO = re.compile(r"\b(op[cç][aã]o\s*\d|(?:o|a)\s+(?:primeir|segund|terceir|quart)[oa])\b", re.IGNORECASE)
_DIA_OU_HORA = re.compile(r"\bdia\s*\d|\b\d{1,2}\s*h\b|\b[àa]s?\s*\d", re.IGNORECASE)
_OPERACOES_QUE_INCLUEM = frozenset({"adicionar_parada", "substituir_lugar"})

MENSAGEM_DA_TRAVA = (
    "A pessoa só pediu uma sugestão ou uma informação sobre um estabelecimento, não pediu para incluí-lo no roteiro. "
    "Não prepare alteração agora: responda no chat com os lugares pesquisados (o servidor escreve nome, endereço, link e "
    "dados verificados) e termine oferecendo adicioná-lo ao roteiro, sem botão e sem cartão."
)


# R3: pergunta de opinião ou de "como/onde" não é pedido ("Vale a pena trocar o hotel?", "Onde posso trocar a moeda?").
_PERGUNTA_DE_OPINIAO = re.compile(r"\b(vale a pena|onde (?:eu )?posso|como (?:eu )?posso|d[aá] (?:para|pra)|[eé] poss[ií]vel)\b", re.IGNORECASE)


def pedido_explicito_de_inclusao(mensagem: str) -> bool:
    texto = mensagem or ""
    if _PERGUNTA_DE_OPINIAO.search(texto) and "?" in texto:
        return False
    return bool(_VERBO.search(texto)) and not _NEGACAO.search(texto)


def inclui_lugar_pesquisado(operacoes) -> bool:
    """Alguma operação inclui ou troca por um lugar de pesquisa (`b*` da busca do turno ou `r*` da lista mostrada)?"""

    for operacao in operacoes or []:
        if getattr(operacao, "operacao", None) not in _OPERACOES_QUE_INCLUEM:
            continue
        ref = (getattr(operacao, "lugar_ref", None) or "").strip().lower()
        if ref[:1] in ("b", "r") and ref[1:].isdigit():
            return True
    return False


def deve_recusar(
    operacoes,
    mensagem: str,
    *,
    oferta_de_inclusao: bool,
    por_clique: bool,
    pergunta_pendente: bool,
    hotel_escolhido: bool,
    encaixe_automatico: bool,
) -> bool:
    if not inclui_lugar_pesquisado(operacoes):
        return False
    if por_clique or pergunta_pendente or hotel_escolhido or encaixe_automatico:
        return False
    if pedido_explicito_de_inclusao(mensagem):
        return False
    if oferta_de_inclusao and confirmacao_solta(mensagem):
        return False
    if oferta_de_inclusao and _REFERE_OPCAO.search(mensagem or "") and _DIA_OU_HORA.search(mensagem or ""):
        return False  # "a opção 2 no dia 1 às 21h": escolheu o item da lista que o servidor mostrou e disse onde/quando
    return True
