"""Medição de uma geração: requisições ao Google, repetições, cache e tempo por fase (T18, BE-A1).

Só números e códigos: nenhum texto de pessoa, nome de lugar ou identificador entra aqui. A medição vale para o
contexto assíncrono em que foi aberta (`medindo()`); tarefas criadas dentro dele (`asyncio.gather`) herdam o mesmo
objeto. Fora de uma medição, `contar` e `fase` não fazem nada.
"""

import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

# Tipos de requisição contados. `internas` soma as consultas que não gastam a cota da pessoa (viewport, autocomplete).
TIPOS = ("places_texto", "places_detalhe", "places_autocomplete", "places_regiao", "routes")


@dataclass
class MedicaoDeGeracao:
    requisicoes: Counter[str] = field(default_factory=Counter)
    tentativas_repetidas: int = 0
    reaproveitadas_do_cache: int = 0
    chamadas_ia: int = 0
    rodadas_de_recuperacao: int = 0
    retomadas: int = 0
    ancoradas_em_lugar_real: int = 0
    fora_da_lista: int = 0
    recusadas_pelo_disjuntor: int = 0
    segundos: dict[str, float] = field(default_factory=dict)
    inicio: float = field(default_factory=time.monotonic)

    def total_de_requisicoes(self) -> int:
        return sum(self.requisicoes.get(tipo, 0) for tipo in TIPOS)  # `internas` é subconjunto: não soma de novo

    def resumo(self) -> dict[str, object]:
        """Dicionário estável para log e para os testes: contagens e segundos arredondados."""

        return {
            "chamadas_ia": self.chamadas_ia,
            "rodadas_de_recuperacao": self.rodadas_de_recuperacao,
            "retomadas": self.retomadas,
            "ancoradas_em_lugar_real": self.ancoradas_em_lugar_real,
            "fora_da_lista": self.fora_da_lista,
            "recusadas_pelo_disjuntor": self.recusadas_pelo_disjuntor,
            "requisicoes_google": {**{tipo: self.requisicoes.get(tipo, 0) for tipo in TIPOS}, "internas": self.requisicoes.get("internas", 0)},
            "total_de_requisicoes_google": self.total_de_requisicoes(),
            "tentativas_repetidas": self.tentativas_repetidas,
            "reaproveitadas_do_cache": self.reaproveitadas_do_cache,
            "segundos": {nome: round(valor, 2) for nome, valor in self.segundos.items()},
        }


_atual: ContextVar[MedicaoDeGeracao | None] = ContextVar("medicao_da_geracao", default=None)


def medicao_atual() -> MedicaoDeGeracao | None:
    return _atual.get()


@contextmanager
def medindo() -> Iterator[MedicaoDeGeracao]:
    """Abre uma medição para tudo o que rodar dentro do bloco (inclusive tarefas filhas)."""

    medicao = MedicaoDeGeracao()
    marca = _atual.set(medicao)
    try:
        yield medicao
    finally:
        medicao.segundos["total"] = time.monotonic() - medicao.inicio
        _atual.reset(marca)


def contar(tipo: str, quantidade: int = 1) -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.requisicoes[tipo] += quantidade


def contar_repeticao() -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.tentativas_repetidas += 1


def contar_cache() -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.reaproveitadas_do_cache += 1


def contar_chamada_ia() -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.chamadas_ia += 1


@contextmanager
def fase(nome: str) -> Iterator[None]:
    """Soma o tempo do bloco em `segundos[nome]` (fases repetidas acumulam)."""

    medicao = _atual.get()
    inicio = time.monotonic()
    try:
        yield
    finally:
        if medicao is not None:
            medicao.segundos[nome] = medicao.segundos.get(nome, 0.0) + (time.monotonic() - inicio)


def contar_ancoragem(ancoradas: int, fora_da_lista: int) -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.ancoradas_em_lugar_real += ancoradas
        medicao.fora_da_lista += fora_da_lista


def contar_disjuntor() -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.recusadas_pelo_disjuntor += 1


def contar_rodada_de_recuperacao() -> None:
    medicao = _atual.get()
    if medicao is not None:
        medicao.rodadas_de_recuperacao += 1
