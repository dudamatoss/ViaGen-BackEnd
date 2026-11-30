"""Hospedagem do dia e pontos de início e fim de cada dia (Tarefa 12, regra R2; substituída pela D2 da Tarefa 16).
Função pura: sem rede, sem banco.

A hospedagem é uma parada `tipo_da_parada='hospedagem'` (normalmente só no 1º dia de cada hotel). Ela vale por faixa de dias.
Regra D2: o hotel é a origem E o destino da rota de TODOS os dias (inclusive o dia 1 e o último). Dia 1: hotel do dia 1;
último dia: hotel da véspera; troca de hotel no dia d: sai do antigo e termina no novo. Aeroporto, check-in e check-out
não são pontas da rota diária. A parada de hospedagem nunca é waypoint intermediário.

Ponto sem coordenada nunca vira origem nem destino: o dia degrada para a primeira/última atividade, sem inventar local.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from app.esquemas.parada import TIPOS_SEM_LUGAR

# Antecedência padrão do voo de saída (decisão R2). Vale quando a pessoa não disse outra.
ANTECEDENCIA_PADRAO_EM_MINUTOS = 180

ORIGEM_SUGERIDA = "sugerida"
ORIGEM_INFORMADA = "informada"

TIPO_HOSPEDAGEM = "hospedagem"
TIPO_AEROPORTO_DE_CHEGADA = "aeroporto_de_chegada"
TIPO_AEROPORTO_DE_SAIDA = "aeroporto_de_saida"
TIPO_ATIVIDADE = "atividade"


@dataclass(frozen=True)
class PontoDoPlano:
    """Um ponto do dia com coordenada. `id_lugar` é o lugar de `lugares` (hospedagem ou aeroporto)."""

    tipo: str
    nome: str
    endereco: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    id_google: str | None
    id_da_parada: uuid.UUID | None = None
    numero_do_dia_da_parada: int | None = None
    id_lugar: uuid.UUID | None = None


@dataclass(frozen=True)
class HospedagemDoPlano:
    parada: Any
    lugar: Any
    numero_do_dia: int
    origem: str
    ponto: PontoDoPlano

    @property
    def e_sugestao(self) -> bool:
        return self.origem != ORIGEM_INFORMADA


@dataclass(frozen=True)
class PlanoDoDia:
    numero_do_dia: int
    hospedagem: HospedagemDoPlano | None
    origem: PontoDoPlano | None
    destino: PontoDoPlano | None
    inicio_motivo: str | None
    fim_motivo: str | None
    # Trechos extras: o ponto de fora (hospedagem ou aeroporto) e a parada do dia a que se liga.
    ida: PontoDoPlano | None = None
    retorno: PontoDoPlano | None = None
    primeira: Any = None
    ultima: Any = None
    ponto_da_primeira: PontoDoPlano | None = None
    ponto_da_ultima: PontoDoPlano | None = None
    # D12: o hotel da faixa existe mas fica a mais de 100 km das paradas do dia (outra cidade): o dia fica sem hospedagem.
    hospedagem_distante: bool = False

    @property
    def trechos_extras(self) -> list[str]:
        previstos = []
        if self.ida is not None:
            previstos.append("ida")
        if self.retorno is not None:
            previstos.append("retorno")
        return previstos


@dataclass(frozen=True)
class DiaDoPlano:
    """Dia da proposta para o planejamento: número e paradas (qualquer ordem)."""

    numero_do_dia: int
    paradas: Sequence[Any]


def origem_efetiva(parada: Any) -> str:
    """`sugerida` ou `informada`. Nulo ou valor desconhecido vale sugerida (dados anteriores à Tarefa 12)."""

    return ORIGEM_INFORMADA if getattr(parada, "origem_da_hospedagem", None) == ORIGEM_INFORMADA else ORIGEM_SUGERIDA


def antecedencia_efetiva(viagem: Any) -> tuple[int, bool]:
    """(minutos, é_o_padrão) da antecedência do voo de saída."""

    valor = getattr(viagem, "antecedencia_da_saida_em_minutos", None)
    if valor is None:
        return ANTECEDENCIA_PADRAO_EM_MINUTOS, True
    return int(valor), False


def coordenada_valida(lugar: Any) -> bool:
    if lugar is None:
        return False
    latitude, longitude = getattr(lugar, "latitude", None), getattr(lugar, "longitude", None)
    return (
        latitude is not None
        and longitude is not None
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    )


def _ordenadas(paradas: Sequence[Any]) -> list[Any]:
    return sorted(paradas, key=lambda parada: (parada.ordem_no_dia, str(parada.id)))


def _localizada(parada: Any, lugares: dict[uuid.UUID, Any]) -> bool:
    if parada.tipo_da_parada in TIPOS_SEM_LUGAR or parada.id_lugar is None:
        return False
    return coordenada_valida(lugares.get(parada.id_lugar))


def _ponto_de_parada(parada: Any, lugar: Any, tipo: str, numero_do_dia: int | None = None) -> PontoDoPlano:
    return PontoDoPlano(
        tipo=tipo,
        nome=parada.nome_da_parada,
        endereco=getattr(lugar, "endereco_completo", None) if lugar is not None else None,
        latitude=getattr(lugar, "latitude", None) if lugar is not None else None,
        longitude=getattr(lugar, "longitude", None) if lugar is not None else None,
        id_google=getattr(lugar, "id_google", None) if lugar is not None else None,
        id_da_parada=parada.id,
        numero_do_dia_da_parada=numero_do_dia,
        id_lugar=parada.id_lugar,
    )


def ponto_de_aeroporto(lugar: Any, tipo: str) -> PontoDoPlano | None:
    """Ponto do aeroporto. Sem coordenada válida não é ponto (nunca inventa local)."""

    if not coordenada_valida(lugar):
        return None
    return PontoDoPlano(
        tipo=tipo,
        nome=lugar.nome_do_lugar,
        endereco=lugar.endereco_completo,
        latitude=lugar.latitude,
        longitude=lugar.longitude,
        id_google=lugar.id_google,
        id_lugar=lugar.id,
    )


def hospedagens_localizadas(
    dias: Sequence[DiaDoPlano],
    lugares: dict[uuid.UUID, Any],
) -> list[HospedagemDoPlano]:
    """Paradas de hospedagem com coordenada, na ordem do roteiro."""

    achadas: list[HospedagemDoPlano] = []
    for dia in sorted(dias, key=lambda item: item.numero_do_dia):
        for parada in _ordenadas(dia.paradas):
            if parada.tipo_da_parada != TIPO_HOSPEDAGEM or not _localizada(parada, lugares):
                continue
            lugar = lugares[parada.id_lugar]
            achadas.append(
                HospedagemDoPlano(
                    parada=parada,
                    lugar=lugar,
                    numero_do_dia=dia.numero_do_dia,
                    origem=origem_efetiva(parada),
                    ponto=_ponto_de_parada(parada, lugar, TIPO_HOSPEDAGEM, dia.numero_do_dia),
                )
            )
    return achadas


def planejar_dias(
    dias: Sequence[DiaDoPlano],
    lugares: dict[uuid.UUID, Any],
    aeroporto_de_chegada: Any = None,
    aeroporto_de_saida: Any = None,
) -> dict[int, PlanoDoDia]:
    """Plano de cada dia (chave: `numero_do_dia`). Regra D2 (Tarefa 16): hotel nas duas pontas, em TODOS os dias.

    O hotel vale por FAIXA de dias (D9): do dia da parada de hospedagem até a véspera de OUTRO hotel. Para o dia d:

    - origem = hotel da noite d-1 (no dia 1, o hotel do próprio dia 1);
    - destino = hotel da noite d (no último dia não há pernoite: o hotel da noite d-1).

    Hotel único: Hotel → atividades → Hotel em todos os dias. Troca de hotel no dia d: sai do antigo e termina no novo.
    Aeroporto, check-in e check-out NÃO são pontas da rota diária (`aeroporto_*` ficam só por compatibilidade de
    assinatura). A parada de hospedagem nunca é atividade da rota. Hotel sem coordenada não vira ponta (o dia usa a
    atividade) e hotel a mais de 100 km das paradas do dia (D12) também não.
    """

    ordenados = sorted(dias, key=lambda item: item.numero_do_dia)
    if not ordenados:
        return {}
    todas = _hospedagens(ordenados, lugares)
    ultimo_dia = ordenados[-1].numero_do_dia
    ponto_do_aeroporto_de_saida = ponto_de_aeroporto(aeroporto_de_saida, TIPO_AEROPORTO_DE_SAIDA)
    planos: dict[int, PlanoDoDia] = {}
    for posicao, dia in enumerate(ordenados):
        numero = dia.numero_do_dia
        paradas = _ordenadas(dia.paradas)
        localizadas = [p for p in paradas if p.tipo_da_parada != TIPO_HOSPEDAGEM and _localizada(p, lugares)]
        da_noite = _hospedagem_do_dia(todas, numero)
        da_vespera = _hospedagem_do_dia(todas, ordenados[posicao - 1].numero_do_dia) if posicao > 0 else da_noite
        # P11: o hotel "do dia" é o que a rota usa. Último dia não tem pernoite: vale o da véspera (o cartão e a rota coincidem).
        hotel_do_dia = (da_vespera or da_noite) if numero == ultimo_dia and posicao > 0 else da_noite
        if not localizadas:
            # Sem atividade localizada não há o que medir: o dia só informa o hotel da faixa (sem origem, destino nem trecho).
            planos[numero] = PlanoDoDia(numero, hotel_do_dia, None, None, None, None)
            continue
        saida_hospedagem = da_vespera
        chegada_hospedagem = hotel_do_dia
        distante = False
        if chegada_hospedagem is not None and not _perto_do_hotel(chegada_hospedagem, localizadas, lugares):
            chegada_hospedagem, distante = None, True  # D12: o hotel do dia fica em outra cidade
        if saida_hospedagem is not None and not _perto_do_hotel(saida_hospedagem, localizadas, lugares):
            saida_hospedagem = None
        primeira, ultima = localizadas[0], localizadas[-1]
        ponto_primeira = _ponto_de_parada(primeira, lugares.get(primeira.id_lugar), TIPO_ATIVIDADE)
        ponto_ultima = _ponto_de_parada(ultima, lugares.get(ultima.id_lugar), TIPO_ATIVIDADE)
        if saida_hospedagem is not None:
            origem, inicio_motivo, ida = saida_hospedagem.ponto, "sai_da_hospedagem", saida_hospedagem.ponto
        else:
            origem, inicio_motivo, ida = ponto_primeira, "comeca_na_primeira_atividade", None
        if chegada_hospedagem is not None:
            # Dia da troca (o hotel da véspera é outro, ou não há hotel de saída): o dia TERMINA no hotel novo, não "volta" a ele.
            volta = da_vespera is not None and chave_do_hotel(da_vespera.parada) == chave_do_hotel(chegada_hospedagem.parada)
            destino, fim_motivo, retorno = (
                chegada_hospedagem.ponto, "retorna_a_hospedagem" if volta else "termina_na_hospedagem", chegada_hospedagem.ponto
            )
        else:
            destino, fim_motivo, retorno = ponto_ultima, "termina_na_ultima_atividade_sem_hospedagem", None
        if numero == ultimo_dia and ponto_do_aeroporto_de_saida is not None:
            # P11 (decisão da responsável): último dia COM aeroporto de saída localizado: o aeroporto é o destino final; a origem
            # continua sendo o hotel da véspera. Só este caso muda a D2.
            destino, fim_motivo, retorno = ponto_do_aeroporto_de_saida, "termina_no_aeroporto", ponto_do_aeroporto_de_saida
        planos[numero] = PlanoDoDia(
            numero_do_dia=numero,
            hospedagem=chegada_hospedagem,
            origem=origem,
            destino=destino,
            inicio_motivo=inicio_motivo,
            fim_motivo=fim_motivo,
            ida=ida,
            retorno=retorno,
            primeira=primeira,
            ultima=ultima,
            ponto_da_primeira=ponto_primeira,
            ponto_da_ultima=ponto_ultima,
            hospedagem_distante=distante,
        )
    return planos


def _hospedagens(
    dias: Sequence[DiaDoPlano],
    lugares: dict[uuid.UUID, Any],
) -> list[tuple[int, Any, HospedagemDoPlano | None]]:
    """Toda parada de hospedagem do roteiro (número do dia, parada, hospedagem se localizada), na ordem do roteiro."""

    localizadas = {h.parada.id: h for h in hospedagens_localizadas(dias, lugares)}
    return [
        (dia.numero_do_dia, parada, localizadas.get(parada.id))
        for dia in sorted(dias, key=lambda item: item.numero_do_dia)
        for parada in _ordenadas(dia.paradas)
        if parada.tipo_da_parada == TIPO_HOSPEDAGEM
    ]


LIMITE_DE_VIZINHANCA_EM_KM = 100.0  # o mesmo limite da validação do assistente (D12 da Tarefa 11)


def _distancia_em_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Linha reta (haversine). Cálculo local: nenhuma chamada externa."""

    raio = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * raio * math.asin(min(1.0, math.sqrt(h)))


