"""Nome de estabelecimento exibido à pessoa só vale se vier de dado verificado.

Duas defesas, nenhuma depende de o modelo "declarar" o que escreveu:

1. **Referência estruturada (caminho principal).** O modelo não escreve o nome do estabelecimento: ele
   referencia um candidato do servidor (`ref`) e o servidor escreve nome, endereço, nota, preço e horário
   a partir do que o Google devolveu (`ia/turno.py`).
2. **Checagem conservadora do texto livre (rede de segurança).** Todo nome próprio (sequência de
   palavras com inicial maiúscula) do texto do modelo precisa constar, **inteiro**, de um conjunto
   conhecido: atividades do roteiro, candidatos pesquisados, destinos, cidades e países da viagem. Um
   nome que só *contém* uma cidade ("Bar Salvador Noite") não passa: a cidade valida a cidade, não o
   estabelecimento. Nome desconhecido faz o texto ser reescrito sem nomes.

Limites (conhecidos): a checagem é por forma, não por significado. Ela é conservadora, então pode barrar
um nome próprio legítimo que o servidor não conhece (um evento, um prato típico): o efeito é uma resposta
genérica, não um dado falso. Uma palavra maiúscula sozinha no começo de frase só escapa se for uma palavra
comum conhecida (`_INICIOS_COMUNS`) ou um advérbio em -mente; "Fulano é a melhor balada." e
"Recomendo: Skye." são barrados. Um nome escrito em minúsculas ("vá ao fulano club") não é detectado (não
há como distinguir de uma palavra comum).
"""

import re

from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.servicos.recomendacoes import Candidato
from app.ia.validacao import _normalizar

RESPOSTA_SEM_NOMES = (
    "Não posso citar estabelecimentos sem conferi-los no mapa. "
    "Diga o tipo de lugar que você procura (por exemplo bar, balada, museu, restaurante ou parque) "
    "e, se quiser, o dia ou a região, que eu pesquiso lugares reais para você."
)
AVISO_NOMES_NAO_VERIFICADOS = "Nomes de estabelecimentos não conferidos no mapa foram retirados desta resposta."

