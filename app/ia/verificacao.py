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


def _permitida(corrida: tuple[str, ...], conhecidas: set[tuple[str, ...]]) -> bool:
    if all(item in _COMUNS for item in corrida):
        return True
    # O nome inteiro (ou um trecho contíguo dele: "Museu" em "Museu de Arte") precisa constar.
    # Nunca o contrário: um nome maior que a cidade não é a cidade.
    if any(_sublista(corrida, conhecida) for conhecida in conhecidas):
        return True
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


def _frase_de_busca(sentenca: str) -> bool:
    """Pergunta, negativa de achado ou verbo de busca ("não encontrei X", "quer que eu pesquise X?", "vou procurar X").

    Nota, avaliações, preço, horário ou endereço na mesma sentença desqualificam: o nome não vira "verificado" por
    ter sido repetido, e nenhum desses fatos pode ser atribuído a ele sem candidato verificado do turno/estado.
    """

    if _FATO_DO_LUGAR.search(sentenca):
        return False
    return sentenca.rstrip().endswith("?") or _BUSCA.search(_sem_acento_simples(sentenca)) is not None


def _sem_acento_simples(texto: str) -> str:
    return " ".join(_tokens_normais(texto))


def nomes_proprios_nao_verificados(
    texto: str,
    contexto: ContextoDaViagem,
    candidatos: tuple[Candidato, ...] = (),
    mensagem_da_pessoa: str = "",
    nomes_extras: tuple[str, ...] = (),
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