def _perto_do_hotel(hospedagem: HospedagemDoPlano, localizadas: Sequence[Any], lugares: dict[uuid.UUID, Any]) -> bool:
    latitude, longitude = hospedagem.ponto.latitude, hospedagem.ponto.longitude
    if latitude is None or longitude is None:
        return True
    return any(
        _distancia_em_km(float(latitude), float(longitude), float(lugares[p.id_lugar].latitude), float(lugares[p.id_lugar].longitude))
        <= LIMITE_DE_VIZINHANCA_EM_KM
        for p in localizadas
    )


def chave_do_hotel(parada: Any) -> Any:
    """Identidade do hotel: o lugar (id/place_id) quando tem; sem lugar, o nome. Repetir o mesmo hotel não muda nada."""

    if parada.id_lugar is not None:
        return ("lugar", parada.id_lugar)
    return ("nome", " ".join((parada.nome_da_parada or "").casefold().split()))


def _hospedagem_do_dia(
    todas: Sequence[tuple[int, Any, HospedagemDoPlano | None]],
    numero_do_dia: int,
) -> HospedagemDoPlano | None:
    """A última hospedagem do roteiro em dia ≤ ao dia. Se essa não tem coordenada, o dia não tem hospedagem (nunca o hotel antigo)."""

    vigentes = sorted((item for item in todas if item[0] <= numero_do_dia), key=lambda item: (item[0], item[1].ordem_no_dia))
    if not vigentes:
        return None
    # R1: numa sequência de ocorrências consecutivas do MESMO hotel (roteiro antigo que o repetiu), a faixa começa na
    # PRIMEIRA: a pessoa já dormia nele, então o dia seguinte sai dele mesmo que a repetição esteja no meio ou no fim do dia.
    chave = chave_do_hotel(vigentes[-1][1])
    inicio = len(vigentes) - 1
    while inicio > 0 and chave_do_hotel(vigentes[inicio - 1][1]) == chave:
        inicio -= 1
    return vigentes[inicio][2]