_CONECTORES = frozenset({"de", "da", "do", "dos", "das", "e", "del", "di", "du", "la", "le", "of", "y", "the"})
# Palavras com inicial maiúscula que não são estabelecimento. Só o que é frequente e inequívoco.
_COMUNS = frozenset(
    {
        "segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo",
        "janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro",
        "outubro", "novembro", "dezembro", "viagen", "google", "maps", "places", "sim", "nao", "ok",
        "dia", "dias", "feira", "manha", "tarde", "noite", "brasil",
    }
)
# T17 (prova real): siglas e partes físicas de uma atração NÃO são comuns em geral ("Recomendo o Cúpula", "O bar ID é excelente" são
# estabelecimentos inventados). Só são aceitas quando o TURNO TEM FONTE WEB e o token (ou seu equivalente deste mapa bilíngue curto) aparece
# no resumo da busca, e a frase não tem tipo de estabelecimento, elogio nem verbo de recomendação.
_TERMOS_DA_FONTE: dict[str, frozenset[str]] = {
    "piramide": frozenset({"piramide", "pyramid", "pyramide"}), "eee": frozenset({"eee", "eea"}), "ue": frozenset({"ue", "eu"}),
    "eua": frozenset({"eua", "usa", "us"}), "iva": frozenset({"iva", "vat"}), "patio": frozenset({"patio", "courtyard"}),
    "cupula": frozenset({"cupula", "dome"}), "portico": frozenset({"portico", "portal"}), "esplanada": frozenset({"esplanada", "esplanade"}),
    "obelisco": frozenset({"obelisco", "obelisk"}), "fachada": frozenset({"fachada", "facade"}), "saguao": frozenset({"saguao", "lobby", "hall"}),
    "onu": frozenset({"onu", "un"}), "oms": frozenset({"oms", "who"}), "qr": frozenset({"qr"}), "pmr": frozenset({"pmr"}),
    "unesco": frozenset({"unesco"}), "cpf": frozenset({"cpf"}), "rg": frozenset({"rg"}), "id": frozenset({"id"}), "cep": frozenset({"cep"}),
    "eur": frozenset({"eur"}), "usd": frozenset({"usd"}), "brl": frozenset({"brl"}), "gbp": frozenset({"gbp"}), "chf": frozenset({"chf"}),
    "aed": frozenset({"aed"}),
}
_VERBOS_E_SINAIS_DE_RECOMENDACAO = frozenset(
    "jante jantar almoce almoco drinks drink brunch recomendo experimente nota avaliacao estrelas va vamos reserve".split()
)
_PALAVRA = re.compile(r"[^\W\d_][\w'’-]*|\d+", re.UNICODE)
# Dois-pontos e ponto e vírgula NÃO terminam frase: "Recomendo: Skye." tem um nome depois do ":".
_FIM_DE_FRASE = re.compile(r"[.!?]\s*$|\n")
# Palavras comuns que abrem frase em português. Só estas (e advérbios em -mente) escapam da checagem no começo
# da frase; qualquer outra palavra maiúscula sozinha ali é tratada como possível nome próprio. Falso positivo
# vira resposta genérica; é o preço de não deixar "Fulano é a melhor balada." passar.
_INICIOS_COMUNS = frozenset(
    """
    a o as os um uma uns umas e ou mas se que como quando onde qual quais quem quanto quantos quantas por para
    pra com sem em no na nos nas de do da dos das ao aos à às pelo pela até sobre entre claro certo ok sim não
    nao obrigado obrigada olá ola oi bom boa bem ainda antes depois também tambem então entao assim aqui ali lá
    la agora hoje amanhã amanha ontem sempre nunca talvez apenas somente só ótimo otimo isso isto esse essa esses
    essas este esta estes estas aquele aquela eu você voce vocês voces ele ela eles elas nós meu minha seu sua
    seus suas nosso nossa todo toda todos todas cada outro outra outros outras mais menos muito muita muitos
    muitas pouco pouca alguns algumas algum alguma nenhum nenhuma primeiro primeira segundo segunda terceiro
    terceira posso pode podem podemos preciso precisa precisamos vou vai vamos quer quero queria gostaria tem
    tenho temos há ha é são sao está estão estao foi fica ficam fique vá va veja vejo recomendo sugiro sugestão
    sugestao opções opcoes opção opcao dica dicas atenção atencao lembre lembrando observação observacao nota
    importante exemplo caso porém porem contudo portanto porque pois enquanto durante geralmente normalmente
    costuma costumam pesquisei pesquisar pesquise diga informe escolha confirme prefere preferir prefira depende
    dependendo segue seguem abaixo acima resumo roteiro viagem dia dias noite manhã manha tarde horário horario
    horários horarios pronto perfeito entendi entendido combinado beleza tudo nada infelizmente felizmente desculpe
    desculpa sinto parabéns visite aproveite experimente conheça conheca siga leve reserve chegue considere evite
    confira passe comece termine inclua remova troque mude ajuste adicione retire mova prepare preparei separei
    encontrei achei trouxe listei mostrei explico explicação explicacao resposta pergunta lista sugestões sugestoes
    atividade atividades parada paradas lugar lugares estabelecimento estabelecimentos região regiao bairro cidade
    menores maiores adultos crianças criancas residentes estudantes visitantes turistas idosos jovens cidadãos cidadaos pessoas
    grupos portadores gratuito gratuita ingresso ingressos entrada entradas
    """.split()
)


def _tokens_normais(texto: str) -> list[str]:
    return [item for item in _normalizar(texto).replace("-", " ").split() if item]


def _forte(esquerda: str, direita: str) -> bool:
    """Igualdade normalizada, ou todos os tokens do menor no maior com no máximo 1 token de diferença.

    Nunca vale por substring solta: "bar salvador noite" não é "salvador".
    """

    a, b = _tokens_normais(esquerda), _tokens_normais(direita)
    if not a or not b:
        return False
    if a == b:
        return True
    menor, maior = sorted((a, b), key=len)
    return len(maior) - len(menor) <= 1 and len(menor) >= 2 and all(item in maior for item in menor)


def nomes_de_estabelecimentos(contexto: ContextoDaViagem, candidatos: tuple[Candidato, ...] = ()) -> set[str]:
    """Estabelecimentos que o servidor conhece: paradas **com lugar confirmado** e candidatos pesquisados.

    Cidade, destino e local de partida não entram aqui: validam a cidade, não um estabelecimento.
    """

    nomes: set[str] = set()
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                if parada.lugar is not None:
                    nomes.add(parada.lugar.nome_do_lugar)
    for destino in contexto.destinos:
        for ponto in destino.pontos:
            nomes.add(ponto.nome)
    for candidato in candidatos:
        nomes.add(candidato.nome)
    return {nome for nome in nomes if nome and nome.strip()}


def nomes_nao_verificados(
    citados: list[str],
    contexto: ContextoDaViagem,
    candidatos: tuple[Candidato, ...] = (),
) -> list[str]:
    """Nomes de estabelecimento citados (declarados) que não constam do servidor. Correspondência forte."""

    conhecidos = nomes_de_estabelecimentos(contexto, candidatos)
    return [
        nome
        for nome in citados
        if _tokens_normais(nome) and not any(_forte(nome, conhecido) for conhecido in conhecidos)
    ]


