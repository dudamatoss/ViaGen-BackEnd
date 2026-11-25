"""Texto de lugares: normalização única e comparação de nomes entre idiomas.

Fonte única da normalização (antes havia três cópias: identificação, pesquisa e pontos). A comparação de nomes
serve à identificação de paradas: o nome que a IA escreveu ("Coliseu", "Coliseo") e o que o Google devolve
("Colosseum", "Colosseo") podem não ter nenhuma palavra em comum. A tabela de equivalências abaixo é só
**reforço de pontuação**: nunca confirma um lugar sozinha (a cidade/raio e o tipo continuam obrigatórios).
"""

import re
import unicodedata
from difflib import SequenceMatcher


def sem_acento(texto: str) -> str:
    """Minúsculas e sem acento. Não mexe em espaços."""

    base = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(letra for letra in base if not unicodedata.combining(letra))


def normalizar(texto: str | None) -> str:
    """Minúsculas, sem acento, espaços únicos."""

    if not texto:
        return ""
    return " ".join(sem_acento(texto).split())


def menciona_cidade(texto: str | None, cidade: str) -> bool:
    """Reconhece a cidade num trecho do endereço ("Bonito - MS"), sem pegar outro município."""

    if not texto:
        return False
    esperada = normalizar(cidade)
    if not esperada:
        return False
    for parte in texto.split(","):
        trecho = normalizar(parte)
        if trecho == esperada or trecho.startswith(f"{esperada} - "):
            return True
    return False


# Palavras sem valor de identificação (artigos e preposições de vários idiomas).
_VAZIAS = frozenset(
    {
        "de", "do", "da", "dos", "das", "e", "o", "a", "os", "as", "em", "no", "na", "nos", "nas",
        "di", "del", "della", "dei", "delle", "al", "alla", "il", "lo", "la", "le", "les", "el", "los", "las",
        "the", "of", "and", "at", "y", "du", "des", "et", "von", "der", "die", "das", "dos", "d", "l",
    }
)

# Classes de equivalência entre idiomas, por palavra já normalizada. A chave é a forma canônica.
_EQUIVALENTES: dict[str, tuple[str, ...]] = {
    "colosseo": ("coliseu", "coliseo", "colosseum", "colosseo", "colisee", "kolosseum"),
    "pantheon": ("panteao", "panteon", "pantheon", "pantheon"),
    "fonte": ("fontana", "fontaine", "fountain", "fonte", "fuente", "brunnen"),
    "foro": ("foro", "forum", "forum", "forio"),
    "romano": ("romano", "roman", "romain", "romana"),
    "gruta": ("gruta", "grotta", "cave", "cueva", "grotte"),
    "praca": ("praca", "piazza", "plaza", "square", "platz"),
    "igreja": ("igreja", "chiesa", "church", "iglesia", "eglise", "kirche"),
    "catedral": ("catedral", "cattedrale", "cathedral", "duomo", "cathedrale"),
    "basilica": ("basilica", "basilique"),
    "museu": ("museu", "museo", "museum", "musee"),
    "palacio": ("palacio", "palazzo", "palace", "palais"),
    "torre": ("torre", "tower", "turm"),
    "ponte": ("ponte", "bridge", "pont", "puente", "brucke"),
    "parque": ("parque", "parco", "park", "parc"),
    "praia": ("praia", "spiaggia", "beach", "playa", "plage"),
    "mercado": ("mercado", "mercato", "market", "marche", "markt"),
    "cachoeira": ("cachoeira", "cascata", "waterfall", "cascada", "cascade", "falls"),
    "castelo": ("castelo", "castello", "castle", "castillo", "chateau"),
    "restaurante": ("restaurante", "ristorante", "restaurant", "trattoria", "osteria"),
    "cristo": ("cristo", "christ", "cristo"),
    "redentor": ("redentor", "redeemer", "redentore"),
    "azul": ("azul", "blu", "blue", "bleu"),
    "lago": ("lago", "lake", "lac"),
    "rio": ("rio", "river", "fiume", "riviere"),
    "santo": ("santo", "san", "saint"),
    "acucar": ("acucar", "sugar", "zucchero"),
    "antonio": ("antonio", "anthony", "antoine", "antonius"),
    "matriz": ("matriz", "mother", "matrice"),
    "pao": ("pao", "pane", "loaf"),
}
_CANONICA = {forma: chave for chave, formas in _EQUIVALENTES.items() for forma in formas}

