"""Destino citado pela pessoa que não faz parte da viagem: DICA para o modelo (Tarefa 11, B8/B9, D18).

Na rodada real, "No segundo dia saio do Rio, visito Roma e volto" recebeu respostas irrelevantes do modelo. A primeira
solução (B8) respondia sem modelo e a Revisão mostrou falsos positivos graves ("Saio de Lisboa às 8h… adapta o
primeiro dia", "Cantina Roma", "Paris 6", "estilo Chicago", "amigo Orlando"), que perdiam o pedido principal. D18: o
servidor NÃO responde mais. Ele só acrescenta ao contexto do turno uma dica ("a mensagem cita X como destino e X não é
da viagem; se a pessoa pede para ir lá, explique a limitação e ofereça alternativas reais"), e o modelo decide.

A dica só sai quando a cidade é ALVO de um verbo de deslocamento ("ir a/para", "visitar", "voltar de", "passar por",
"dar uma ida a", "muda a viagem pra") e não é parte de nome de lugar ("Cantina Roma", "Paris 6", "Roma Pizzaria") nem de
outra expressão ("estilo Chicago", "tipo os de Roma", "saio de Lisboa"). Cidade fora da lista nunca dispara. Sem chamada
paga.
"""

import re
import unicodedata

from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.ia.validacao import _cidades_permitidas, _normalizar, cidade_da_viagem, pais_canonico, paises_da_viagem