# ---------- checagem do texto livre ----------


def frases_conhecidas(contexto: ContextoDaViagem, candidatos: tuple[Candidato, ...] = ()) -> set[tuple[str, ...]]:
    """Nomes próprios que o texto pode citar, como tuplas de tokens normalizados."""

    nomes: set[str] = set()
    viagem = contexto.viagem
    nomes.add(viagem.local_de_partida)
    if viagem.lugar_de_partida is not None:
        nomes.update(filter(None, (viagem.lugar_de_partida.nome_do_lugar, viagem.lugar_de_partida.cidade)))
    for destino in contexto.destinos:
        nomes.update(filter(None, (destino.nome_destino, destino.cidade, destino.pais)))
        if destino.lugar is not None:
            nomes.update(filter(None, (destino.lugar.nome_do_lugar, destino.lugar.cidade, destino.lugar.pais)))
        for ponto in destino.pontos:
            nomes.update(filter(None, (ponto.nome, ponto.cidade, ponto.pais)))
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            if dia.titulo_do_dia:
                nomes.add(dia.titulo_do_dia)
            for parada in dia.paradas:
                nomes.update(filter(None, (parada.nome_da_parada, parada.cidade, parada.pais)))
    for candidato in candidatos:
        nomes.update(filter(None, (candidato.nome, candidato.cidade, candidato.pais)))
    return {tuple(_tokens_normais(nome)) for nome in nomes if _tokens_normais(nome)}


def _so_espaco(texto: str, atual: "re.Match[str]", proxima: "re.Match[str]") -> bool:
    return not texto[atual.end() : proxima.start()].strip()


_CATEGORIAS_DE_LUGAR = frozenset(
    """
    bar bares balada baladas boate boates restaurante restaurantes clube clubes pub pubs cafe cafes cafeteria
    cafeterias hotel hoteis pousada pousadas hostel hospedagem museu museus loja lojas shopping lounge cervejaria
    pizzaria padaria churrascaria bistro galeria teatro cinema noturna noturnas casa-noturna
    """.split()
)
_VERBOS_DE_ESTABELECIMENTO = frozenset({"abre", "fecha", "serve", "funciona", "oferece", "recebe", "toca"})
_VERBOS_DE_LUGAR = frozenset({"e", "fica", "abre", "serve", "tem", "vale", "costuma", "funciona", "recebe"})
_ELOGIOS = frozenset(
    """
    otimo otima bom boa excelente famoso famosa popular badalado badalada recomendado recomendada incrivel
    melhor imperdivel lindo linda bonito bonita ideal perfeito perfeita
    """.split()
)


_PALAVRAS_DE_LIGACAO = frozenset({"em", "de", "do", "da", "para", "por", "com", "sem", "que", "e", "ou", "no", "na", "quê"})
# R2-A1: a exceção do D-C2 vale só para palavras COMUNS da língua que abrem pergunta ("Diferente em quê…?"). Qualquer outra
# palavra inicial desconhecida ("Fasano com vista…?", "Aprazível ou outro restaurante?") segue sendo possível nome.
_ABERTURAS_COMUNS_DE_PERGUNTA = frozenset(
    """diferente diferentes algo alguma algum outro outra outros outras melhor pior mais menos qual quais quanto quantos
    como onde quando tranquilo tranquila calmo calma barato barata caro cara perto longe cedo tarde especial leve
    movimentado movimentada simples tipico típico romantico romântico""".split()
)


# B12 (resíduo D-C2): "Aprazível no centro para jantar?" não tem categoria de lugar. Refeição/noitada é SINAL FRACO: só vale
# com palavra inicial desconhecida (fora das comuns, dias da semana e meses) seguida de "no/na/em/tem/serve/abre/fica…"
# ou de "para" quando a palavra não é plural. "Ideias para jantar?", "Sábado para jantar?" e "Diferente em quê…?" passam.
_REFEICOES = frozenset("jantar jantares almoco almocar almocos brunch drinks drink petiscar petiscos".split())
_COMUNS_DE_PROSA = frozenset(
    """ideia ideias dica dicas programa programas roteiro roteiros passeio passeios lugar lugares opcao opcoes sugestao
    sugestoes pergunta resposta duvida plano planos dia dias noite noites tarde manha cedo
    segunda terca quarta quinta sexta sabado domingo janeiro fevereiro marco abril maio junho julho agosto setembro
    outubro novembro dezembro jantar almoco cafe lanche hmm ah uh oh oi ola nossa puxa bem entao""".split()
)
_SEGUIDORES_DE_NOME = frozenset({"no", "na", "em", "tem", "serve", "abre", "fica", "funciona", "recebe"})


