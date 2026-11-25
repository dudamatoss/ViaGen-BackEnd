"""Regras de lugar da viagem: cidade, país e vizinhança dos lugares do roteiro.

Fonte única usada pela validação do plano (assistente) e pela execução confirmada. Está em `servicos` (e não em
`ia`) para a execução não depender do pacote `ia`. Só leitura sobre o contexto da viagem: não grava.
"""

import math
import unicodedata

from app.mapas.identificacao import compativel as _compativel  # regra única de nome/cidade
from app.servicos.contexto_da_viagem import ContextoDaViagem, DestinoDoContexto


def _nomes_do_destino(destino: DestinoDoContexto) -> set[str]:
    nomes = {_normalizar(destino.nome_destino)}
    if destino.cidade:
        nomes.add(_normalizar(destino.cidade))
    if destino.lugar is not None and destino.lugar.cidade:
        nomes.add(_normalizar(destino.lugar.cidade))
    for ponto in destino.pontos:
        if ponto.cidade:
            nomes.add(_normalizar(ponto.cidade))
    nomes.discard("")
    return nomes


def _cidades_permitidas(contexto: ContextoDaViagem, *, com_partida: bool = True) -> set[str]:
    nomes = {_normalizar(contexto.viagem.local_de_partida)} if com_partida else set()
    partida = contexto.viagem.lugar_de_partida
    if partida is not None and com_partida:
        if partida.cidade:
            nomes.add(_normalizar(partida.cidade))
        nomes.add(_normalizar(partida.nome_do_lugar))
    for destino in contexto.destinos:
        nomes.update(_nomes_do_destino(destino))
    nomes.discard("")
    return nomes


LIMITE_DE_VIZINHANCA_EM_KM = 100.0  # D12 (Tarefa 11)


