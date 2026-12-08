"""Blocos de destino: quais dias são de cada cidade e a qual bloco pertence cada hotel (Tarefa 20). Função pura.

É a ÚNICA regra de "um dia nunca herda o hotel de outra cidade", usada pela leitura do roteiro, pela rota do dia, pela geração,
pelo assistente e pelo preenchimento das hospedagens. Sem banco e sem rede.

Aceita os modelos do banco e os objetos do contexto da IA: do destino lê `ordem_do_destino`, `nome_destino`, `cidade`, `pais` e
`quantidade_de_dias`; do dia, `numero_do_dia` e `paradas`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Sequence

from app.mapas.identificacao import compativel, normalizar

# Paradas que citam uma cidade sem dizer onde a pessoa está no dia ("Chegada a Roma", "Deslocamento até Bruges").
_TIPOS_QUE_NAO_SITUAM = ("chegada", "livre", "deslocamento", "hospedagem")
# Mesma cidade escrita em outro idioma ("Bruxelas" × "Bruxelles", "Amsterdã" × "Amsterdam"); "Bruges" × "Bruxelles" fica abaixo.
_GRAFIA_PROXIMA = 0.8
_VIZINHANCA_EM_KM = 100.0


@dataclass(frozen=True)
class Bloco:
    """Dias consecutivos do mesmo destino. `destino` nulo = não há como saber a cidade."""

    destino: Any
    dias: tuple[int, ...]


@dataclass(frozen=True)
class Blocos:
    blocos: tuple[Bloco, ...]
    # Para o check-in deslocado com a cidade em outro idioma: lugares conhecidos e coordenadas das atividades de cada bloco.
    lugares: Any = None
    pontos: tuple[tuple[tuple[float, float], ...], ...] = ()

    def do_dia(self, numero_do_dia: int) -> int:
        """Índice do bloco do dia (o último, se o número passar do roteiro)."""

        for indice, bloco in enumerate(self.blocos):
            if numero_do_dia <= bloco.dias[-1]:
                return indice
        return max(len(self.blocos) - 1, 0)

    def da_cidade(self, cidade: str | None, pais: str | None = None) -> int | None:
        """1º bloco cujo destino é essa cidade (ou outra grafia dela). Nulo: não é destino (vizinha, destino-país)."""

        for confere in (lambda d: combina(cidade, pais, d), lambda d: _grafia_proxima(cidade, d)):
            for indice, bloco in enumerate(self.blocos):
                if bloco.destino is not None and confere(bloco.destino):
                    return indice
        return None

    def da_hospedagem(self, parada: Any, numero_do_dia: int) -> int:
        """Bloco do dia da parada; exceção do check-in deslocado: no último dia de um bloco, um hotel do bloco SEGUINTE
        pertence a ele. É do seguinte quando a cidade não é a do bloco atual e (a) é a cidade ou outra grafia da cidade do
        seguinte, ou (b) o hotel fica a mais de 100 km das atividades do atual e a até 100 km das do seguinte ("Brussel")."""

        indice = self.do_dia(numero_do_dia)
        if indice + 1 >= len(self.blocos) or numero_do_dia != self.blocos[indice].dias[-1]:
            return indice
        atual, seguinte = self.blocos[indice].destino, self.blocos[indice + 1].destino
        cidade, pais = getattr(parada, "cidade", None), getattr(parada, "pais", None)
        if atual is None or seguinte is None or combina(cidade, pais, atual):
            return indice
        if combina(cidade, pais, seguinte):
            return indice + 1
        if _grafia_proxima(cidade, seguinte) and not _grafia_proxima(cidade, atual):
            return indice + 1
        ponto = _coordenada(parada, self.lugares)
        if ponto is None or indice + 1 >= len(self.pontos) or not self.pontos[indice]:
            return indice
        perto = lambda grupo: any(_km(ponto, outro) <= _VIZINHANCA_EM_KM for outro in grupo)  # noqa: E731
        return indice + 1 if not perto(self.pontos[indice]) and perto(self.pontos[indice + 1]) else indice


def _coordenada(parada: Any, lugares: Any) -> tuple[float, float] | None:
    lugar = getattr(parada, "lugar", None)  # contexto da IA traz o lugar na parada
    if lugar is None and lugares:
        lugar = lugares.get(getattr(parada, "id_lugar", None))
    latitude, longitude = getattr(lugar, "latitude", None), getattr(lugar, "longitude", None)
    return None if latitude is None or longitude is None else (float(latitude), float(longitude))


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def combina(cidade: str | None, pais: str | None, destino: Any) -> bool:
    """A cidade (e o país, quando os dois lados têm) é a do destino?"""

    if destino is None or not cidade:
        return False
    nomes = (getattr(destino, "cidade", None), getattr(destino, "nome_destino", None))
    if not any(compativel(nome, cidade) for nome in nomes):
        return False
    pais_do_destino = getattr(destino, "pais", None)
    return not pais_do_destino or not pais or compativel(pais_do_destino, pais)


def _mesmo_destino(a: Any, b: Any) -> bool:
    if a is b:
        return True
    if a is None or b is None:
        return False

    def chave(destino: Any) -> tuple[str, str]:
        cidade = getattr(destino, "cidade", None) or getattr(destino, "nome_destino", None)
        return normalizar(cidade), normalizar(getattr(destino, "pais", None))

    return chave(a) == chave(b)


def _situam(paradas: Sequence[Any]) -> list[Any]:
    """Paradas que dizem onde a pessoa está, da última para a primeira."""

    return [
        parada
        for parada in sorted(paradas, key=lambda item: item.ordem_no_dia, reverse=True)
        if getattr(parada, "tipo_da_parada", None) not in _TIPOS_QUE_NAO_SITUAM
    ]


def _grafia_proxima(cidade: str | None, destino: Any) -> bool:
    nome = normalizar(getattr(destino, "cidade", None) or getattr(destino, "nome_destino", None))
    return bool(cidade) and SequenceMatcher(None, normalizar(cidade), nome).ratio() >= _GRAFIA_PROXIMA


def _destino_pelas_paradas(paradas: Sequence[Any], destinos: Sequence[Any]) -> Any:
    """Destino da ÚLTIMA parada do dia que situa a pessoa. Cidade fora dos destinos (bate-volta) não decide."""

    situam = _situam(paradas)
    for confere in (lambda p, d: combina(p.cidade, getattr(p, "pais", None), d), lambda p, d: _grafia_proxima(p.cidade, d)):
        for parada in situam:
            achados = [d for d in destinos if confere(parada, d)]
            if achados and all(_mesmo_destino(achados[0], d) for d in achados):
                return achados[0]
    return None


def _destino_de_outro_pais(paradas: Sequence[Any], anterior: Any, destinos: Sequence[Any]) -> Any:
    """Dia sem cidade reconhecida em OUTRO país que o bloco anterior não é bate-volta: é o próximo destino desse país."""

    pais_anterior = getattr(anterior, "pais", None)
    pais = next((p.pais for p in _situam(paradas) if getattr(p, "pais", None)), None)
    if not pais or not pais_anterior or compativel(pais_anterior, pais):
        return None
    depois = destinos[destinos.index(anterior) + 1 :]
    return next((d for d in depois if getattr(d, "pais", None) and compativel(d.pais, pais)), None)


def calcular_blocos(dias: Sequence[Any], destinos: Sequence[Any], lugares: Any = None) -> Blocos:
    """Blocos do roteiro. Soma de `quantidade_de_dias` igual aos dias do roteiro: vale a ordem cadastrada (não depende do
    nome, então cobre destino gravado como país). Senão, a cidade das paradas. Sem destino identificável: bloco único."""

    ordenados = sorted(dias, key=lambda item: item.numero_do_dia)
    if not ordenados:
        return Blocos(())
    numeros = [dia.numero_do_dia for dia in ordenados]
    em_ordem = sorted(destinos, key=lambda item: (item.ordem_do_destino, str(getattr(item, "id", ""))))
    por_dia: list[Any]
    quantidades = [getattr(d, "quantidade_de_dias", None) for d in em_ordem]
    if em_ordem and all(quantidades) and sum(quantidades) == len(numeros):
        por_dia = [destino for destino, quantidade in zip(em_ordem, quantidades) for _ in range(quantidade)]
    elif len(em_ordem) == 1:
        por_dia = [em_ordem[0]] * len(numeros)
    else:
        por_dia = [_destino_pelas_paradas(dia.paradas, em_ordem) if em_ordem else None for dia in ordenados]
        anterior = next((item for item in por_dia if item is not None), None)
        for posicao, item in enumerate(por_dia):
            if item is None and posicao and anterior is not None:
                item = _destino_de_outro_pais(ordenados[posicao].paradas, anterior, em_ordem)
            anterior = por_dia[posicao] = item if item is not None else anterior
    blocos: list[tuple[Any, list[int]]] = []
    for numero, destino in zip(numeros, por_dia):
        if blocos and _mesmo_destino(blocos[-1][0], destino):
            blocos[-1][1].append(numero)
        else:
            blocos.append((destino, [numero]))
    prontos = tuple(Bloco(destino, tuple(lista)) for destino, lista in blocos)
    pontos = tuple(
        tuple(
            ponto
            for dia in ordenados
            if dia.numero_do_dia in bloco.dias
            for parada in dia.paradas
            if getattr(parada, "tipo_da_parada", None) not in _TIPOS_QUE_NAO_SITUAM
            and (ponto := _coordenada(parada, lugares)) is not None
        )
        for bloco in prontos
    )
    return Blocos(prontos, lugares, pontos)


def blocos_sem_hospedagem(dias: Sequence[Any], blocos: Blocos) -> list[Bloco]:
    """Blocos COM pernoite (começam antes do último dia) e sem nenhuma parada de hospedagem. Sem destino não entra."""

    if not blocos.blocos:
        return []
    com_hotel = {
        blocos.da_hospedagem(parada, dia.numero_do_dia)
        for dia in dias
        for parada in dia.paradas
        if getattr(parada, "tipo_da_parada", None) == "hospedagem"
    }
    ultimo = blocos.blocos[-1].dias[-1]
    return [
        bloco
        for indice, bloco in enumerate(blocos.blocos)
        if indice not in com_hotel and bloco.destino is not None and bloco.dias[0] < ultimo
    ]
