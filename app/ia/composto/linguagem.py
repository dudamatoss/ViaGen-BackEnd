"""Leitura do texto da pessoa: normalização, citações de atividade, dias e escolha da chegada.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import re
import unicodedata
from app.servicos.contexto_da_viagem import ContextoDaViagem, ParadaDoContexto
from app.ia.composto.tipos import ItemDeOperacao


# ---------- guarda: incluir não é substituir ----------

# B4.6. "Inclui o Museu no dia 2 e tira o Passeio" virou, 3 de 3 vezes, remover(Passeio) + substituir(Castelo → Museu):
# o Castelo não foi citado e saía do roteiro. Quem pede só para incluir não pediu para tirar outra parada. A guarda
# roda antes de validar o plano: recusa a operação de remover/substituir uma parada que a pessoa não citou, devolve
# ao modelo o caminho certo (adicionar_parada ou perguntar) e mantém as demais operações do pedido.

_VERBO_DE_INCLUIR = re.compile(
    r"\b(inclu\w*|adicion\w*|acrescent\w*|encaix\w*|coloc\w*|bot[ae]\w*|po(?:e|nha|ho)\b|inser\w*|agend\w*|marc[ae]\w*|"
    r"quero\s+(?:ir|conhecer|visitar)|queria\s+(?:ir|conhecer|visitar))"
)


_VERBO_DE_TIRAR_OU_TROCAR = re.compile(
    r"\b(tir[aeo]\w*|remov\w*|retir\w*|exclu\w*|cancel\w*|apag\w*|elimin\w*|troc\w*|substitu\w*|some\b|sumir|"
    r"no\s+lugar|em\s+vez|ao\s+inves|deix\w*\s+de\s+fora|fora\s+do\s+roteiro|muda\w*\s+(?:o|a)\b)"
)


_ESCOPO_AMPLO = re.compile(
    r"\b(tudo|todas?|todos|inteir[oa]|do\s+zero|refa[zc]\w*|monta\w*\s+de\s+novo|limp[ae]\w*|esvazi\w*|zera\w*)\b"
)


_RITMO_OU_CHEGADA = re.compile(
    r"\b(cheg\w*|pous\w*|voo|atras\w*|corrid\w*|cansad\w*|ritmo|tranquil\w*|leve|leves|puxad\w*|movimentad\w*|"
    r"menos\s+coisa\w*|desembarc\w*)\b"
)


_ORDINAL = re.compile(
    r"\b(primeir[oa]s?|segund[oa]s?|terceir[oa]s?|quart[oa]s?|quint[oa]s?|sext[oa]s?|setim[oa]s?|oitav[oa]s?|"
    r"ultim[oa]s?|penultim[oa]s?)\b(?!\s+dia)|\b(?:parada|atividade|item|passeio|n[ºo°]|numero)\s*\d|\b\d+\s*[ºª°]"
)


_PALAVRAS_SEM_PESO = frozenset(
    {"para", "como", "pela", "pelo", "pelas", "pelos", "entre", "sobre", "visita", "tour", "dos", "das", "uma", "com"}
)


def _normal(texto: str | None) -> str:
    base = unicodedata.normalize("NFKD", (texto or "").casefold())
    return " ".join("".join(c for c in base if not unicodedata.combining(c)).split())


def _citada(nome: str, texto_normal: str) -> bool:
    """Alguma palavra com peso do nome da parada (4+ letras) aparece no texto (inteira ou como radical de 5+ letras)."""

    palavras_do_texto = set(re.findall(r"[a-z0-9]+", texto_normal))
    for palavra in re.findall(r"[a-z0-9]+", _normal(nome)):
        if len(palavra) < 4 or palavra in _PALAVRAS_SEM_PESO:
            continue
        for candidata in palavras_do_texto:
            if candidata == palavra or (len(candidata) >= 5 and len(palavra) >= 5 and (candidata.startswith(palavra[:5]) or palavra.startswith(candidata[:5]))):
                return True
    return False


def _parada_do_item(contexto: ContextoDaViagem, item: ItemDeOperacao) -> ParadaDoContexto | None:
    proposta = contexto.proposta
    if proposta is None:
        return None
    dias = [d for d in proposta.dias if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia]
    if item.numero_do_dia is None and len(proposta.dias) != 1:
        dias = list(proposta.dias)
    alvo = _normal(item.nome_da_parada)
    for dia in dias:
        for parada in dia.paradas:
            if item.ordem_no_dia is not None and parada.ordem_no_dia == item.ordem_no_dia and not alvo:
                return parada
            if alvo and (alvo == _normal(parada.nome_da_parada) or alvo in _normal(parada.nome_da_parada) or _normal(parada.nome_da_parada) in alvo):
                return parada
        if item.ordem_no_dia is not None:
            for parada in dia.paradas:
                if parada.ordem_no_dia == item.ordem_no_dia:
                    return parada
    return None


# ---------- R-1: a escolha do que fazer com o que não cabe é da PESSOA, não do modelo ----------

_ESCOLHA_RETIRAR = re.compile(r"\b(retir\w*|tir[ae]\w*|remov\w*|exclu\w*|cancel\w*)\b")


_ESCOLHA_PASSAR = re.compile(r"\b(pass[ae]\w*|mov\w*|transfer\w*|pro\s+dia|para\s+o\s+dia)\b")


_ESCOLHA_MANTER = re.compile(r"\b(mant\w*|mudar\s+o\s+horario\s+de\s+chegada|muda\w*\s+a\s+chegada)\b")


_PEDE_ADAPTAR = re.compile(r"\b(adapt\w*|ajust\w*|reorganiz\w*|encaix\w*|arrum\w*)\b")


def _apoio(texto: str, padrao: re.Pattern[str]) -> bool:
    """O padrão aparece em alguma oração SEM negação antes ("não precisa adaptar", "não tira nada", "sem retirar" não valem)."""

    for oracao in _CLAUSULAS.split(texto):
        for achado in padrao.finditer(oracao):
            if not re.search(r"\b(nao|nem|sem|nunca|jamais)\b(?:\s+\w+){0,2}\s*$", oracao[: achado.start()]):
                return True
    return False


def normalizar_escolha_da_chegada(itens: list[ItemDeOperacao], mensagem: str | None) -> list[ItemDeOperacao]:
    """`se_nao_couber` só vale quando a PESSOA escolheu (dito ou opção clicada); o modelo não escolhe por ela.

    Rodada real: "Chego às 12h, adapta o primeiro dia" levou o modelo a mandar `se_nao_couber="manter"` sozinho, e o
    servidor perguntou "A que horas você consegue chegar?" (o horário já tinha sido dito). Regras:
    - escolha do modelo sem apoio na mensagem é descartada;
    - "adapta/ajusta/reorganiza o dia" sem escolha explícita é a delegação de reorganizar o DIA CITADO: o que não cabe
      sai dele, com o motivo no cartão. Nunca muda de dia sozinho (D1) e nunca pergunta o que a pessoa já disse.
    """

    texto = _normal(mensagem)
    saida: list[ItemDeOperacao] = []
    for item in itens:
        if item.operacao not in ("ajustar_chegada", "ajustar_saida", "definir_aeroporto_chegada", "definir_aeroporto_saida"):
            saida.append(item)
            continue
        escolha = item.se_nao_couber
        apoio = {"retirar": _ESCOLHA_RETIRAR, "passar_para_dia": _ESCOLHA_PASSAR, "manter": _ESCOLHA_MANTER}
        if escolha is not None and escolha in apoio and not _apoio(texto, apoio[escolha]):
            escolha = None
        if escolha is None and _apoio(texto, _PEDE_ADAPTAR):
            # "adapta o primeiro dia" delega a reorganização do DIA CITADO. Valor interno (a ferramenta não o oferece):
            # `_expandir_chegada` retira o que não cabe quando são poucas atividades (≤ 2; o cartão mostra e exige
            # confirmação) e pergunta quando seria a maior parte do dia. Nunca muda de dia, nunca pede o horário.
            escolha = "adaptar"
        if item.operacao in ("ajustar_saida", "definir_aeroporto_saida") and escolha == "passar_para_dia":
            escolha = None  # o último dia não tem dia seguinte para receber a atividade
        saida.append(item.model_copy(update={"se_nao_couber": escolha}))
    return saida


# ---------- guarda de escopo (D2) ----------
#
# O pedido tem um escopo: o dia que a pessoa citou e as atividades que ela nomeou. O plano não pode alterar dia nem
# retirar/trocar atividade fora dele "por conta própria". Consequência em outro dia vira PERGUNTA antes do cartão.
# A resposta da pessoa à própria pergunta da guarda autoriza o escopo que a pergunta ofereceu (A1).

_ORDINAIS_DE_DIA = {
    "primeir": 1, "segund": 2, "terceir": 3, "quart": 4, "quint": 5, "sext": 6, "setim": 7, "oitav": 8, "non": 9, "decim": 10,
}


_ORD = r"(?:primeir|segund|terceir|quart|quint|sext|setim|oitav|non|decim)"


# "dia 2", "dias 1 e 3", "dias 1 a 3". Não casa data ("dia 15/12", "dia 15 de dezembro").
_DIA_NUMERO = re.compile(r"\bdias?\s+(\d{1,2}(?:\s*(?:,|e|a|ate|ao)\s*\d{1,2})*)\b(?!\s*/\s*\d)(?!\s+de\s+\w)")


_NUMERO_ORDINAL_DIA = re.compile(r"\b(\d{1,2})\s*[ºo°]\s*dia\b")


# "segundo dia", "primeiro e segundo dia", "primeiro, segundo e terceiro dias"
_ORDINAL_DIA = re.compile(rf"\b({_ORD}\w*(?:\s*(?:,|e|ou)\s*{_ORD}\w*)*)\s+dias?\b")


_ULTIMO_DIA = re.compile(r"\bultimo\s+dia\b")


_SO_ESTE_ESCOPO = re.compile(r"\b(so|somente|apenas)\b")


# Perguntas que a própria guarda escreve: a próxima resposta da pessoa as responde.
_PERGUNTA_DE_ESCOPO = re.compile(r"mexeria no dia|valeria para todos os dias|nao pediu para (?:retirar|trocar)")


_PERGUNTA_DE_ATIVIDADE = re.compile(r"nao pediu para (?:retirar|trocar)")


# R2-A3: só o consentimento AFIRMATIVO autoriza; resposta negativa ou neutra volta ao escopo da mensagem.
_NEGATIVO = re.compile(r"\b(nao|nem|nunca|deixa|deixe|mantem|manter|mantenha|sem|cancela|esquece)\b")


_AFIRMATIVO = re.compile(
    r"\b(sim|pode|podes|ok|okay|isso|claro|certo|beleza|bora|aceito|quero|tambem|inclu\w*|alter\w*|mexe|mexer|faz|fazer|"
    r"vai|vamos|tira\w*|retir\w*|troc\w*)\b"
)


# Recusa mesmo depois de abertura afirmativa ("pode deixar" é a forma usual de dizer que não precisa).
_NEGA_EM_QUALQUER_POSICAO = re.compile(r"\b(deix\w*|mant[eé]m|manter|mantenha|mantem|cancela|esquece|fica|ficam|ficar)\b")


# D-F2: dizer que a atividade FICA não é pedir para retirá-la, mesmo citando o nome dela.
_DIZ_QUE_FICA = re.compile(r"\b(fica|ficam|ficar|deix\w*|mant\w*|nem\s+pensar)\b")


_ABERTURA_AFIRMATIVA = frozenset(
    "sim pode podes ok okay claro certo beleza bora aceito isso quero tambem inclui incluir inclua faz fazer vai vamos tira retira troca".split()
)


def _resposta(mensagem: str | None) -> str:
    """"sim", "nao" ou "neutro" à pergunta da guarda.

    Abertura afirmativa ("sim, sem problema", "pode incluir, não tem problema") consente mesmo com "sem/não" depois,
    exceto quando a negação vem colada à abertura ("sim, não") ou depois de "mas". Sem abertura afirmativa, qualquer
    negação nega. R3-B1.
    """

    texto = _normal(mensagem)
    if not texto:
        return "neutro"
    if _NEGA_EM_QUALQUER_POSICAO.search(texto):
        return "nao"  # F-1: "pode deixar", "ok, mantém o Castelo", "ok, deixa o dia 2 como está" são recusas
    palavras = re.findall(r"\w+", texto)
    if palavras and palavras[0] in _ABERTURA_AFIRMATIVA:
        colada = len(palavras) > 1 and palavras[1] in ("nao", "nem")
        depois_de_mas = re.search(r"\bmas\b.*\b(nao|nem)\b", texto) is not None
        return "nao" if (colada or depois_de_mas) else "sim"
    if _NEGATIVO.search(texto):
        return "nao"
    return "sim" if _AFIRMATIVO.search(texto) else "neutro"


def _consente(mensagem: str | None) -> bool:
    return _resposta(mensagem) == "sim"


_VERBO_DE_REMOVER = re.compile(
    r"\b(tir[aeo]\w*|remov\w*|retir\w*|exclu\w*|cancel\w*|apag\w*|elimin\w*|some\b|sumir|deix\w*\s+de\s+fora|fora\s+do\s+roteiro)"
)


_VERBO_DE_TROCAR = re.compile(r"\b(troc\w*|substitu\w*|no\s+lugar|em\s+vez|ao\s+inves)")


def dias_citados(contexto: ContextoDaViagem, mensagem: str | None) -> set[int]:
    """Números de dia que a mensagem cita ("dia 2", "primeiro e segundo dia", "dias 1 a 3", "último dia").

    Número que não existe na viagem (maior que a quantidade de dias) não vale: "dia 15" de uma data não é o dia 15.
    """

    texto = _normal(mensagem)
    dias: set[int] = set()
    for achado in _DIA_NUMERO.finditer(texto):
        numeros = [int(n) for n in re.findall(r"\d+", achado.group(1))]
        if re.search(r"\b(?:a|ate|ao)\b", achado.group(1)) and len(numeros) == 2 and numeros[0] <= numeros[1]:
            dias.update(range(numeros[0], numeros[1] + 1))
        else:
            dias.update(numeros)
    dias.update(int(n) for n in _NUMERO_ORDINAL_DIA.findall(texto))
    for grupo in _ORDINAL_DIA.findall(texto):
        dias.update(_ORDINAIS_DE_DIA[o] for o in re.findall(_ORD, grupo))
    existentes = {d.numero_do_dia for d in contexto.proposta.dias} if contexto.proposta is not None else set()
    if _ULTIMO_DIA.search(texto) and existentes:
        dias.add(max(existentes))
    return {d for d in dias if not existentes or d in existentes}


_CLAUSULAS = re.compile(r"\s*(?:[,;.!?]|\be\b|\bmas\b|\bpor[eé]m\b)\s*")


_GENERICAS_DE_NOME = frozenset({"hotel", "hoteis", "pousada", "hostel", "resort", "rio", "janeiro", "in", "de", "da", "do", "dos", "das", "e", "the", "by", "a", "o", "em", "no", "na"})


_ORDINAIS = {"primeiro": 1, "primeira": 1, "segundo": 2, "segunda": 2, "terceiro": 3, "terceira": 3, "quarto": 4, "quarta": 4}


# Substantivo depois do ordinal/número: "o segundo DIA livre", "a primeira ATIVIDADE", "item 3 do dia 1" não escolhem hotel.
_SUBSTANTIVO_DEPOIS = (
    r"(?!\s+(?:dia|dias|noite|noites|atividade|atividades|restaurante|restaurantes|passeio|passeios|almoco|jantar|cafe|parada|"
    r"paradas|manha|tarde|vez|lugar|lugares|museu|bar|praia|parque|viagem|trecho|voo|etapa|compromisso|evento|programa|do\s+dia|da\s+noite|"
    r"do\s+roteiro|no\s+dia|na\s+noite|(?:do|da|de)\s+(?:almoco|jantar|cafe|dia|noite|manha|tarde|roteiro|viagem))\b)"
)


def ordinal_escolhido(mensagem: str | None) -> int | None:
    """"o segundo", "opção 2", "a 3", "inclua a opção 1 no roteiro", "2º": a posição escolhida na lista (base 1), se houver.

    R1: com substantivo depois ("o segundo dia livre", "a primeira atividade", "item 3 do dia 1") não é escolha de hotel.
    """

    texto = _normal(mensagem)
    achado = re.search(r"\b(?:opcao|alternativa|numero|item|n)\s*(?:o\s*)?(\d)\b" + _SUBSTANTIVO_DEPOIS, texto)
    if achado:
        return int(achado.group(1))
    achado = re.search(r"\b(\d)\s*[ºo°]\b" + _SUBSTANTIVO_DEPOIS, texto) or re.search(
        r"\b(?:a|o|pelo|pela)\s+(\d)\b" + _SUBSTANTIVO_DEPOIS, texto
    )
    if achado:
        return int(achado.group(1))
    for palavra, numero in _ORDINAIS.items():
        # com artigo ("o segundo", "pela terceira"): "um quarto no Leblon" não é a 4ª opção
        if re.search(rf"\b(?:o|a|pelo|pela|no|na)\s+{palavra}\b" + _SUBSTANTIVO_DEPOIS, texto) or texto == palavra:
            return numero
    return None