# ---- conversão para os contratos da API --------------------------------------------------------------------------


def ponto_para_esquema(ponto: PontoDoPlano | None):
    from app.esquemas.hospedagem import PontoDoDia

    if ponto is None:
        return None
    return PontoDoDia(
        tipo=ponto.tipo,
        nome=ponto.nome,
        endereco=ponto.endereco,
        latitude=ponto.latitude,
        longitude=ponto.longitude,
        id_google=ponto.id_google,
        id_da_parada=ponto.id_da_parada,
        numero_do_dia_da_parada=ponto.numero_do_dia_da_parada if ponto.tipo == TIPO_HOSPEDAGEM else None,
    )


def hospedagem_para_esquema(hospedagem: HospedagemDoPlano | None):
    from app.esquemas.hospedagem import HospedagemDoDia

    if hospedagem is None:
        return None
    return HospedagemDoDia(
        id_da_parada=hospedagem.parada.id,
        numero_do_dia_da_parada=hospedagem.numero_do_dia,
        nome=hospedagem.ponto.nome,
        endereco=hospedagem.ponto.endereco,
        latitude=hospedagem.ponto.latitude,
        longitude=hospedagem.ponto.longitude,
        id_google=hospedagem.ponto.id_google,
        origem=hospedagem.origem,
        e_sugestao=hospedagem.e_sugestao,
    )


