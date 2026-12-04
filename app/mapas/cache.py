"""Cache em memória, com validade, das resoluções de lugar (T18, BE-A1).

Termos do Google Maps Platform: este cache vive só na memória do processo, por tempo curto (padrão 6 h, o mesmo do
contexto da cidade em `mapas/pontos.py`), apenas para evitar repetir a mesma consulta paga. Nada é gravado em
disco nem em banco por aqui; o que o ViaGen já persiste (`lugares`) segue a regra que já existia. Só entra resultado
**aceito** pela validação (nunca "não achei", que poderia esconder uma falha passada). Validade 0 desliga o cache.
"""

import time
from collections import OrderedDict
from typing import Generic, TypeVar

T = TypeVar("T")

VALIDADE_PADRAO_EM_SEGUNDOS = 6 * 3600
TETO_PADRAO = 2000


class CacheComValidade(Generic[T]):
    def __init__(self, teto: int = TETO_PADRAO, relogio=time.monotonic) -> None:
        self._itens: OrderedDict[object, tuple[float, T]] = OrderedDict()
        self._teto = teto
        self._relogio = relogio

    def obter(self, chave: object) -> T | None:
        guardado = self._itens.get(chave)
        if guardado is None:
            return None
        vence_em, valor = guardado
        if self._relogio() >= vence_em:
            self._itens.pop(chave, None)
            return None
        self._itens.move_to_end(chave)
        return valor

    def guardar(self, chave: object, valor: T, validade_em_segundos: float) -> None:
        if validade_em_segundos <= 0:
            return
        self._itens[chave] = (self._relogio() + validade_em_segundos, valor)
        self._itens.move_to_end(chave)
        while len(self._itens) > self._teto:
            self._itens.popitem(last=False)

    def limpar(self) -> None:
        self._itens.clear()

    def __len__(self) -> int:
        return len(self._itens)


# Resultado de busca de texto já ACEITO para (nome, cidade, país, tipo, cidade do Google) e detalhe por Place ID.
cache_de_buscas: CacheComValidade = CacheComValidade()
cache_de_detalhes: CacheComValidade = CacheComValidade()
cache_de_horarios: CacheComValidade = CacheComValidade()  # BE-10: horário de funcionamento de um Place ID (leitura Enterprise)


# Coordenada (lat, lng) de um ponto escolhido, lida na MESMA chamada de detalhe do horário (campo `location`, sem requisição extra).
cache_de_coordenadas: CacheComValidade = CacheComValidade()


def limpar_caches_de_resolucao() -> None:
    cache_de_buscas.limpar()
    cache_de_detalhes.limpar()
    cache_de_horarios.limpar()
    cache_de_coordenadas.limpar()