def _sinal_fraco_de_refeicao(normais: list[str], frase: str) -> bool:
    primeiro_cru = frase.split()[0] if frase.split() else ""
    if primeiro_cru[-1:] in ",;:—–-":  # "Hmm, tem dois almoços…": a pontuação separa a interjeição do resto
        return False
    if len(normais) < 3 or not any(item in _REFEICOES for item in normais[1:]):
        return False
    primeira = normais[0]
    if primeira in _COMUNS_DE_PROSA or primeira in _INICIOS_COMUNS or primeira in _ABERTURAS_COMUNS_DE_PERGUNTA or primeira in _COMUNS:
        return False
    segunda = normais[1]
    return segunda in _SEGUIDORES_DE_NOME or (segunda == "para" and not primeira.endswith("s"))


def _tem_sinal_de_estabelecimento(texto: str, palavras: list, inicio: int, fim: int) -> bool:
    """A frase que começa com um nome desconhecido fala de um estabelecimento (categoria ou "é ótimo")?"""

    # A frase vai até o próximo ponto final, de exclamação ou de interrogação (ou o fim do texto).
    restante = texto[palavras[inicio].start() :]
    corte = re.search(r"[.!?]", restante)
    frase = restante[: corte.start()] if corte else restante
    normais = _tokens_normais(frase)
    # D-C2: "Diferente em quê: os passeios, os restaurantes ou o ritmo?" é uma pergunta cuja primeira palavra é
    # seguida de uma palavra de ligação; a categoria na frase não faz dela um nome de estabelecimento. A frase
    # "Skye é a melhor balada?" (nome + verbo) continua barrada pelas regras abaixo.
    pergunta = corte is not None and restante[corte.start()] == "?"
    ligacao = len(normais) > 1 and normais[1] in _PALAVRAS_DE_LIGACAO
    abertura_comum = bool(normais) and normais[0] in _ABERTURAS_COMUNS_DE_PERGUNTA
    if any(item in _CATEGORIAS_DE_LUGAR for item in normais) and not (pergunta and ligacao and abertura_comum):
        return True
    if _sinal_fraco_de_refeicao(normais, frase.strip()):
        return True
    # "Skye abre às 22h": o nome colado a um verbo que só um estabelecimento faz.
    if fim + 1 < len(palavras) and _so_espaco(texto, palavras[fim], palavras[fim + 1]):
        if _tokens_normais(palavras[fim + 1].group())[:1] and _tokens_normais(palavras[fim + 1].group())[0] in _VERBOS_DE_ESTABELECIMENTO:
            return True
    depois = normais[1:5]
    return bool(depois) and depois[0] in _VERBOS_DE_LUGAR and any(item in _ELOGIOS for item in depois[1:])


def _maiuscula(token: str) -> bool:
    return token[:1].isalpha() and (token[:1].isupper() or (token.isupper() and len(token) >= 2))


def _sublista(menor: tuple[str, ...], maior: tuple[str, ...]) -> bool:
    n = len(menor)
    return n > 0 and any(maior[i : i + n] == menor for i in range(len(maior) - n + 1))


_SEPARADORES = frozenset({"e", "y", "and"})

