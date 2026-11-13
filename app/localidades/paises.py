"""Pesquisa local de países. Não chama o Google e não grava o banco."""

import unicodedata

from app.esquemas.localidade import PaisSaida
from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES

LIMITE_DE_PAISES = 10
_SIGLAS = frozenset(sigla for sigla, _nome in CATALOGO_DE_PAISES)


def sigla_conhecida(sigla: str) -> bool:
    """Confere o alpha-2 depois de normalizar maiúsculas."""

    return sigla.strip().upper() in _SIGLAS


def pesquisar_paises(termo: str) -> list[PaisSaida]:
    """Devolve até dez países cujo nome contém o termo, sem repetir a sigla."""

    consulta = _dobrar(termo)
    if not consulta:
        return []
    inicio: list[tuple[str, str, str]] = []
    contem: list[tuple[str, str, str]] = []
    for sigla, nome in CATALOGO_DE_PAISES:
        dobrado = _dobrar(nome)
        if dobrado.startswith(consulta) or sigla.casefold() == consulta:
            inicio.append((dobrado, sigla, nome))
        elif consulta in dobrado:
            contem.append((dobrado, sigla, nome))
    inicio.sort()
    contem.sort()
    saida: list[PaisSaida] = []
    vistas: set[str] = set()
    for _dobrado, sigla, nome in inicio + contem:
        if sigla in vistas:
            continue
        vistas.add(sigla)
        saida.append(PaisSaida(nome=nome, sigla=sigla))
        if len(saida) == LIMITE_DE_PAISES:
            break
    return saida


def _dobrar(texto: str) -> str:
    normalizado = unicodedata.normalize("NFD", texto.strip().casefold())
    return "".join(
        caractere for caractere in normalizado if unicodedata.category(caractere) != "Mn"
    )