# Cidades que o assistente reconhece como destino distante (normalizadas, sem acento). Lista fechada e conservadora.
_CIDADES = {
    "roma": "Roma", "rome": "Roma", "paris": "Paris", "londres": "Londres", "london": "Londres", "madri": "Madri",
    "madrid": "Madri", "barcelona": "Barcelona", "lisboa": "Lisboa", "lisbon": "Lisboa",
    "berlim": "Berlim", "berlin": "Berlim", "amsterda": "Amsterdã", "amsterdam": "Amsterdã", "viena": "Viena",
    "vienna": "Viena", "praga": "Praga", "prague": "Praga", "budapeste": "Budapeste", "veneza": "Veneza",
    "venice": "Veneza", "florenca": "Florença", "florence": "Florença", "milao": "Milão", "milan": "Milão",
    "napoles": "Nápoles", "atenas": "Atenas", "athens": "Atenas", "istambul": "Istambul", "istanbul": "Istambul",
    "dubai": "Dubai", "cairo": "Cairo", "marrakech": "Marrakech", "nova york": "Nova York", "new york": "Nova York",
    "los angeles": "Los Angeles", "miami": "Miami", "las vegas": "Las Vegas",
    "san francisco": "San Francisco", "chicago": "Chicago", "toronto": "Toronto", "cancun": "Cancún",
    "cidade do mexico": "Cidade do México", "buenos aires": "Buenos Aires",
    "montevideu": "Montevidéu", "bogota": "Bogotá", "cusco": "Cusco", "toquio": "Tóquio",
    "tokyo": "Tóquio", "quioto": "Quioto", "kyoto": "Quioto", "osaka": "Osaka", "seul": "Seul", "seoul": "Seul",
    "pequim": "Pequim", "beijing": "Pequim", "xangai": "Xangai", "shanghai": "Xangai", "bangkok": "Bangkok",
    "singapura": "Singapura", "singapore": "Singapura", "sydney": "Sydney", "sidney": "Sydney", "cidade do cabo": "Cidade do Cabo",
    "moscou": "Moscou", "estocolmo": "Estocolmo", "copenhague": "Copenhague", "oslo": "Oslo", "dublin": "Dublin",
    "bruxelas": "Bruxelas", "zurique": "Zurique", "genebra": "Genebra", "munique": "Munique",
    "sao paulo": "São Paulo", "brasilia": "Brasília",
    "belo horizonte": "Belo Horizonte", "curitiba": "Curitiba", "florianopolis": "Florianópolis", "manaus": "Manaus",
    "porto alegre": "Porto Alegre", "rio de janeiro": "Rio de Janeiro",
}
# D17: capitais brasileiras e cidades turísticas (Brasil e exterior) que ficam a mais de 100 km de qualquer roteiro comum. Valem só
# para o LUGAR do hotel/aeroporto pedido (não para "visitar a Fortaleza de São Marcelo" ou "o recife de corais"). Fora: "natal" e
# "vitoria" (palavras comuns), cidades a menos de ~100 km de uma capital listada e os municípios de `_MUNICIPIOS_VIZINHOS`.
_CIDADES_DE_HOSPEDAGEM = {
    "salvador": "Salvador", "fortaleza": "Fortaleza", "recife": "Recife", "belem": "Belém", "goiania": "Goiânia",
    "sao luis": "São Luís", "maceio": "Maceió", "teresina": "Teresina", "joao pessoa": "João Pessoa", "aracaju": "Aracaju",
    "cuiaba": "Cuiabá", "campo grande": "Campo Grande", "porto velho": "Porto Velho", "rio branco": "Rio Branco",
    "macapa": "Macapá", "boa vista": "Boa Vista", "palmas": "Palmas",
    "buzios": "Búzios", "cabo frio": "Cabo Frio", "arraial do cabo": "Arraial do Cabo", "paraty": "Paraty",
    "angra dos reis": "Angra dos Reis", "ilhabela": "Ilhabela", "campos do jordao": "Campos do Jordão", "gramado": "Gramado",
    "canela": "Canela", "bento goncalves": "Bento Gonçalves", "foz do iguacu": "Foz do Iguaçu", "bonito": "Bonito",
    "porto seguro": "Porto Seguro", "trancoso": "Trancoso", "jericoacoara": "Jericoacoara",
    "fernando de noronha": "Fernando de Noronha", "lencois": "Lençóis", "porto de galinhas": "Porto de Galinhas",
    "maragogi": "Maragogi", "pipa": "Pipa", "tiradentes": "Tiradentes",
    "sevilha": "Sevilha", "valencia": "Valência", "bilbao": "Bilbao", "lyon": "Lyon", "marselha": "Marselha",
    "cannes": "Cannes", "edimburgo": "Edimburgo", "manchester": "Manchester", "liverpool": "Liverpool", "bruges": "Bruges",
    "frankfurt": "Frankfurt", "hamburgo": "Hamburgo", "salzburgo": "Salzburgo", "santorini": "Santorini",
    "mykonos": "Mykonos", "dubrovnik": "Dubrovnik", "reykjavik": "Reykjavik", "helsinki": "Helsinque", "varsovia": "Varsóvia",
    "cracovia": "Cracóvia", "tel aviv": "Tel Aviv", "jerusalem": "Jerusalém", "doha": "Doha", "abu dhabi": "Abu Dhabi",
    "mumbai": "Mumbai", "bali": "Bali", "hanoi": "Hanói", "hong kong": "Hong Kong", "melbourne": "Melbourne",
    "auckland": "Auckland", "havana": "Havana", "punta cana": "Punta Cana", "santiago": "Santiago", "quito": "Quito",
    "medellin": "Medellín", "cartagena": "Cartagena", "assuncao": "Assunção", "washington": "Washington",
    "orlando": "Orlando", "boston": "Boston", "seattle": "Seattle", "vancouver": "Vancouver", "montreal": "Montreal",
    "punta del este": "Punta del Este", "ushuaia": "Ushuaia", "bariloche": "Bariloche", "lima": "Lima",
}
_PREP_DE_DESTINO = r"(?:a|ao|para|pra|pro|ate|em)"
_ARTIGO = r"(?:o\s+|a\s+)?"
# Padrões com {C} = a cidade (já normalizada). Só a cidade como alvo do deslocamento.
_ALVOS = (
    rf"\bvisit\w*\s+{_ARTIGO}{{C}}\b",
    rf"\bconhec\w*\s+{_ARTIGO}{{C}}\b",
    rf"\b(?:ir|vou|vamos|iremos|irei|fui|indo|viajar|viajo|viajamos)\s+(?:\w+\s+){{0,2}}{_PREP_DE_DESTINO}\s+{_ARTIGO}{{C}}\b",
    rf"\bida\s+{_PREP_DE_DESTINO}\s+{_ARTIGO}{{C}}\b",
    rf"\bvolt(?:ar|o|amos)\s+de\s+{{C}}\b",
    rf"\b(?:passar|passo|passamos)\s+por\s+{{C}}\b",
    rf"\bmuda\w*\s+(?:a\s+viagem\s+)?{_PREP_DE_DESTINO}\s+{{C}}\b",
    rf"\btroc\w*\s+(?:a\s+viagem\s+)?{_PREP_DE_DESTINO}\s+{{C}}\b",
)
_PERGUNTA_DE_CURIOSIDADE = re.compile(
    r"^\s*(qual|quais|quanto|quantos|quando|onde|como|o que|por que|porque|vale a pena|sera que|que horas)\b"
)