def graus_em_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distância em linha reta (haversine). Cálculo local: nenhuma chamada externa."""

    raio = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * raio * math.asin(min(1.0, math.sqrt(h)))


def pontos_localizados(dia) -> list[tuple[float, float]]:
    """Coordenadas gravadas das paradas com estabelecimento do dia (chegada, livre e deslocamento não contam)."""

    pontos = []
    for parada in dia.paradas:
        lugar = parada.lugar
        if parada.tipo_da_parada in ("chegada", "livre", "deslocamento") or lugar is None:
            continue
        if lugar.latitude is not None and lugar.longitude is not None:
            pontos.append((float(lugar.latitude), float(lugar.longitude)))
    return pontos


def distancia_minima_km(contexto: ContextoDaViagem, latitude, longitude, dia=None) -> float | None:
    """Menor distância em linha reta às paradas localizadas do dia (ou, sem elas, de toda a viagem). Sem pontos: None."""

    if latitude is None or longitude is None or contexto.proposta is None:
        return None
    pontos = pontos_localizados(dia) if dia is not None else []
    if not pontos:
        pontos = [p for d in contexto.proposta.dias for p in pontos_localizados(d)]
    if not pontos:
        return None
    lat, lon = float(latitude), float(longitude)
    return min(graus_em_km(lat, lon, plat, plon) for plat, plon in pontos)


_ALIAS_DE_PAIS = {
    "brazil": "BR", "united states": "US", "united states of america": "US", "usa": "US", "eua": "US", "estados unidos": "US",
    "spain": "ES", "italy": "IT", "france": "FR", "germany": "DE", "united kingdom": "GB", "uk": "GB", "inglaterra": "GB",
    "reino unido": "GB", "uruguay": "UY", "paraguay": "PY", "mexico": "MX", "japan": "JP", "netherlands": "NL",
    "holanda": "NL", "switzerland": "CH", "greece": "GR", "ireland": "IE", "canada": "CA", "peru": "PE", "chile": "CL",
    "colombia": "CO", "bolivia": "BO", "ecuador": "EC", "venezuela": "VE", "el salvador": "SV", "argentina": "AR",
    "portugal": "PT", "austria": "AT", "belgium": "BE", "denmark": "DK", "sweden": "SE", "norway": "NO", "poland": "PL",
    "czechia": "CZ", "czech republic": "CZ", "turkey": "TR", "china": "CN", "india": "IN", "south africa": "ZA",
    "egypt": "EG", "morocco": "MA", "australia": "AU", "new zealand": "NZ", "south korea": "KR", "thailand": "TH",
}
_PAISES_POR_NOME: dict[str, str] | None = None


def pais_canonico(nome: str | None, sigla: str | None = None) -> str:
    """Chave do país para comparar: a sigla ISO quando há; senão o nome (pt, inglês comum, sem acento/maiúscula).

    "Brazil", "Brasil" e "BRASIL" dão a mesma chave ("BR"); nome desconhecido fica como o texto normalizado.
    """

    global _PAISES_POR_NOME
    if sigla and len(sigla.strip()) == 2:
        return sigla.strip().upper()
    normal = _normalizar(nome or "")
    if not normal:
        return ""
    if _PAISES_POR_NOME is None:
        from app.localidades.catalogo_de_paises import CATALOGO_DE_PAISES

        _PAISES_POR_NOME = {_normalizar(pt): codigo for codigo, pt in CATALOGO_DE_PAISES}
    return _PAISES_POR_NOME.get(normal) or _ALIAS_DE_PAIS.get(normal) or normal


def paises_da_viagem(contexto: ContextoDaViagem) -> set[str]:
    """Países (chave canônica) dos destinos, da partida e das paradas gravadas."""

    chaves: set[str] = set()
    for destino in contexto.destinos:
        chaves.add(pais_canonico(destino.pais, destino.sigla_do_pais))
    partida = contexto.viagem.lugar_de_partida
    if partida is not None:
        chaves.add(pais_canonico(partida.pais, partida.sigla_do_pais))
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                chaves.add(pais_canonico(parada.pais, parada.lugar.sigla_do_pais if parada.lugar is not None else None))
    chaves.discard("")
    return chaves


def lugar_homonimo_distante(
    contexto: ContextoDaViagem, pais: str | None, latitude, longitude, sigla: str | None = None
) -> bool:
    """R3-M2/D12: lugar verificado a mais de 100 km de toda parada localizada E em país que a viagem não tem.

    É o homônimo ("Salvador" de El Salvador, "Valencia" da Venezuela): o nome da cidade bate, a coordenada não.
    O país é comparado pela chave canônica (sigla ISO ou nome normalizado), então "Brazil" e "Brasil" são o mesmo.
    Sem país, sem coordenada ou sem parada localizada para medir, não há como afirmar: devolve False.
    """

    chave = pais_canonico(pais, sigla)
    if not chave:
        return False
    km = distancia_minima_km(contexto, latitude, longitude)
    if km is None or km <= LIMITE_DE_VIZINHANCA_EM_KM:
        return False
    paises = paises_da_viagem(contexto)
    return bool(paises) and chave not in paises


def lugar_verificado_aceito(
    contexto: ContextoDaViagem, cidade: str | None, pais: str | None, latitude, longitude, sigla: str | None = None,
    *, com_partida: bool = True,
) -> bool:
    """D12/D14/R3-M2: regra única do plano e da execução para lugar de candidato verificado.

    Vale a cidade do Google (nunca a declarada pelo modelo) se for da viagem e o lugar não for um homônimo distante;
    senão, o lugar a até 100 km das paradas da viagem.

    Q3: para hotel e aeroporto (`com_partida=False`) a cidade de PARTIDA não conta: só os destinos e os 100 km (hotel na cidade de
    onde a pessoa sai viraria a origem dos dias no destino).
    """

    if cidade and cidade_da_viagem(contexto, cidade, com_partida=com_partida):
        return not lugar_homonimo_distante(contexto, pais, latitude, longitude, sigla)
    return lugar_proximo_da_viagem(contexto, latitude, longitude)


def lugar_proximo_da_viagem(contexto: ContextoDaViagem, latitude, longitude) -> bool:
    """D12: lugar verificado, com coordenada, a até 100 km das paradas localizadas da viagem (município vizinho)."""

    km = distancia_minima_km(contexto, latitude, longitude)
    return km is not None and km <= LIMITE_DE_VIZINHANCA_EM_KM


def cidade_da_viagem(contexto: ContextoDaViagem, cidade: str, *, com_partida: bool = True) -> bool:
    """A cidade pertence à viagem. Regra única do plano do assistente e da execução confirmada."""

    alvo = _normalizar(cidade)
    return any(_compativel(alvo, permitida) for permitida in _cidades_permitidas(contexto, com_partida=com_partida))


def _normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(letra for letra in decomposto if not unicodedata.combining(letra))
    return " ".join(sem_acento.casefold().split())
