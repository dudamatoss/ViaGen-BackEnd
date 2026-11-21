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

from app.ia.contexto import ContextoDaViagem
from app.ia.validacao import _normalizar, cidade_da_viagem, pais_canonico, paises_da_viagem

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


def _da_viagem(contexto: ContextoDaViagem, normal: str, nome: str) -> bool:
    """A cidade citada já é da viagem: destino, partida, cidade de alguma parada ou o país dela."""

    if cidade_da_viagem(contexto, nome):
        return True
    for destino in contexto.destinos:
        if normal in {_palavras(destino.nome_destino), _palavras(destino.cidade or "")}:
            return True
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            if any(_palavras(p.cidade or "") == normal for p in dia.paradas):
                return True
    return normal in _palavras(contexto.viagem.local_de_partida or "")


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