def _palavras(texto: str) -> str:
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sem_acento).split())


def _da_viagem(contexto: ContextoDaViagem, normal: str, nome: str, *, com_partida: bool = True) -> bool:
    """A cidade citada já é da viagem: destino, partida (salvo `com_partida=False`), cidade de alguma parada ou o país dela."""

    if cidade_da_viagem(contexto, nome, com_partida=com_partida):
        return True
    for destino in contexto.destinos:
        if normal in {_palavras(destino.nome_destino), _palavras(destino.cidade or "")}:
            return True
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            if any(_palavras(p.cidade or "") == normal for p in dia.paradas):
                return True
    return com_partida and normal in _palavras(contexto.viagem.local_de_partida or "")


def _seguido_de_nome_ou_numero(mensagem: str, normal: str, fim: int, texto: str) -> bool:
    """A palavra COLADA depois da cidade (sem pontuação no meio) é capitalizada ou número: nome de lugar."""

    trechos = list(re.finditer(r"[^\W_]+", mensagem))
    posicao = len(texto[:fim].split())
    if posicao >= len(trechos) or len(trechos) != len(texto.split()):
        return False
    entre = mensagem[trechos[posicao - 1].end() : trechos[posicao].start()]
    if entre.strip():  # vírgula, ponto, travessão…: a cidade terminou ali
        return False
    proxima = trechos[posicao].group()
    return proxima[:1].isdigit() or proxima[:1].isupper()


def destino_inviavel_citado(contexto: ContextoDaViagem, mensagem: str | None) -> str | None:
    """Nome (em português) da cidade que é ALVO de um deslocamento na mensagem e não faz parte da viagem; senão `None`."""

    texto = _palavras(mensagem or "")
    if not texto or contexto.proposta is None or _PERGUNTA_DE_CURIOSIDADE.search(texto):
        return None
    for normal, nome in sorted(_CIDADES.items(), key=lambda par: -len(par[0])):
        if _da_viagem(contexto, normal, nome):
            continue
        cidade = re.escape(normal)
        for modelo in _ALVOS:
            achado = re.search(modelo.replace("{C}", cidade), texto)
            if achado and not _seguido_de_nome_ou_numero(mensagem or "", normal, achado.end(), texto):
                return nome
    return None


def dica_de_destino_inviavel(contexto: ContextoDaViagem, cidade: str) -> dict[str, object]:
    """Dica para o contexto do turno (`estado_da_conversa.dica_do_servidor`). O modelo decide o que fazer com ela."""

    destinos: list[str] = []
    for destino in contexto.destinos:
        nome = (destino.cidade or destino.nome_destino or "").strip()
        if nome and nome not in destinos:
            destinos.append(nome)
    onde = destinos[0] if destinos else (contexto.viagem.local_de_partida or "a viagem")
    return {
        "cidade_citada_fora_da_viagem": cidade,
        "destinos_da_viagem": destinos,
        "orientacao": (
            f"A mensagem cita {cidade} como destino, e {cidade} não está entre os destinos da viagem. Se a pessoa pede para "
            f"ir lá, não proponha lugar nem alteração por causa dela: explique em 1 ou 2 frases que isso não cabe nesta "
            f"viagem e ofereça alternativas reais (por exemplo, algo em {onde} ou ajustar outro dia dentro dos destinos). "
            "Se a mensagem tem também outro pedido, atenda esse pedido normalmente."
        ),
    }


