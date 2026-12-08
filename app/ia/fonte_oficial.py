"""Quem é "site oficial" (Tarefa 20). Só o SERVIDOR decide, pelo domínio que o Google Maps informou para o lugar perguntado.

Oficial = fonte da busca web cujo host é o do `websiteUri` do lugar, ou subdomínio dele. Nunca o domínio-pai, nunca um host de
plataforma (rede social, revendedor, construtor de site), nunca o que o modelo ou a página disserem. Sem rede.
"""

import re
from dataclasses import replace
from urllib.parse import urlsplit

from app.ia.verificacao import _LIGACAO, _TIPOS_GENERICOS, _tokens_normais

# Lista FECHADA: nunca são "o site oficial", nem quando o próprio `websiteUri` do lugar está neles.
COMPARTILHADOS = (
    # redes sociais, páginas de links e construtores de site
    "facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "tiktok.com", "linkedin.com", "wa.me",
    "linktr.ee", "linktree.com", "business.site", "wixsite.com", "wix.com", "wordpress.com", "blogspot.com", "weebly.com",
    "squarespace.com", "godaddysites.com", "bit.ly", "wikipedia.org",
    # Google (os `google.<país>` caem em `_FAMILIAS`)
    "goo.gl", "g.page", "g.co",
)
# Agregadores e revendedores em QUALQUER país (`tripadvisor.it`, `google.com.br`, `sites.google.com`).
_FAMILIAS = re.compile(
    r"(?:^|\.)(?:google|tripadvisor|getyourguide|viator|tiqets|klook|musement|headout|civitatis|booking|expedia|airbnb"
    r"|ticketmaster|hellotickets)\.(?:[a-z]{2,3})(?:\.[a-z]{2})?$"
)
# Portais de governo inteiros: o `websiteUri` neles não torna oficial um subdomínio qualquer (só o mesmo host).
_SO_O_PROPRIO_HOST = frozenset({"gov.br", "gov.it", "gov.uk", "gov.pt", "gouv.fr", "gob.es", "gob.mx", "gob.ar"})


def host(url: str | None) -> str:
    """Host em minúsculas e em ASCII (punycode), sem porta, sem ponto final e sem UM `www.` inicial."""

    try:
        nome = (urlsplit(url or "").hostname or "").casefold().rstrip(".")
        nome = nome.encode("idna").decode("ascii")
    except (ValueError, UnicodeError):
        return ""
    return nome.removeprefix("www.")


def _dentro(nome: str, base: str) -> bool:
    """`nome == base` ou subdomínio (`.` + base). Nunca por substring."""

    return nome == base or (base not in _SO_O_PROPRIO_HOST and nome.endswith("." + base))


def compartilhado(nome: str) -> bool:
    return _FAMILIAS.search(nome) is not None or any(nome == d or nome.endswith("." + d) for d in COMPARTILHADOS)


def _palavras(texto: str) -> set[str]:
    return set(re.findall(r"\w+", " ".join(_tokens_normais(texto))))


def candidatos_do_assunto(candidatos, textos: tuple[str, ...], geograficos: frozenset[str]) -> list:
    """Candidatos cujo nome é o ASSUNTO: todas as palavras que identificam o nome estão na consulta ou na pergunta. Tipo
    ("museu", "hotel"), ligação e cidade não identificam ("Hotel Roma" não casa com qualquer pergunta sobre Roma)."""

    ditos = [_palavras(texto) for texto in textos if texto]
    achados = []
    for candidato in candidatos:
        nome = _palavras(candidato.nome) - _TIPOS_GENERICOS - _LIGACAO - geograficos
        if nome and any(nome <= dito for dito in ditos):
            achados.append(candidato)
    return achados


def dominios_do_lugar(candidatos) -> tuple[str, ...]:
    nomes = (host(getattr(candidato, "site", None)) for candidato in candidatos)
    return tuple(dict.fromkeys(nome for nome in nomes if "." in nome and not compartilhado(nome)))


def classificar(fontes, dominios: tuple[str, ...]) -> list:
    """Marca `oficial` (só fonte da web) e põe as oficiais primeiro, sem mudar a ordem entre as demais."""

    marcadas = [
        replace(
            fonte,
            oficial=fonte.origem == "web"
            and not compartilhado(host(fonte.url))
            and any(_dentro(host(fonte.url), d) for d in dominios),
        )
        for fonte in fontes
    ]
    return sorted(marcadas, key=lambda fonte: not fonte.oficial)