# Prefixos de atividade que a IA põe antes do nome do lugar ("Almoço no Juanita", "Flutuação no Rio da Prata").
_PREFIXOS_DE_ATIVIDADE = (
    "almoco", "jantar", "cafe da manha", "cafe da tarde", "lanche", "brunch", "happy hour", "visita ao", "visita a",
    "visita ao", "passeio ao", "passeio a", "passeio no", "passeio na", "passeio pelo", "passeio pela", "tour no",
    "tour na", "tour pelo", "tour pela", "flutuacao no", "flutuacao na", "flutuacao em", "flutuacao",
    "mergulho no", "mergulho na", "mergulho em", "trilha ao", "trilha a", "trilha no", "trilha na", "trilha do",
    "trilha da", "banho no", "banho na", "banho em", "cavalgada", "rafting no", "rafting na", "boia cross no",
    "boiacross no", "check-in no", "check-in na", "check in no", "check in na", "noite no", "noite na", "drinks no",
    "drinks na", "drinks em", "show no", "show na", "passeio", "bairro", "visita guiada", "happy hour",
)
_SEPARADORES = (" - ", " – ", " — ", "–", "—", " | ", ": ", " e entorno", " e arredores", " com ", " (", ", ")


# Palavras de categoria/atividade que não identificam o lugar ("Zia Restaurant" = "Zia"). Saem dos tokens distintivos.
_DESCRITORES = frozenset(
    {
        "restaurante", "restaurant", "ristorante", "trattoria", "osteria", "bar", "pub", "bistro", "cafe", "cafeteria",
        "lanchonete", "pizzaria", "pousada", "hotel", "hostel", "resort", "eco", "ecoturismo", "turismo", "lodge",
        "passeio", "visita", "guiada", "bairro", "distrito",
    }
)
# Grupo de categoria: pousada/hotel e restaurante/bar são coisas diferentes ("Pousada Juanita" não é "Restaurante Juanita").
# Comer e beber formam um grupo só: "Juanita Bar" = "Juanita Restaurante" (C3). Sem categoria no nome: sem grupo.
_GRUPO_DA_CATEGORIA = {
    "restaurante": "comer", "restaurant": "comer", "ristorante": "comer", "trattoria": "comer", "osteria": "comer",
    "bistro": "comer", "cafe": "comer", "cafeteria": "comer", "lanchonete": "comer", "pizzaria": "comer",
    "bar": "comer", "pub": "comer",
    "pousada": "dormir", "hotel": "dormir", "hostel": "dormir", "resort": "dormir", "lodge": "dormir",
}
# Substantivo genérico do pedido -> tipos do Google que o confirmam quando o nome do candidato não o traz (N4).
_TIPOS_DO_SUBSTANTIVO = {
    "igreja": {"church", "place_of_worship"}, "capela": {"church", "place_of_worship"},
    "catedral": {"church", "place_of_worship"}, "basilica": {"church", "place_of_worship"},
    "museu": {"museum", "art_museum", "history_museum"}, "parque": {"park", "national_park", "state_park"},
    "gruta": {"cave", "natural_feature"}, "rio": {"river", "natural_feature"}, "lago": {"lake", "natural_feature"},
    "lagoa": {"lake", "natural_feature"}, "praia": {"beach", "natural_feature"}, "cachoeira": {"waterfall", "natural_feature"},
    "cachoeiras": {"waterfall", "natural_feature"}, "serra": {"natural_feature"}, "mirante": {"observation_deck", "natural_feature"},
    "ilha": {"natural_feature"}, "praca": {"plaza", "park"}, "ponte": {"bridge"}, "castelo": {"castle"},
}
# Expressões (nunca a palavra solta: "Line", "Office", "Skip" são nomes de lugar) que revelam operador de passeio.
_FRASES_DE_OPERADOR = ("skip the line", "skip line", "ticket office", "tickets office", "salta la fila", "saltar la fila", "sin colas", "coupe file")
# Complemento depois do hífen que revela operador de passeio, não o lugar ("Colosseum - Underground Tour").
_CAUDA_DE_OPERADOR = frozenset(
    {"tour", "tours", "passeio", "passeios", "visita", "visitas", "guiada", "guided", "ticket", "tickets", "ingresso",
     "ingressos", "excursao", "transfer", "experience", "experiencia", "agencia", "viagens", "underground", "show",
     # r1: italiano, espanhol e francês ("Colosseo - Biglietti", "Coliseo - Entradas", "Colisée - Billets")
     "biglietti", "biglietto", "visite", "visita", "guidata", "entradas", "entrada", "billets", "billet", "reservas",
     "reserva", "prenotazione", "excursiones", "excursion"}
)
# Substantivo genérico: sozinho não identifica nenhum lugar ("Passeio na Praia", "Visita ao Museu").
_GENERICOS = frozenset(
    {
        "praia", "museu", "parque", "igreja", "capela", "catedral", "basilica", "praca", "centro", "mirante", "cachoeira",
        "cachoeiras", "gruta", "rio", "lago", "lagoa", "trilha", "mercado", "ponte", "palacio", "castelo", "jardim",
        "restaurante", "pousada", "hotel", "bar", "cafe", "loja", "shopping", "cidade", "vila", "rua", "avenida",
        "serra", "ilha", "fazenda", "sitio", "balneario",
    }
) | _DESCRITORES
# Palavras que o NOME DO GOOGLE pode ter a mais sem mudar de lugar ("Gruta do Lago Azul" quando se pediu "Lago Azul").
_EXTRAS_TOLERADOS = _DESCRITORES | {"gruta", "parque", "igreja", "capela", "museu", "praia", "cachoeira", "estancia", "recanto"}
_COMPOSTOS = {"ecoresort": ("eco", "resort"), "ecopousada": ("eco", "pousada"), "ecoparque": ("eco", "parque")}
_PARENTESES = re.compile(r"\([^)]*\)")
_ARTIGOS_EXTRAS = frozenset({"come", "degli", "delle", "sul", "per", "con", "sans", "aux", "des", "nossa", "nosso"})