# Onde a pessoa pede para FICAR: palavra de hospedagem (ou de hospedar-se) e, perto dela, "em/no/na <cidade>". "Aeroporto" só vale
# como "aeroporto em/de <cidade>" (lugar do aeroporto), nunca "chego ao aeroporto vindo de <cidade>".
_ONDE_FICAR = r"(?:hotel|hoteis|hospedagem|hospedar|hospedo|hospedarei|hospedaremos|pousada|hostel|ficar|ficarei|ficaremos|fico)"
_ONDE_AEROPORTO = r"aeroporto\b[^.;!?]{0,25}?\b(?:em|de)"
# Cidade como ORIGEM, comparação ou lembrança: não é o lugar do hotel/aeroporto pedido.
_NAO_E_O_LUGAR = re.compile(
    r"\b(vindo|vindos|vem|veio|viemos|saindo|sai|saio|saimos|saiu|partindo|parto|chegando|ano passado|mes passado|semana passada|"
    r"estilo|tipo|parecid\w*|igual|igualzinho|como o|como a|fiquei|ficamos|estive|estivemos|fomos|foi|era|antigamente|lembra\w*|inspirad\w*)\b"
)
# Negação/recusa antes do achado na mesma oração ("não quero hotel em Roma", "sem hotel em Paris", "evitar Roma").
# A negação precisa estar LIGADA ao pedido de hotel: até 2 palavras antes dele ("não quero hotel", "sem hotel"); "sem dúvida",
# "não sei" ou uma recusa de outra coisa ("evite hotéis caros") não negam o pedido.
_NEGADO_COM_ENFASE = re.compile(  # P4: "não quero DE JEITO NENHUM um hotel em Roma": a ênfase afasta a negação do pedido
    r"\b(?:nao|nunca|jamais)\b(?:\s+\w+){0,2}?\s+(?:de jeito nenhum|de forma alguma|de modo algum|em hipotese alguma)(?:\s+\w+){0,2}\s*$"
)
_NEGADO = re.compile(r"\b(?:nao|nem|sem(?!\s+duvida)|nunca|jamais|evit\w*|dispenso|descarto|longe de)\b(?:\s+(?!duvida\b)\w+){0,2}\s*$")
# Pedido de hospedagem (ou de ficar) numa oração: serve para reconhecer o pedido misto ("… mas aqui quero um hotel no Leblon").
_PEDE_HOSPEDAGEM = re.compile(rf"\b{_ONDE_FICAR}\b")
_ORACOES = re.compile(r"[.;!?,]|\b(?:mas|porem|so que|entretanto)\b")


def _clausula_do_achado(texto: str, inicio: int) -> str:
    """A oração (entre . ; ! ?) que contém a posição."""

    fim_anterior = max((m.end() for m in re.finditer(r"[.;!?]", texto[:inicio])), default=0)
    seguinte = re.search(r"[.;!?]", texto[inicio:])
    return texto[fim_anterior : inicio + seguinte.start() if seguinte else len(texto)]


def _oracoes(texto: str) -> list[str]:
    return [o.strip() for o in _ORACOES.split(texto) if o and o.strip()]


def _negado(prefixo: str) -> bool:
    return bool(_NEGADO.search(prefixo) or _NEGADO_COM_ENFASE.search(prefixo))


def _pede_hospedagem(oracao: str) -> bool:
    """A oração PEDE hospedagem: tem palavra de hotel/ficar que não está negada ("evite hotéis caros" não pede)."""

    return any(not _negado(oracao[: m.start()]) for m in _PEDE_HOSPEDAGEM.finditer(oracao))


def hospedagem_fora_da_viagem(contexto: ContextoDaViagem, mensagem: str | None) -> str | None:
    """Cidade distante (lista fechada) que é o LUGAR do hotel ou aeroporto pedido ("hotel em Roma", "aeroporto de Lisboa").

    Mais restrita que `destino_inviavel_citado` (que olha verbo de deslocamento). Não conta: nome de lugar ("Hotel Roma
    Plaza"), número ("Paris 6"), cidade de origem ("vindo de Paris", "sai de Lisboa"), comparação ("no estilo de Paris"),
    lembrança ("fiquei em Paris ano passado"), recusa ("não quero hotel em Roma") nem pedido MISTO (outra oração pede
    hospedagem num lugar da viagem: "vou ficar em Roma depois, mas aqui quero um hotel no Leblon"). Sem chamada externa.
    """

    if not mensagem or contexto.proposta is None:
        return None
    # Orações da mensagem ORIGINAL (a vírgula e o "mas" separam pedidos); cada uma é normalizada à parte.
    # Q5: ênfase entre vírgulas ("Não quero, de forma alguma, hotel em Paris") faz parte da mesma oração.
    mensagem = re.sub(r",\s*(de jeito nenhum|de forma alguma|de modo algum|em hip[oó]tese alguma)\s*,", r" \1 ", mensagem, flags=re.IGNORECASE)
    originais = [o for o in re.split(r"[.;!?,]|\b(?:mas|porém|porem|só que|so que|entretanto)\b", mensagem, flags=re.IGNORECASE) if o and o.strip()]
    oracoes = [(o, _palavras(o)) for o in originais if _palavras(o)]
    for normal, nome in sorted({**_CIDADES, **_CIDADES_DE_HOSPEDAGEM}.items(), key=lambda par: -len(par[0])):
        if _da_viagem(contexto, normal, nome, com_partida=False):
            continue
        cidade = re.escape(normal)
        modelos = (
            rf"\b{_ONDE_FICAR}\b[^.;!?]{{0,40}}?\b(?:em|no|na)\s+{_ARTIGO}{cidade}\b",
            rf"\b{_ONDE_AEROPORTO}\s+{_ARTIGO}{cidade}\b",
        )
        for original, oracao in oracoes:
            for inicio in (m.start() for m in re.finditer(rf"\b(?:{_ONDE_FICAR}|aeroporto)\b", oracao)):
                resto = oracao[inicio:]
                for modelo in modelos:
                    achado = re.match(modelo, resto)
                    if achado is None:
                        continue
                    if _NAO_E_O_LUGAR.search(oracao) or _negado(oracao[:inicio]):
                        continue
                    if _seguido_de_nome_ou_numero(original, normal, achado.end() + inicio, oracao):
                        continue
                    # Pedido misto: outra oração pede hospedagem sem citar cidade distante → a pesquisa dela não pode ser barrada.
                    outras = [o for _orig, o in oracoes if o != oracao and _pede_hospedagem(o) and not re.search(rf"\b{cidade}\b", o)]
                    if outras:
                        continue
                    return nome
    return None


