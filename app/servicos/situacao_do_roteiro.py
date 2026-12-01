"""Leitura segura dos deslocamentos (Tarefa 17): o que está gravado ainda vale para o plano atual do dia?

Função pura: sem rede e sem banco. Nunca chama o Google, nunca apaga linha. Trecho que o plano prevê e não tem medida é
`sem_dados`; medida gravada que não bate mais com o plano é `desatualizado` e o valor antigo NÃO é devolvido. Linha antiga
sem assinatura que bate pelos ids do plano vale `calculado` (compatibilidade com dados anteriores à Tarefa 17).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.servicos.hospedagem_do_dia import (
    PlanoDoDia,
    TIPO_HOSPEDAGEM,
    assinatura_do_trecho,
    chave_do_lugar,
    chave_do_ponto,
    coordenada_valida,
)

CALCULADO = "calculado"
SEM_DADOS = "sem_dados"
DESATUALIZADO = "desatualizado"
FALHOU = "falhou"


@dataclass(frozen=True)
class SituacaoDoTrecho:
    situacao: str
    motivo: str | None = None


def parada_localizada(parada: Any, lugares: dict[Any, Any]) -> bool:
    if parada.tipo_da_parada in TIPOS_SEM_LUGAR or parada.tipo_da_parada == TIPO_HOSPEDAGEM or parada.id_lugar is None:
        return False
    return coordenada_valida(lugares.get(parada.id_lugar))


def paradas_da_rota(paradas_ordenadas: Sequence[Any]) -> list[Any]:
    """As paradas que entram na cadeia de medição, na ordem: sem hospedagem e sem as que nunca têm lugar (chegada, livre)."""

    return [p for p in paradas_ordenadas if p.tipo_da_parada not in TIPOS_SEM_LUGAR and p.tipo_da_parada != TIPO_HOSPEDAGEM]


def situacao_dos_deslocamentos_entre_paradas(
    paradas_ordenadas: Sequence[Any],
    lugares: dict[Any, Any],
    trajetos: dict[Any, Any],
) -> dict[Any, tuple[Any, SituacaoDoTrecho]]:
    """`{id_da_parada_de_saida: (id_da_parada_de_chegada, situacao)}` só onde há trecho esperado ou medida gravada.

    `trajetos` é indexado por `id_saida` (sem os que tocam hospedagem). Esperado: duas paradas seguidas da rota, as duas
    com lugar e coordenada. Parada sem lugar no meio quebra a cadeia (o cálculo também a quebra).
    """

    rota = paradas_da_rota(paradas_ordenadas)
    resultado: dict[Any, tuple[Any, SituacaoDoTrecho]] = {}
    for indice, parada in enumerate(rota):
        proxima = rota[indice + 1] if indice + 1 < len(rota) else None
        gravado = trajetos.get(parada.id)
        esperado = (
            proxima is not None and parada_localizada(parada, lugares) and parada_localizada(proxima, lugares)
        )
        if esperado:
            if gravado is None:
                resultado[parada.id] = (proxima.id, SituacaoDoTrecho(SEM_DADOS, "nao_calculado"))
            elif gravado.id_chegada != proxima.id:
                resultado[parada.id] = (proxima.id, SituacaoDoTrecho(DESATUALIZADO, "ordem_mudou"))
            else:
                assinatura = assinatura_do_trecho(chave_do_lugar(lugares[parada.id_lugar]), chave_do_lugar(lugares[proxima.id_lugar]))
                assinatura_gravada = getattr(gravado, "assinatura", None)
                if assinatura_gravada is None or assinatura_gravada == assinatura:
                    resultado[parada.id] = (gravado.id_chegada, SituacaoDoTrecho(CALCULADO))
                else:
                    resultado[parada.id] = (proxima.id, SituacaoDoTrecho(DESATUALIZADO, "pontos_mudaram"))
        elif gravado is not None:
            consecutivo = proxima is not None and gravado.id_chegada == proxima.id
            if consecutivo and getattr(gravado, "assinatura", None) is None:
                # Medida anterior à Tarefa 17 entre paradas seguidas, mas uma ponta sem lugar gravado: sem assinatura não há
                # como provar que mudou; vale pelos ids (compatibilidade). Com assinatura, a conferência é estrita.
                resultado[parada.id] = (gravado.id_chegada, SituacaoDoTrecho(CALCULADO))
            else:
                motivo = "pontos_mudaram" if consecutivo else "ordem_mudou"
                resultado[parada.id] = (gravado.id_chegada, SituacaoDoTrecho(DESATUALIZADO, motivo))
    return resultado


def alvo_do_extra(papel: str, plano: PlanoDoDia) -> tuple[Any, Any, Any] | None:
    """(ponto de fora, id da parada gravada, assinatura esperada) do trecho extra que o plano prevê; nulo se não prevê."""

    if papel == "chegada":
        if plano.chegada is None or plano.chegada_hotel is None:
            return None
        return plano.chegada, plano.chegada_hotel.id_da_parada, assinatura_do_trecho(chave_do_ponto(plano.chegada), chave_do_ponto(plano.chegada_hotel))
    if papel == "ida":
        if plano.ida is None or plano.primeira is None or plano.ponto_da_primeira is None:
            return None
        return plano.ida, plano.primeira.id, assinatura_do_trecho(chave_do_ponto(plano.ida), chave_do_ponto(plano.ponto_da_primeira))
    if plano.retorno is None or plano.ultima is None or plano.ponto_da_ultima is None:
        return None
    return plano.retorno, plano.ultima.id, assinatura_do_trecho(chave_do_ponto(plano.ponto_da_ultima), chave_do_ponto(plano.retorno))


def situacao_do_extra(papel: str, linha: Any, plano: PlanoDoDia) -> SituacaoDoTrecho | None:
    """Situação do trecho extra, ou nulo quando o plano não o prevê."""

    alvo = alvo_do_extra(papel, plano)
    if alvo is None:
        return None
    ponto, id_da_parada, assinatura = alvo
    if linha is None:
        return SituacaoDoTrecho(SEM_DADOS, "nao_calculado")
    if linha.id_parada != id_da_parada or linha.id_lugar != ponto.id_lugar or linha.tipo_do_ponto != ponto.tipo:
        return SituacaoDoTrecho(DESATUALIZADO, "pontos_mudaram")
    assinatura_gravada = getattr(linha, "assinatura", None)
    if assinatura_gravada is not None and assinatura_gravada != assinatura:
        return SituacaoDoTrecho(DESATUALIZADO, "pontos_mudaram")
    return SituacaoDoTrecho(CALCULADO)


def resumo_do_dia(situacoes: Sequence[SituacaoDoTrecho]) -> str | None:
    """Precedência `desatualizado` > `sem_dados` > `calculado`; nulo quando o dia não prevê trecho nenhum."""

    if not situacoes:
        return None
    valores = {item.situacao for item in situacoes}
    for valor in (DESATUALIZADO, SEM_DADOS):
        if valor in valores:
            return valor
    return CALCULADO