def tokens_do_nome(texto: str | None, ignorar: tuple[str, ...] = ()) -> list[str]:
    """Palavras do nome sem acento, sem pontuação, sem artigos/preposições, sem partes entre parênteses."""

    base = normalizar(_PARENTESES.sub(" ", texto or ""))
    for sinal in "-'’`´.,;:!?()[]\"/&–—":
        base = base.replace(sinal, " ")
    fora = {palavra for item in ignorar for palavra in normalizar(item).split()}
    saida: list[str] = []
    for palavra in base.split():
        if palavra in _VAZIAS or palavra in fora or palavra in _ARTIGOS_EXTRAS or len(palavra) <= 2:
            continue
        saida.extend(_COMPOSTOS.get(palavra, (palavra,)))
    return saida


def tokens_distintivos(texto: str | None, ignorar: tuple[str, ...] = ()) -> list[str]:
    """Os tokens que identificam o lugar: sem palavras de categoria. Se só sobrar categoria, vale tudo."""

    todos = tokens_do_nome(texto, ignorar)
    return [t for t in todos if t not in _DESCRITORES] or todos


def nome_generico(texto: str | None, ignorar: tuple[str, ...] = ()) -> bool:
    """O nome, sem categoria e sem cidade, é UM substantivo genérico (ou nada): não identifica lugar nenhum.

    Duas palavras genéricas juntas ("Parque das Cachoeiras") já nomeiam um lugar."""

    distintivos = tokens_distintivos(texto, ignorar)
    return not distintivos or (len(distintivos) == 1 and distintivos[0] in _GENERICOS)


def _canonico(palavra: str) -> str:
    return _CANONICA.get(palavra, palavra)


def _casar(pedido: list[str], candidato: list[str]) -> tuple[int, list[str]]:
    """Casa palavras uma a uma: iguais/equivalentes, e no máximo UMA com erro de digitação (razão >= 0,8).

    Dois pares aproximados no mesmo nome ("Lagoa Misteriosa" x "Lago Misterioso") deixam de casar: é outro lugar.
    Devolve quantas casaram e as palavras do candidato que sobraram.
    """

    restantes = list(candidato)
    casadas = 0
    sobra_do_pedido: list[str] = []
    for palavra in pedido:
        achada = next((i for i, outra in enumerate(restantes) if _canonico(palavra) == _canonico(outra)), None)
        if achada is None:
            sobra_do_pedido.append(palavra)
        else:
            restantes.pop(achada)
            casadas += 1
    for palavra in sobra_do_pedido:
        melhor, indice = 0.0, -1
        for posicao, outra in enumerate(restantes):
            if min(len(palavra), len(outra)) >= 4:
                razao = SequenceMatcher(None, palavra, outra).ratio()
                if razao > melhor:
                    melhor, indice = razao, posicao
        if indice >= 0 and melhor >= 0.8:
            restantes.pop(indice)
            casadas += 1
            break  # no máximo um par aproximado
    return casadas, restantes