# ---------- equivalência de nomes (Tarefa 16, rodada 2): "Louvre" = "Museu do Louvre", sem similaridade frouxa ----------
#
# Dois nomes são o MESMO lugar só quando: (1) têm tokens significativos (sem artigos/preposições e sem tipos genéricos como
# museu, bar, hotel); (2) os significativos de um estão contidos nos do outro e o que sobra é só nome geográfico da viagem
# ("Coliseu" = "Coliseu de Roma" se Roma é da viagem; "Museu do Louvre Abu Dhabi" não é "Museu do Louvre"); (3) se os dois
# trazem tipo, o tipo é o mesmo ("Bar do Louvre" ≠ "Museu do Louvre"); (4) cidade/país da viagem nunca absorve um lugar com
# tipo ("São Paulo" cidade ≠ "Igreja de São Paulo"). Nada de distância de edição nem de substring.
_LIGACAO = frozenset({"a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "em", "no", "na", "nos", "nas", "the", "of", "la", "le", "el", "del", "di", "du", "y", "and", "d"})
_TIPOS_GENERICOS = frozenset(
    {
        "museu", "museum", "restaurante", "bar", "pub", "hotel", "pousada", "hostel", "igreja", "catedral", "basilica", "capela",
        "praca", "parque", "jardim", "cafe", "cafeteria", "padaria", "galeria", "teatro", "palacio", "castelo", "torre", "ponte",
        "mercado", "shopping", "aeroporto", "estacao", "monumento", "mosteiro", "convento", "centro", "casa", "clube", "balada",
        "lanchonete", "pizzaria", "livraria", "cinema", "estadio", "arena", "mirante", "praia", "ilha", "templo", "sinagoga", "mesquita",
    }
)


def _significativos(tokens: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(t for t in tokens if t not in _LIGACAO and t not in _TIPOS_GENERICOS)


def _tipos(tokens: tuple[str, ...]) -> frozenset[str]:
    return frozenset(t for t in tokens if t in _TIPOS_GENERICOS)


def equivalentes(esquerda: tuple[str, ...], direita: tuple[str, ...], geograficos: frozenset[tuple[str, ...]] = frozenset()) -> bool:
    """Os dois nomes (tuplas de tokens normalizados) são o mesmo lugar? Ver as quatro regras acima."""

    if not esquerda or not direita:
        return False
    if esquerda == direita:
        return True
    if esquerda in geograficos or direita in geograficos:
        return False  # cidade/país da viagem só é igual a si mesmo
    sig_e, sig_d = set(_significativos(esquerda)), set(_significativos(direita))
    if not sig_e or not sig_d:
        return False
    menor, maior = (sig_e, sig_d) if len(sig_e) <= len(sig_d) else (sig_d, sig_e)
    if not menor <= maior:
        return False
    geo_tokens = {t for nome in geograficos for t in nome}
    if (maior - menor) - geo_tokens:
        return False
    tipos_e, tipos_d = _tipos(esquerda), _tipos(direita)
    return not tipos_e or not tipos_d or tipos_e == tipos_d


def nomes_geograficos(contexto: ContextoDaViagem, candidatos: tuple[Candidato, ...] = ()) -> frozenset[tuple[str, ...]]:
    """Cidades, países e destinos da viagem (como tuplas de tokens). Nunca são "absorvidos" por um lugar com tipo."""

    nomes: set[str] = {contexto.viagem.local_de_partida}
    for destino in contexto.destinos:
        nomes.update(filter(None, (destino.nome_destino, destino.cidade, destino.pais)))
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                nomes.update(filter(None, (parada.cidade, parada.pais)))
    for candidato in candidatos:
        nomes.update(filter(None, (candidato.cidade, candidato.pais)))
    return frozenset(tuple(_tokens_normais(n)) for n in nomes if _tokens_normais(n))


def _permitida(corrida: tuple[str, ...], conhecidas: set[tuple[str, ...]]) -> bool:
    if all(item in _COMUNS for item in corrida):
        return True
    if all(item in _COMUNS or item in _CONECTORES for item in corrida) and any(item in _COMUNS for item in corrida):
        return True  # "Residentes do UE": palavra comum + conector + sigla comum (sem nome próprio no meio)
    # O nome inteiro (ou um trecho contíguo dele: "Museu" em "Museu de Arte") precisa constar.
    # Nunca o contrário: um nome maior que a cidade não é a cidade.
    if any(_sublista(corrida, conhecida) for conhecida in conhecidas):
        return True
    # R2-A1: NÃO há equivalência aqui. Texto MAIOR que o nome verificado ("Bar do Louvre" × "Louvre", "Bairro Alto Hotel" ×
    # "Bairro Alto") seria outro estabelecimento. O sentido seguro (texto menor que o verificado) é o `_sublista` acima; o
    # caso "Louvre" × "Museu do Louvre" da prova real é resolvido pelo ME1 (`equivalentes` só no lado da PESSOA).
    # "Brasil e Salvador": dois nomes ligados por "e". Cada parte precisa constar sozinha.
    if any(item in _SEPARADORES for item in corrida):
        partes: list[list[str]] = [[]]
        for item in corrida:
            if item in _SEPARADORES:
                partes.append([])
            else:
                partes[-1].append(item)
        return all(parte and _permitida(tuple(parte), conhecidas) for parte in partes)
    return False


def _corridas(texto: str):
    """Sequências de palavras com inicial maiúscula: (índice_inicial, índice_final, palavras, texto_antes)."""

    palavras = list(_PALAVRA.finditer(texto))
    i = 0
    while i < len(palavras):
        if not _maiuscula(palavras[i].group()):
            i += 1
            continue
        fim = i
        while fim + 1 < len(palavras):
            seguinte = palavras[fim + 1].group()
            if not _so_espaco(texto, palavras[fim], palavras[fim + 1]):
                break  # pontuação entre as palavras separa os nomes
            if _maiuscula(seguinte):
                fim += 1
            elif (
                seguinte.casefold() in _CONECTORES
                and fim + 2 < len(palavras)
                and _so_espaco(texto, palavras[fim + 1], palavras[fim + 2])
                and _maiuscula(palavras[fim + 2].group())
            ):
                fim += 2
            else:
                break
        yield palavras, i, fim, texto[: palavras[i].start()]
        i = fim + 1


def nomes_citados_pela_pessoa(mensagem: str) -> set[tuple[str, ...]]:
    """Nomes próprios que a própria pessoa escreveu na mensagem atual (tuplas de tokens normalizados).

    O assistente pode repeti-los ("Não encontrei o Museu do Azulejo no mapa"): repetir o que a pessoa disse não é
    inventar um estabelecimento. Só a mensagem atual conta (nunca o histórico nem o texto do modelo).
    """

    citados: set[tuple[str, ...]] = set()
    for palavras, inicio, fim, _antes in _corridas(mensagem or ""):
        tokens = tuple(_tokens_normais(" ".join(p.group() for p in palavras[inicio : fim + 1])))
        if tokens:
            citados.add(tokens)
    return citados


_BUSCA = re.compile(
    r"\b(?:n[aã]o\s+(?:\w+\s+){0,1}?(?:encontr|ach|consegu|h[aá]|tenho|localiz|vi\b)\w*|sem\s+resultado|nenhum\s+resultado|"
    r"pesquis|procur|busc|encontr|achar|localiz|consult|verific|conferi)\w*",
    re.IGNORECASE,
)


def _sentenca_em(texto: str, posicao: int) -> str:
    """A sentença (até o próximo ponto final, de exclamação ou de interrogação, inclusive) que contém a posição."""

    inicio = max((m.end() for m in re.finditer(r"[.!?\n]", texto[:posicao])), default=0)
    fim = re.search(r"[.!?\n]", texto[posicao:])
    return texto[inicio : posicao + (fim.end() if fim else len(texto) - posicao)]


_FATO_DO_LUGAR = re.compile(
    r"\d|\bnota\b|\bavalia|\bestrela|\bpre[cç]o|\bcusta|\bcaro\b|\bbarato\b|\bR\$|\bhor[aá]rio|\babre\b|\bfecha\b|"
    r"\baberto\b|\bfechado\b|\bendere[cç]o|\bfica\s+(?:na|no|em)\b|\brua\b|\bavenida\b",
    re.IGNORECASE,
)


_FATO_NUMERICO = re.compile(
    r"\bnota\s*(?:de\s*)?\d|\d\s*(?:,|\.)\s*\d\b|R\$|\d+\s*(?:mil\s*)?avalia|\bàs?\s*\d|\b\d{1,2}\s*h\b|\b\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)


# Verbo de confirmação/busca + objeto de verificação ("não consegui confirmar/encontrar o preço…", "não encontrei o horário…").
# Nada de "não tenho/sei/há/vi" soltos: "Não há dúvida de que o Bar X é ótimo" afirma um fato (A1 da revisão da Tarefa 16).
# Palavras que AFIRMAM algo sobre o lugar (qualidade, comparação): a frase deixa de ser "de busca" (A1/P4).
_QUALIDADE = re.compile(
    r"\b(?:otim[oa]s?|melhor(?:es)?|pior(?:es)?|bom|boa|boas|bons|ruim|ruins|barat[oa]s?|car[oa]s?|"
    r"lotad[oa]s?|vazi[oa]s?|imperdivel|famos[oa]s?|especial|excelente|delicios[oa]s?|perfeit[oa]s?|"
    r"charmos[oa]s?|bonit[oa]s?|lind[oa]s?|incriveis|incrivel|maravilhos[oa]s?|agradavel|aconchegante|vista|defeitos?|"
    r"vale\s+(?:muito\s+)?a\s+pena|mais\s+\w+\s+(?:que|do\s+que)|tao\s+\w+\s+quanto)\b"
)
# Neutras DENTRO de uma pergunta ("Quer que eu recomende algo perto do Bar X?", "Ele está aberto?"); numa afirmação, afirmam (P5).
_NEUTRAS_EM_PERGUNTA = re.compile(r"\b(?:recomend\w+|aberto|aberta|fechado|fechada|fila|filas|tradicional)\b", re.IGNORECASE)

_NEGATIVA_DE_CONFIRMACAO = re.compile(
    r"\bnao\s+(?:consegui|conseguimos|pude|podemos)\s+(?:\w+\s+){0,1}?(?:confirmar|encontrar|verificar|localizar|achar)\b"
    # P4: objeto de VERIFICAÇÃO (lista fechada); "não encontrei um lugar mais bonito que X" não é negativa de confirmação.
    r"|\bnao\s+(?:encontrei|achei|localizei|confirmei|verifiquei)\s+(?:(?:o|a|os|as|nenhum|nenhuma)\s+)?"
    r"(?:informacao|informacoes|dado|dados|preco|valor|horario|horarios|ingresso|endereco|resultado|resultados)\b"
)


def _frase_de_busca(sentenca: str) -> bool:
    """Pergunta, negativa de achado ou verbo de busca ("não encontrei X", "quer que eu pesquise X?", "vou procurar X").

    Nota, avaliações, preço, horário ou endereço na mesma sentença desqualificam: o nome não vira "verificado" por
    ter sido repetido, e nenhum desses fatos pode ser atribuído a ele sem candidato verificado do turno/estado.
    """

    normal = _sem_acento_simples(sentenca)
    # Elogio, qualidade, fila, horário de funcionamento: fato sobre o lugar. "Não há dúvida de que o Bar X é o melhor" não é busca (A1).
    pergunta = sentenca.rstrip().endswith("?")
    if _QUALIDADE.search(normal) or (not pergunta and _NEUTRAS_EM_PERGUNTA.search(normal)):
        return False
    # A negativa só vale em frase SEM adjetivo/qualidade/horário/número sobre o lugar: o teste de fato vem ANTES (A1).
    if _NEGATIVA_DE_CONFIRMACAO.search(normal) and not re.search(
        r"\d|\b(?:mas|porem|entretanto|contudo|embora)\b", normal
    ) and not _FATO_DO_LUGAR.search(re.sub(r"\b(?:pre[cç]o|valor|hor[aá]rio|ingresso)\b", "", sentenca, flags=re.IGNORECASE)):
        # "Não consegui confirmar o preço do ingresso do Louvre" nega o fato; não atribui nenhum ao nome.
        return True
    if _FATO_DO_LUGAR.search(_NEUTRAS_EM_PERGUNTA.sub("", sentenca) if pergunta else sentenca):
        return False
    return pergunta or _BUSCA.search(_sem_acento_simples(sentenca)) is not None


def _sem_acento_simples(texto: str) -> str:
    return " ".join(_tokens_normais(texto))


def nomes_do_texto(texto: str, limite: int = 40) -> tuple[str, ...]:
    """Sequências de nome próprio de um texto (as mesmas que a verificação reconhece). Para aceitar nomes de fonte citada."""

    achados: list[str] = []
    for palavras, i, fim, _antes in _corridas(texto):
        nome = " ".join(p.group() for p in palavras[i : fim + 1])
        if nome and nome not in achados:
            achados.append(nome)
        if len(achados) >= limite:
            break
    return tuple(achados)


def termos_do_texto(texto: str) -> frozenset[str]:
    """Palavras do texto (sem pontuação, sem acento, minúsculas): os termos do resumo da busca para conferir siglas e partes físicas."""

    return frozenset(item for achado in _PALAVRA.finditer(texto or "") for item in _tokens_normais(achado.group()))


def _frase_de_estabelecimento(sentenca: str) -> bool:
    """A frase tem tipo de estabelecimento, elogio/qualidade, nota ou verbo de recomendação (nome desses termos continua barrado)."""

    normais = _tokens_normais(sentenca)
    return (
        any(item in _CATEGORIAS_DE_LUGAR or item in _TIPOS_GENERICOS or item in _VERBOS_E_SINAIS_DE_RECOMENDACAO for item in normais)
        or _QUALIDADE.search(_sem_acento_simples(sentenca)) is not None
    )


# T20 (PR3): rótulo de uma lista de preços. Só vale no COMEÇO de uma linha ou item e em frase sem elogio: "O bar Reserva é
# ótimo" continua barrado.
_ROTULOS_DE_PRECO = frozenset(
    "inteira inteiro reduzida reduzidas reduzido gratuidade gratuidades reserva validade condicoes categorias cortesia taxa atencao".split()
)
_COMECO_DE_ITEM = re.compile(r"(?:^|\n)[ \t]*(?:(?:[-•*]|\d+[.)])[ \t]+)?(?:\*\*)?$")


def nomes_proprios_nao_verificados(
    texto: str,
    contexto: ContextoDaViagem,
    candidatos: tuple[Candidato, ...] = (),
    mensagem_da_pessoa: str = "",
    nomes_extras: tuple[str, ...] = (),
    termos_da_fonte: frozenset[str] = frozenset(),
) -> list[str]:
    """Sequências de nome próprio do texto que o servidor não conhece. Vazio = nada a barrar.

    O nome que a pessoa escreveu na mensagem atual só pode ser repetido em frase de **busca, negativa ou pergunta**
    ("não encontrei X", "quer que eu pesquise X?", "vou procurar X"). Em afirmação ("o Bar Fulano é bom", "o Bar Fulano
    tem nota 4,8") ele é tratado como nome desconhecido: repetir não valida fato nenhum sobre o lugar.
    """

    base = frases_conhecidas(contexto, candidatos)
    # B10: a cidade da dica do servidor ("Roma não está entre os destinos") pode ser dita pelo modelo ao explicar a
    # limitação. É só o nome da cidade, inteiro: "Cantina Roma" (um nome maior que a cidade) continua barrado.
    base_sem_extras = base
    base = base | {tuple(_tokens_normais(nome)) for nome in nomes_extras if _tokens_normais(nome)}
    citados = nomes_citados_pela_pessoa(mensagem_da_pessoa)
    palavras = list(_PALAVRA.finditer(texto))
    desconhecidos: list[str] = []
    for palavras, i, fim, antes in _corridas(texto):
        corrida = [p.group() for p in palavras[i : fim + 1]]
        comeca_frase = not antes.strip() or _FIM_DE_FRASE.search(antes) is not None or re.search(r"\d\.\s*$", antes)
        # Número de nota/avaliações/preço/horário em QUALQUER ponto do texto (inclusive "Ele tem nota 4,8." na frase
        # seguinte) tira a permissão: não há como provar que o número não é do nome citado.
        busca = (
            bool(citados)
            and _FATO_NUMERICO.search(texto) is None
            and _frase_de_busca(_sentenca_em(texto, palavras[i].start()))
        )
        conhecidas = base | citados if busca else base
        # O atalho do começo de frase ("Cantina Roma…": 1ª palavra maiúscula por gramática, resto conhecido) NÃO vale
        # para os nomes extras da dica: senão "Cantina Roma é a melhor pizzaria." passaria só porque Roma é a cidade.
        conhecidas_do_resto = base_sem_extras | citados if busca else base_sem_extras
        normal = tuple(_tokens_normais(" ".join(corrida)))
        if (
            len(normal) == 1
            and normal[0] in _ROTULOS_DE_PRECO
            and _COMECO_DE_ITEM.search(antes) is not None
            and _QUALIDADE.search(_sem_acento_simples(_sentenca_em(texto, palavras[i].start()))) is None
        ):
            continue
        if normal == ("uniao", "europeia"):
            continue
        if (
            len(normal) == 1
            and termos_da_fonte
            and normal[0] in _TERMOS_DA_FONTE
            and _TERMOS_DA_FONTE[normal[0]] & termos_da_fonte
            and not _frase_de_estabelecimento(_sentenca_em(texto, palavras[i].start()))
        ):
            continue  # sigla/parte física que a FONTE da busca deste turno traz, em frase sem estabelecimento nem elogio
        if normal and not _permitida(normal, conhecidas):
            ignorar = False
            if comeca_frase:
                if len(corrida) == 1:
                    # Uma palavra no começo de frase é maiúscula por gramática ("Ah, entendi.", "Ótimo! Me diga…",
                    # "Voos que chegam…"). Só vale como possível nome com SINAL de estabelecimento na frase: uma
                    # categoria de lugar ("Fulano é a melhor balada.") ou "é/fica/abre… + elogio" ("Skye é ótimo.").
                    # Palavra comum conhecida e advérbio em -mente nunca contam.
                    primeira = corrida[0].casefold()
                    ignorar = (
                        primeira in _INICIOS_COMUNS
                        or primeira.endswith("mente")
                        or not _tem_sinal_de_estabelecimento(texto, palavras, i, fim)
                    )
                else:
                    resto = tuple(_tokens_normais(" ".join(corrida[1:])))
                    # B12: "Em Roma, não dá para…": abertura COMUM da língua ("Em", "Para", "No") + cidade da dica. Os nomes
                    # extras só valem aqui quando a 1ª palavra é comum; "Cantina Roma" segue barrado.
                    if corrida[0].casefold() in _INICIOS_COMUNS:
                        ignorar = bool(resto) and _permitida(resto, conhecidas)
                    else:
                        ignorar = bool(resto) and _permitida(resto, conhecidas_do_resto)
            if not ignorar:
                desconhecidos.append(" ".join(corrida))
    return desconhecidos
