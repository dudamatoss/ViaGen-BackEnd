"""Filtro dos avisos escritos pelo modelo. Não chama modelo nem grava.

Os avisos da geração são lidos pelo viajante. O modelo costuma escrever frases técnicas ("sujeito à validação
do backend", "dependem de confirmação posterior no Google Places") ou deixar fragmentos soltos
("preferências do viajante"). Elas confundem e, às vezes, contradizem o que o sistema já fez (o lugar já foi
confirmado). Este filtro descarta o que cita termo interno ou não é uma frase. Os avisos do SISTEMA (mapa, cota,
tempo, sem local, texto omitido) não passam por aqui.
"""

import logging
import re

_registro = logging.getLogger("viagen.ia")

# Termos que, em qualquer contexto, só aparecem em texto técnico.
_TERMOS_INTERNOS = re.compile(
    r"\b(?:back-?end|front-?end|google\s+places|places\s+api|place\s+id|google\s+maps\s+platform|api|json|openai"
    r"|prompt|schema|endpoint|candidato|banco\s+de\s+dados|modelo\s+de\s+ia|llm)\b",
    re.IGNORECASE,
)
# Palavras comuns que só contam como interno junto de um contexto técnico ("validação do backend", "token da
# API"). Sozinhas são português normal ("faça a validação do ingresso", "token da fila"). G3.
_AMBIGUOS = re.compile(r"\b(?:valida(?:ç|c)(?:ão|ao|ões|oes)|validad[oa]s?|validador|servidor|tokens?)\b", re.IGNORECASE)
_CONTEXTO_TECNICO = re.compile(
    r"\b(?:back-?end|front-?end|api|json|places|google|openai|sistema|endpoint|servidor|banco|dados|modelo|ia)\b",
    re.IGNORECASE,
)
# Frases típicas do modelo que descrevem o processo interno, mesmo sem termo técnico explícito.
_FRASES_DE_PROCESSO = re.compile(
    r"\bsujeit[oa]s?\s+(?:à|a)\s+valida(?:ç|c)(?:ão|ao)\b|\bvalida(?:ç|c)(?:ão|ao)\s+posterior\b"
    r"|\bconfirma(?:ç|c)(?:ão|ao)\s+posterior\b",
    re.IGNORECASE,
)
_PONTUACAO_FINAL = (".", "!", "?", ")", "…")
_MINIMO_DE_PALAVRAS = 2
_MINIMO_SEM_PONTUACAO = 4


def _tecnico(texto: str) -> bool:
    if _TERMOS_INTERNOS.search(texto) or _FRASES_DE_PROCESSO.search(texto):
        return True
    # "validação", "servidor", "token": só caem em contexto técnico (junto de backend, API, JSON, Places...)
    ambiguos = list(_AMBIGUOS.finditer(texto))
    if not ambiguos:
        return False
    resto = _AMBIGUOS.sub(" ", texto)
    return bool(_CONTEXTO_TECNICO.search(resto))


def aviso_util_ao_viajante(texto: str) -> bool:
    """Frase completa, sem termo interno do sistema.

    Frase curta que termina em pontuação passa ("Mini Mundo não coube."). Cai só o fragmento solto: sem
    pontuação final e com menos de 4 palavras ("preferências do viajante"), ou de uma palavra só.
    """

    limpo = " ".join(texto.split())
    if not limpo or _tecnico(limpo):
        return False
    palavras = limpo.split(" ")
    if len(palavras) < _MINIMO_DE_PALAVRAS:
        return False
    if not limpo.endswith(_PONTUACAO_FINAL) and len(palavras) < _MINIMO_SEM_PONTUACAO:
        return False
    return True


def filtrar_avisos_do_modelo(avisos: list[str]) -> list[str]:
    """Mantém só o que serve ao viajante, sem repetição. Registra quantos saíram (sem o texto)."""

    mantidos: list[str] = []
    vistos: set[str] = set()
    for aviso in avisos:
        limpo = " ".join(aviso.split())
        chave = limpo.casefold()
        if chave in vistos:
            continue
        vistos.add(chave)
        if aviso_util_ao_viajante(limpo):
            mantidos.append(limpo)
    if len(mantidos) != len(avisos):
        _registro.info("avisos do modelo filtrados total=%s mantidos=%s", len(avisos), len(mantidos))
    return mantidos