def similaridade_de_nome(pedido: str | None, candidato: str | None, ignorar: tuple[str, ...] = ()) -> float:
    """0..1: quanto o nome do candidato (Google) designa o lugar do pedido (IA). Cobertura BIDIRECIONAL.

    Sobre os tokens distintivos (sem categoria, artigo, cidade): `cobertura_do_pedido` = parte do pedido que o
    candidato tem; `cobertura_do_candidato` = parte do candidato que o pedido tem (palavras a mais do candidato só
    são toleradas se forem categoria, como "Ecoturismo"). A nota é a menor das duas. Assim "Zia Restaurant" não
    é "Trattoria da Zia Bellatrix", "Pousada Solar da Serra" não é "Pousada Solar da Serra Encantada", "Lago Azul"
    não é "Gruta do Lago Azul" quando se pediu a gruta e "Mosaico del Cristo…" não é "Cristo Redentor".
    Nome que é só substantivo genérico ("Praia", "Museu") nunca confirma nada: nota 0.
    """

    # Nome com complemento depois de hífen ("Virada's do Largo- Restaurante da Beth"): vale o nome inteiro OU o começo.
    partes = re.split(r"\s*[-–—:]\s+|\s+[-–—]\s*", candidato or "", maxsplit=1)
    inicio = partes[0]
    cauda = partes[1] if len(partes) > 1 else ""
    if (
        inicio and cauda and tokens_do_nome(inicio, ignorar)
        and not (set(tokens_do_nome(cauda)) & _CAUDA_DE_OPERADOR)  # n3: "Colosseum - Underground Tour" é operador
        and not any(frase in normalizar(cauda) for frase in _FRASES_DE_OPERADOR)
    ):
        return max(_similaridade(pedido, candidato, ignorar), _similaridade(pedido, inicio, ignorar))
    return _similaridade(pedido, candidato, ignorar)


def _similaridade(pedido: str | None, candidato: str | None, ignorar: tuple[str, ...]) -> float:
    if ignorar and not (tokens_do_nome(pedido, ignorar) and tokens_do_nome(candidato, ignorar)):
        ignorar = ()  # o nome é a própria cidade ("Rio de Janeiro" em Rio de Janeiro): sem o que ignorar
    if nome_generico(pedido, ignorar) or nome_generico(candidato, ignorar):
        return 0.0
    a = tokens_distintivos(pedido, ignorar)
    b = tokens_distintivos(candidato, ignorar)
    casadas, sobra = _casar(a, b)
    if casadas == 0:
        return 0.0
    cobertura_pedido = casadas / len(a)
    nao_toleradas = [t for t in sobra if t not in _EXTRAS_TOLERADOS]
    cobertura_candidato = casadas / (casadas + len(nao_toleradas))
    nota = min(cobertura_pedido, cobertura_candidato)
    # N2: mesmo nome próprio, categorias de grupos diferentes (pousada x restaurante) = outro estabelecimento.
    grupos_pedido = {_GRUPO_DA_CATEGORIA[t] for t in tokens_do_nome(pedido, ignorar) if t in _GRUPO_DA_CATEGORIA}
    grupos_candidato = {_GRUPO_DA_CATEGORIA[t] for t in tokens_do_nome(candidato, ignorar) if t in _GRUPO_DA_CATEGORIA}
    if grupos_pedido and grupos_candidato and not (grupos_pedido & grupos_candidato):
        nota = min(nota, 0.5)
    return nota


def _revela_operador(pedido: str | None, candidato: str | None) -> bool:
    """O nome do candidato traz palavra ou expressão de operador de passeio (ingresso, tour, visita guiada, skip the
    line) que o pedido não tem: é a venda do passeio, não o monumento (r1, também na passada branda)."""

    extras = set(tokens_do_nome(candidato)) - set(tokens_do_nome(pedido))
    texto = normalizar(candidato)
    return bool(extras & _CAUDA_DE_OPERADOR) or any(frase in texto for frase in _FRASES_DE_OPERADOR)