# Municípios vizinhos conhecidos (lista fechada, normalizada): metrópoles onde o município costuma ser pedido para hotel/aeroporto.
# Sem chamada paga não há forma confiável de saber se "Leblon"/"Santa Teresa"/"Copacabana Palace" é bairro, município ou hotel: o que
# não está aqui NÃO é tratado como município (o modelo decide; bairro e nome de hotel seguem a cidade do roteiro).
_MUNICIPIOS_VIZINHOS = frozenset(
    {
        "niteroi", "sao goncalo", "itaborai", "marica", "duque de caxias", "nova iguacu", "sao joao de meriti", "belford roxo",
        "mesquita", "nilopolis", "queimados", "itaguai", "seropedica", "magé", "mage", "petropolis", "teresopolis",
        "guarulhos", "osasco", "barueri", "santo andre", "sao bernardo do campo", "sao caetano do sul", "diadema", "maua", "taboao da serra",
        "cotia", "carapicuiba", "jundiai", "campinas", "santos", "sao vicente", "guaruja",
        "lauro de freitas", "camacari", "simoes filho", "candeias", "dias d avila",
        "olinda", "jaboatao dos guararapes", "paulista", "camaragibe", "sao lourenco da mata",
        "contagem", "betim", "nova lima", "sabara", "ribeirao das neves", "santa luzia",
        "canoas", "sao leopoldo", "novo hamburgo", "gravatai", "viamao", "cachoeirinha",
        "sao jose dos pinhais", "colombo", "pinhais", "araucaria", "fazenda rio grande",
        "sao jose", "palhoca", "biguacu", "aguas de lindoia", "caucaia", "maracanau",
    }
)


def municipio_conhecido(cidade: str) -> bool:
    return _palavras(cidade) in _MUNICIPIOS_VIZINHOS


# Município vizinho pedido para ficar ("hotel em Niterói"): nome próprio depois de "em/no/na". Só palavras de hospedagem
# (nunca "ficar": "ficar mais tempo no Museu", "ficar no Jardim Botânico até as 16h" são atividade) e "aeroporto em".
_MUNICIPIO = r"([A-ZÀ-Ý][\wà-ÿ'’-]*(?:\s+(?:d[aeo]s?\s+)?[A-ZÀ-Ý][\wà-ÿ'’-]*){0,3})"
_PEDIDO_COM_MUNICIPIO = re.compile(
    r"\b(?:hotel|hoteis|hotéis|hospedagem|pousada|hostel|hospedar|hospedo|aeroporto)\b[^.;!?]{0,40}?\b(?:em|no|na)\s+" + _MUNICIPIO,
    re.IGNORECASE,
)


