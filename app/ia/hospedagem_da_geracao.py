"""Hospedagem por destino na geração (Tarefa 20). Puro: sem banco, sem rede e sem chamada nova.

1. `realocar_check_in`: a IA costuma pôr o check-in da cidade seguinte no último dia da anterior. Antes, o saneamento
   descartava o hotel e a cidade seguinte ficava sem hospedagem; agora ele vai para o 1º dia dela.
2. `completar_hospedagens`: destino com pernoite e sem hotel recebe um hotel REAL já confirmado pelo mapa (âncora `h*`).
   Sem âncora, fica sem hotel e a pessoa é avisada. Nada é inventado.
"""

from __future__ import annotations

from datetime import time
from types import SimpleNamespace

from app.ia.prompts.saida import DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.mapas.texto import normalizar
from app.servicos.blocos_de_destino import blocos_sem_hospedagem, calcular_blocos, combina

_MARCADOR = "Estimativa de planejamento."
_DURACAO_EM_MINUTOS = 30
_INICIO = 6 * 60
_TARDE = 14 * 60
_FIM = 23 * 60 + 59


def _minutos(hora: time) -> int:
    return hora.hour * 60 + hora.minute


def _hora(minutos: int) -> time:
    return time(minutos // 60, minutos % 60)


def _janela(paradas: list[ParadaCandidata], preferida: tuple[time | None, time | None] = (None, None)) -> tuple[time, time] | None:
    """O horário preferido, se estiver livre; senão depois da última parada do dia; sem espaço ali, o 1º intervalo livre a
    partir das 14h (e só então antes disso). Não há horário padrão de check-in no projeto: nunca de madrugada."""

    ocupados = sorted(
        (_minutos(p.hora_de_inicio), _minutos(p.hora_de_fim))
        for p in paradas
        if p.hora_de_inicio is not None and p.hora_de_fim is not None
    )
    inicio, fim = preferida
    if inicio is not None and fim is not None and inicio < fim:
        if not any(_minutos(inicio) < b and a < _minutos(fim) for a, b in ocupados):
            return inicio, fim
    depois_de_tudo = max((b for _a, b in ocupados), default=_TARDE)
    for partida in (depois_de_tudo, _TARDE, _INICIO):
        cursor = partida
        for a, b in [*ocupados, (_FIM, _FIM)]:
            if a - cursor >= _DURACAO_EM_MINUTOS:
                return _hora(cursor), _hora(cursor + _DURACAO_EM_MINUTOS)
            cursor = max(cursor, b)
    return None


def _em_ordem(dia: DiaCandidato, paradas: list[ParadaCandidata]) -> DiaCandidato:
    ordenadas = sorted(paradas, key=lambda p: (p.hora_de_inicio or time.min, p.ordem_no_dia))
    return dia.model_copy(
        update={"paradas": [p.model_copy(update={"ordem_no_dia": n}) for n, p in enumerate(ordenadas, start=1)]}
    )


def realocar_check_in(dias: list[DiaCandidato], mapa: dict | None) -> list[DiaCandidato]:
    """`mapa` é `dias_por_destino`. Hospedagem de uma cidade que só começa depois vai para o 1º dia dela.

    Sem intervalo livre no destino, a parada fica onde está (o saneamento a retira e o reparo repõe)."""

    if mapa is None:
        return dias
    por_numero = {dia.numero_do_dia: list(dia.paradas) for dia in dias}
    mudou: set[int] = set()
    for numero in sorted(por_numero):
        if numero not in mapa:
            continue
        for parada in list(por_numero[numero]):
            if parada.tipo_da_parada != "hospedagem" or combina(parada.cidade, None, mapa[numero]):
                continue
            alvo = next(
                (n for n in sorted(por_numero) if n > numero and n in mapa and combina(parada.cidade, None, mapa[n])), None
            )
            if alvo is None:
                continue
            por_numero[numero].remove(parada)
            mudou.add(numero)
            if any(p.tipo_da_parada == "hospedagem" and combina(p.cidade, None, mapa[alvo]) for p in por_numero[alvo]):
                continue  # o destino já tem hotel no 1º dia: a repetida sai, sem duplicar
            janela = _janela(por_numero[alvo], (parada.hora_de_inicio, parada.hora_de_fim))
            if janela is None:
                por_numero[numero].append(parada)
                continue
            por_numero[alvo].append(parada.model_copy(update={"hora_de_inicio": janela[0], "hora_de_fim": janela[1], "ordem_no_dia": 99}))
            mudou.add(alvo)
    return [_em_ordem(dia, por_numero[dia.numero_do_dia]) if dia.numero_do_dia in mudou else dia for dia in dias]


def _com_lugar(dias, ancoradas: dict) -> list:
    """O candidato não tem coordenada; as paradas ligadas a um lugar real do mapa levam a dele para a regra dos blocos."""

    return [
        SimpleNamespace(
            numero_do_dia=dia.numero_do_dia,
            paradas=[
                SimpleNamespace(
                    ordem_no_dia=p.ordem_no_dia, tipo_da_parada=p.tipo_da_parada, cidade=p.cidade, pais=p.pais,
                    lugar=ancoradas.get((dia.numero_do_dia, normalizar(p.nome_da_parada))),
                )
                for p in dia.paradas
            ],
        )
        for dia in dias
    ]


def completar_hospedagens(
    saida: SaidaDeGeracao, destinos: list, ancoras, ancoradas: dict | None = None
) -> tuple[SaidaDeGeracao, dict, list[str]]:
    """Devolve (saída, {(dia, nome normalizado): resultado do mapa} das paradas incluídas, avisos)."""

    dias = {dia.numero_do_dia: dia for dia in saida.candidato.dias}
    localizados = _com_lugar(dias.values(), ancoradas or {})
    faltando = blocos_sem_hospedagem(localizados, calcular_blocos(localizados, destinos))
    if not faltando:
        return saida, {}, []
    nomes = {normalizar(p.nome_da_parada) for dia in dias.values() for p in dia.paradas}
    hoteis = [a for a in ancoras.por_ref.values() if a.tipo_da_parada == "hospedagem" and a.resultado.latitude is not None]
    incluidas: dict[tuple[int, str], object] = {}
    avisos: list[str] = []
    for bloco in faltando:
        destino = bloco.destino
        cidade = destino.cidade or destino.nome_destino
        da_cidade = [a for a in hoteis if combina(a.cidade, None, destino)]
        # A-B-A: a volta à mesma cidade pode usar o mesmo hotel; senão, um que o roteiro ainda não usa.
        ancora = next((a for a in da_cidade if normalizar(a.resultado.nome_do_lugar) not in nomes), None) or next(iter(da_cidade), None)
        dia = dias[bloco.dias[0]]
        janela = _janela(list(dia.paradas)) if ancora is not None else None
        if ancora is None or janela is None:
            avisos.append(f"Sem hospedagem definida em {cidade}.")
            continue
        nome = ancora.resultado.nome_do_lugar
        pais = destino.pais or next(
            (p.pais for n in bloco.dias for p in dias[n].paradas if p.pais and p.pais != "-"), None
        )
        if not pais:
            avisos.append(f"Sem hospedagem definida em {cidade}.")
            continue
        parada = ParadaCandidata(
            ordem_no_dia=99,
            nome_da_parada=nome,
            cidade=cidade,
            pais=pais,
            hora_de_inicio=janela[0],
            hora_de_fim=janela[1],
            comentario=_MARCADOR,
            tipo_da_parada="hospedagem",
            atividade_principal="Fazer o check-in na hospedagem",
        )
        dias[dia.numero_do_dia] = _em_ordem(dia, [*dia.paradas, parada])
        incluidas[(dia.numero_do_dia, normalizar(nome))] = ancora.resultado
        nomes.add(normalizar(nome))
    candidato = saida.candidato.model_copy(update={"dias": [dias[d.numero_do_dia] for d in saida.candidato.dias]})
    return saida.model_copy(update={"candidato": candidato}), incluidas, avisos