def pedido_inteiro_no_candidato(
    pedido: str | None, candidato: str | None, ignorar: tuple[str, ...] = (), tipos: list[str] | None = None
) -> bool:
    """Passada branda: o pedido tem UMA palavra específica (>= 5 letras, fora substantivos genéricos como igreja,
    rio, parque) e o candidato a contém. Cobre o nome popular de um título longo ("Igreja do Rosário" x "Nossa
    Senhora do Rosário dos Homens Pretos"). Com duas ou mais palavras específicas ("Cristo Redentor", "Solar da
    Serra Encantada") a regra não se aplica: ali a cobertura bidirecional é a única prova.

    N4: se o pedido traz um substantivo genérico (igreja, rio, lagoa, gruta...), o candidato precisa tê-lo no nome
    OU ter um tipo do Google que o confirme (igreja -> `church`). "Rio Formoso" não é "Hotel Formoso"; "Igreja do
    Rosário" não é "Rosário Bar". A categoria (pousada, bar...) também precisa ser do mesmo grupo (N2).
    """

    if nome_generico(pedido, ignorar) or nome_generico(candidato, ignorar):
        return False
    if _revela_operador(pedido, candidato):
        return False  # "Colosseo - Biglietti", "Coliseo - Entradas": a passada branda também não aceita operador de passeio
    distintivos = tokens_distintivos(pedido, ignorar)
    especificos = [t for t in distintivos if t not in _GENERICOS]
    if len(especificos) != 1 or len(especificos[0]) < 5:
        return False
    candidatos = tokens_distintivos(candidato, ignorar)
    casadas, _ = _casar(especificos, candidatos)
    if casadas != 1:
        return False
    for substantivo in (t for t in distintivos if t in _GENERICOS and t in _TIPOS_DO_SUBSTANTIVO):
        if _casar([substantivo], candidatos)[0] == 1:
            continue
        if not (set(tipos or []) & _TIPOS_DO_SUBSTANTIVO[substantivo]):
            return False
    grupos_pedido = {_GRUPO_DA_CATEGORIA[t] for t in tokens_do_nome(pedido, ignorar) if t in _GRUPO_DA_CATEGORIA}
    grupos_candidato = {_GRUPO_DA_CATEGORIA[t] for t in tokens_do_nome(candidato, ignorar) if t in _GRUPO_DA_CATEGORIA}
    return not (grupos_pedido and grupos_candidato and not (grupos_pedido & grupos_candidato))


def variantes_do_nome(nome: str) -> list[str]:
    """Formas alternativas do mesmo nome para uma segunda busca, sem repetir a original. Ordem de preferência."""

    base = " ".join(nome.split())
    vistas = {normalizar(base)}
    saida: list[str] = []

    def acrescentar(texto: str) -> None:
        limpo = " ".join(texto.split()).strip(" -–—,:;|")
        chave = normalizar(limpo)
        if len(chave) >= 3 and chave not in vistas:
            vistas.add(chave)
            saida.append(limpo)

    atual = base
    for separador in _SEPARADORES:
        indice = atual.casefold().find(separador.casefold())
        if indice > 2:
            atual = atual[:indice]
    acrescentar(atual)
    sem_prefixo = atual
    minusculo = normalizar(sem_prefixo)
    for prefixo in sorted(_PREFIXOS_DE_ATIVIDADE, key=len, reverse=True):
        if minusculo.startswith(prefixo + " "):
            palavras_do_prefixo = len(prefixo.split())
            restantes = sem_prefixo.split()[palavras_do_prefixo:]
            while len(restantes) > 1 and normalizar(restantes[0]) in _VAZIAS:  # "Almoço no Juanita" -> "Juanita"
                restantes.pop(0)
            sem_prefixo = " ".join(restantes)
            break
    acrescentar(sem_prefixo)
    acrescentar(sem_acento(sem_prefixo))
    return saida


def texto_do_google(valor: object) -> str | None:
    """Campo `{"text": ...}` da Places API: o texto sem as bordas em branco, ou `None` se ausente ou vazio."""

    if not isinstance(valor, dict):
        return None
    texto = valor.get("text")
    if not isinstance(texto, str):
        return None
    limpo = texto.strip()
    return limpo or None