def municipio_vizinho_pedido(contexto: ContextoDaViagem, mensagem: str | None) -> str | None:
    """Município vizinho CONHECIDO (lista fechada), fora do roteiro, que a pessoa pede para a hospedagem/aeroporto.

    Ex.: "Quero ficar num hotel em Niterói" → "Niterói". Bairro ("Leblon", "Santa Teresa"), nome de hotel ("Copacabana
    Palace") e lugar de atividade não estão na lista e nunca são tratados como município. Sem chamada externa.
    """

    if not mensagem or contexto.proposta is None:
        return None
    for achado in _PEDIDO_COM_MUNICIPIO.finditer(mensagem):
        if _NAO_E_O_LUGAR.search(_palavras(_clausula_do_achado(mensagem, achado.start()))):
            continue
        palavras = achado.group(1).split()
        for tamanho in range(len(palavras), 0, -1):  # "Niterói à" → "Niterói"
            nome = " ".join(palavras[:tamanho])
            if not nome[:1].isupper() or not municipio_conhecido(nome):
                continue
            if cidade_da_viagem(contexto, nome):
                return None
            return nome
    return None


def dica_de_municipio_vizinho(municipio: str) -> dict[str, object]:
    """Dica do turno: município vizinho (≤ 100 km) é aceito para hotel/aeroporto; a pesquisa vai nele, não na cidade do roteiro."""

    return {
        "municipio_pedido_para_hospedagem": municipio,
        "orientacao": (
            f"A pessoa pediu hospedagem ou aeroporto em {municipio}, fora das cidades do roteiro. Município vizinho (até 100 km "
            f"das paradas) É aceito para hotel e aeroporto: chame pesquisar_lugares com categoria=hospedagem (ou aeroporto) "
            f"e cidade='{municipio}'; o servidor confere a distância dos resultados. NÃO troque {municipio} pela cidade do "
            "roteiro e NÃO diga que ele não faz parte da viagem antes de pesquisar."
        ),
    }


def cidade_distante_conhecida(cidade: str) -> bool:
    """A cidade está na lista fechada de destinos distantes (Roma, Paris, Nova York…): nunca é município vizinho."""

    return _palavras(cidade) in _CIDADES or _palavras(cidade) in _CIDADES_DE_HOSPEDAGEM


# D18: pedido de ÁREA ("um hotel no Leblon", "trocar o hotel por um em Santa Teresa", "hotel em Copacabana") × hotel ESPECÍFICO
# ("ficar no Copacabana Palace", "trocar para o Hotel Fasano em Ipanema"). Só área tem o lugar logo depois da preposição, com no
# máximo o artigo indefinido e a palavra de hospedagem antes dela.
_PALAVRA_DE_HOSPEDAGEM = r"(?:hotel|hoteis|pousada|pousadas|hospedagem|hostel|hostels)"
_INDEFINIDO = r"(?:um|uma|algum|alguma|outro|outra)"
# Qualificadores que podem vir entre a palavra de hospedagem e a preposição: "um hotel BOM no Leblon", "um hotel barato e legal em…".
_QUALIFICADOR = (
    r"(?:bom|boa|bons|otimo|otima|barato|barata|baratos|legal|confortavel|simples|luxuoso|luxuosa|bonito|bonita|charmoso|"
    r"charmosa|tranquilo|tranquila|familiar|moderno|moderna|economico|economica|decente|novo|nova|bem avaliado|bem avaliada|"
    r"de luxo|de praia|com \w+|e|ou|mais|pet friendly|quatro estrelas|cinco estrelas)"
)
_PEDIDO_DE_AREA = re.compile(
    rf"\b(?:{_INDEFINIDO}|{_PALAVRA_DE_HOSPEDAGEM})\s+(?:(?:{_PALAVRA_DE_HOSPEDAGEM}|{_QUALIFICADOR})\s+){{0,4}}?"
    r"(?:em|no|na|nos|nas|perto d[aeo]s?|proximo d[aeo]s?|na regiao d[aeo]s?)\s+((?:\w+(?:\s+|$)){1,4})"
)


def area_pedida(mensagem: str | None) -> frozenset[str] | None:
    """Palavras (normalizadas) da ÁREA pedida para a hospedagem, ou None se a mensagem não pede uma área."""

    achado = _PEDIDO_DE_AREA.search(_palavras(mensagem or ""))
    if achado is None:
        return None
    return frozenset(palavra for palavra in achado.group(1).split() if palavra not in {"de", "da", "do", "dos", "das", "e", "a", "o", "ou", "ate", "no", "na", "nos", "nas", "em", "perto"})