def aeroporto_para_esquema(viagem: Any, lugar: Any, *, saida: bool):
    """`AeroportoDaViagem` ou nulo. Sem lugar não há aeroporto; a hora fica nula quando não foi informada."""

    from app.esquemas.hospedagem import AeroportoDaViagem, LugarDoRoteiro

    if lugar is None:
        return None
    hora = viagem.hora_de_saida if saida else viagem.hora_de_chegada
    minutos, padrao = antecedencia_efetiva(viagem)
    return AeroportoDaViagem(
        lugar=LugarDoRoteiro.model_validate(lugar, from_attributes=True),
        hora=hora,
        antecedencia_em_minutos=minutos if saida else None,
        antecedencia_e_padrao=padrao if saida else None,
    )


def trecho_para_esquema(
    papel: str,
    plano: PlanoDoDia,
    *,
    transporte: str | None,
    distancia_em_metros: int | None,
    tempo_em_segundos: int | None,
    calculado_em: Any,
    polilinha: str | None = None,
):
    """`TrechoExtra` do papel, montado com os pontos do plano. Nulo se o plano não prevê esse trecho."""

    from app.esquemas.hospedagem import TrechoExtra

    if papel == "ida":
        if plano.ida is None or plano.ponto_da_primeira is None:
            return None
        origem, destino = plano.ida, plano.ponto_da_primeira
    else:
        if plano.retorno is None or plano.ponto_da_ultima is None:
            return None
        origem, destino = plano.ponto_da_ultima, plano.retorno
    return TrechoExtra(
        papel=papel,
        origem=ponto_para_esquema(origem),
        destino=ponto_para_esquema(destino),
        transporte=transporte,
        distancia_em_metros=distancia_em_metros,
        tempo_em_segundos=tempo_em_segundos,
        calculado_em=calculado_em,
        polilinha=polilinha,
    )


# ---- contexto completo da proposta (planos + avisos) -------------------------------------------------------------


@dataclass(frozen=True)
class ContextoDoPlano:
    """Planos de todos os dias da proposta e o que degradou (hospedagem ou aeroporto sem coordenada)."""

    planos: dict[int, PlanoDoDia]
    hospedagens_sem_local: list[tuple[int, Any]]  # (numero_do_dia, parada de hospedagem sem coordenada)
    chegada_sem_local: bool
    saida_sem_local: bool
    primeiro_dia: int | None
    ultimo_dia: int | None

    def avisos_do_dia(self, plano: PlanoDoDia | None) -> list[str]:
        """Frases prontas (pt-BR, sem termo interno) sobre o que não pôde ser usado no dia."""

        if plano is None:
            return []
        avisos: list[str] = []
        if plano.hospedagem is None and any(numero <= plano.numero_do_dia for numero, _ in self.hospedagens_sem_local):
            avisos.append("A hospedagem do dia não tem local confirmado; o dia começa na primeira atividade.")
        if plano.numero_do_dia == self.ultimo_dia and self.saida_sem_local:
            avisos.append("O aeroporto de saída não tem local confirmado; o último dia termina no hotel.")
        if plano.hospedagem_distante:
            avisos.append("Sem hospedagem definida nesta cidade; peça ao assistente para incluir o hotel.")
        return avisos


def construir_contexto(
    dias: Sequence[DiaDoPlano],
    lugares: dict[uuid.UUID, Any],
    viagem: Any,
) -> ContextoDoPlano:
    chegada = lugares.get(viagem.id_lugar_aeroporto_chegada) if viagem.id_lugar_aeroporto_chegada else None
    saida = lugares.get(viagem.id_lugar_aeroporto_saida) if viagem.id_lugar_aeroporto_saida else None
    ordenados = sorted(dias, key=lambda item: item.numero_do_dia)
    sem_local = [
        (dia.numero_do_dia, parada)
        for dia in ordenados
        for parada in _ordenadas(dia.paradas)
        if parada.tipo_da_parada == TIPO_HOSPEDAGEM and not _localizada(parada, lugares)
    ]
    return ContextoDoPlano(
        planos=planejar_dias(dias, lugares, chegada, saida),
        hospedagens_sem_local=sem_local,
        chegada_sem_local=bool(viagem.id_lugar_aeroporto_chegada) and not coordenada_valida(chegada),
        saida_sem_local=bool(viagem.id_lugar_aeroporto_saida) and not coordenada_valida(saida),
        primeiro_dia=ordenados[0].numero_do_dia if ordenados else None,
        ultimo_dia=ordenados[-1].numero_do_dia if ordenados else None,
    )
