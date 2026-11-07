"""Escolhe a ordem de um dia a partir de uma matriz já medida. Não chama o Google e não grava.

Até 8 paradas, compara as permutações que respeitam os horários marcados.
Acima disso, insere as paradas sem horário e aplica 2-opt. O critério é o
menor tempo e, no empate, a menor distância.
"""

from datetime import datetime, time
from itertools import permutations

from app.erros import CalculoDeRotaRecusado
from app.mapas.erros import RotaDoGoogleNaoEncontrada
from app.mapas.matriz import Matriz

_BUSCA_EXATA_ATE = 8


class Atividade:
    """Relógios de uma parada. A duração só existe quando o fim não precede o início."""

    def __init__(self, hora_de_inicio: time | None, hora_de_fim: time | None) -> None:
        self.hora_de_inicio = hora_de_inicio
        self.hora_de_fim = hora_de_fim
        self.duracao_em_segundos = _duracao(hora_de_inicio, hora_de_fim)


class OrdemEscolhida:
    """Totais medidos da ordem atual e da ordem que a resposta pode mostrar."""

    def __init__(
        self,
        indices: tuple[int, ...],
        adequada: bool,
        tempo_atual: int,
        distancia_atual: int,
        tempo_sugerido: int,
        distancia_sugerida: int,
        justificativa: str,
    ) -> None:
        self.indices = indices
        self.adequada = adequada
        self.tempo_atual = tempo_atual
        self.distancia_atual = distancia_atual
        self.tempo_sugerido = tempo_sugerido
        self.distancia_sugerida = distancia_sugerida
        self.justificativa = justificativa


def horarios_se_cruzam(atividades: list[Atividade]) -> bool:
    """O fim de uma parada marcada passa do início da próxima marcada."""

    marcadas = _marcadas(atividades)
    for esquerda, direita in zip(marcadas, marcadas[1:]):
        fim = atividades[esquerda].hora_de_fim
        inicio = atividades[direita].hora_de_inicio
        if fim is not None and inicio is not None and fim > inicio:
            return True
    return False


def escolher_ordem(
    atividades: list[Atividade],
    matriz: Matriz,
    preferencia: object | None = None,
) -> OrdemEscolhida:
    """Compara o tempo e, no empate, a distância. Horário marcado restringe a ordem."""

    _registrar_preferencia(preferencia)
    quantidade = len(atividades)
    if matriz.tamanho != quantidade or quantidade < 2:
        raise CalculoDeRotaRecusado("O dia precisa de pelo menos duas paradas.")
    atual = tuple(range(quantidade))
    custo_atual = matriz.custo(atual)
    if custo_atual is None:
        raise RotaDoGoogleNaoEncontrada()
    atual_valida = _respeita(atual, atividades) and _cabe(atual, atividades, matriz)
    viavel, tem_rota = _buscar(quantidade, atividades, matriz, atual)
    if viavel is None:
        if tem_rota:
            raise CalculoDeRotaRecusado("Os horários definidos não cabem no deslocamento medido.")
        raise RotaDoGoogleNaoEncontrada()
    ordem, custo = viavel
    if atual_valida and not _menor(custo, custo_atual):
        return _escolha(
            atual,
            True,
            custo_atual,
            custo_atual,
            "A sequência atual já é adequada.",
        )
    return _escolha(ordem, False, custo_atual, custo, _texto(atual_valida, custo_atual, custo))


def _registrar_preferencia(preferencia: object | None) -> None:
    """Nenhum campo estruturado vira restrição de ordem, meio ou horário."""

    if preferencia is None:
        return
    (
        getattr(preferencia, "estilo_de_viagem", None),
        getattr(preferencia, "tipo_de_acomodacao", None),
        getattr(preferencia, "interesses", None),
        getattr(preferencia, "destinos_que_quer_evitar", None),
    )


def _buscar(
    quantidade: int,
    atividades: list[Atividade],
    matriz: Matriz,
    atual: tuple[int, ...],
) -> tuple[tuple[tuple[int, ...], tuple[int, int]] | None, bool]:
    if quantidade <= _BUSCA_EXATA_ATE:
        return _busca_exata(quantidade, atividades, matriz, atual)
    return _busca_heuristica(quantidade, atividades, matriz, atual)


def _busca_exata(
    quantidade: int,
    atividades: list[Atividade],
    matriz: Matriz,
    atual: tuple[int, ...],
) -> tuple[tuple[tuple[int, ...], tuple[int, int]] | None, bool]:
    viavel = None
    tem_rota = False
    for permutacao in permutations(range(quantidade)):
        ordem = permutacao
        if not _respeita(ordem, atividades):
            continue
        custo = matriz.custo(ordem)
        if custo is None:
            continue
        tem_rota = True
        if not _cabe(ordem, atividades, matriz):
            continue
        viavel = _preferir(viavel, ordem, custo, atual)
    return viavel, tem_rota


def _busca_heuristica(
    quantidade: int,
    atividades: list[Atividade],
    matriz: Matriz,
    atual: tuple[int, ...],
) -> tuple[tuple[tuple[int, ...], tuple[int, int]] | None, bool]:
    bases = []
    if _respeita(atual, atividades):
        bases.append(atual)
    bases.append(_insercao(quantidade, atividades, matriz))
    viavel = None
    tem_rota = False
    for base in bases:
        for ordem in (base, _dois_opt(base, atividades, matriz)):
            if not _respeita(ordem, atividades):
                continue
            custo = matriz.custo(ordem)
            if custo is None:
                continue
            tem_rota = True
            if not _cabe(ordem, atividades, matriz):
                continue
            viavel = _preferir(viavel, ordem, custo, atual)
    return viavel, tem_rota


def _insercao(
    quantidade: int,
    atividades: list[Atividade],
    matriz: Matriz,
) -> tuple[int, ...]:
    marcadas = _marcadas(atividades)
    sequencia = list(marcadas)
    for livre in (indice for indice in range(quantidade) if indice not in set(marcadas)):
        escolhida = None
        melhor = None
        for posicao in range(len(sequencia) + 1):
            tentativa = tuple(sequencia[:posicao] + [livre] + sequencia[posicao:])
            custo = matriz.custo(tentativa)
            if custo is None:
                continue
            if melhor is None or _menor(custo, melhor):
                melhor = custo
                escolhida = tentativa
        sequencia = list(escolhida) if escolhida is not None else [*sequencia, livre]
    return tuple(sequencia)


def _dois_opt(
    base: tuple[int, ...],
    atividades: list[Atividade],
    matriz: Matriz,
) -> tuple[int, ...]:
    sequencia = list(base)
    for _ in range(64):
        melhoria = False
        tamanho = len(sequencia)
        for inicio in range(tamanho - 1):
            for fim in range(inicio + 1, tamanho):
                tentativa = tuple(
                    sequencia[:inicio] + list(reversed(sequencia[inicio : fim + 1])) + sequencia[fim + 1 :]
                )
                if not _respeita(tentativa, atividades) or not _cabe(tentativa, atividades, matriz):
                    continue
                custo_tentativa = matriz.custo(tentativa)
                custo_atual = matriz.custo(tuple(sequencia))
                if custo_tentativa is None or custo_atual is None:
                    continue
                if _menor(custo_tentativa, custo_atual):
                    sequencia = list(tentativa)
                    melhoria = True
                    break
            if melhoria:
                break
        if not melhoria:
            break
    return tuple(sequencia)


def _preferir(
    escolhido: tuple[tuple[int, ...], tuple[int, int]] | None,
    ordem: tuple[int, ...],
    custo: tuple[int, int],
    atual: tuple[int, ...],
) -> tuple[tuple[int, ...], tuple[int, int]]:
    if escolhido is None or _menor(custo, escolhido[1]):
        return ordem, custo
    if custo == escolhido[1] and ordem == atual:
        return ordem, custo
    return escolhido


def _marcadas(atividades: list[Atividade]) -> list[int]:
    indices = [indice for indice, atividade in enumerate(atividades) if atividade.hora_de_inicio is not None]
    indices.sort(key=lambda indice: (atividades[indice].hora_de_inicio, indice))
    return indices


def _respeita(ordem: tuple[int, ...], atividades: list[Atividade]) -> bool:
    horarios = [atividades[indice].hora_de_inicio for indice in ordem if atividades[indice].hora_de_inicio is not None]
    return all(anterior <= seguinte for anterior, seguinte in zip(horarios, horarios[1:]))


def _cabe(ordem: tuple[int, ...], atividades: list[Atividade], matriz: Matriz) -> bool:
    marcadas = [indice for indice in ordem if atividades[indice].hora_de_inicio is not None]
    for esquerda, direita in zip(marcadas, marcadas[1:]):
        if not _vao_verificavel(ordem, atividades, matriz, esquerda, direita):
            continue
        if not _vao_cabe(ordem, atividades, matriz, esquerda, direita):
            return False
    return True


def _vao_verificavel(
    ordem: tuple[int, ...],
    atividades: list[Atividade],
    matriz: Matriz,
    esquerda: int,
    direita: int,
) -> bool:
    if atividades[esquerda].hora_de_fim is None or atividades[direita].hora_de_inicio is None:
        return False
    entre = _entre(ordem, esquerda, direita)
    if any(atividades[indice].duracao_em_segundos is None for indice in entre):
        return False
    percurso = [esquerda, *entre, direita]
    return all(matriz.tempo[saida][chegada] is not None for saida, chegada in zip(percurso, percurso[1:]))


def _vao_cabe(
    ordem: tuple[int, ...],
    atividades: list[Atividade],
    matriz: Matriz,
    esquerda: int,
    direita: int,
) -> bool:
    fim = atividades[esquerda].hora_de_fim
    inicio = atividades[direita].hora_de_inicio
    if fim is None or inicio is None:
        return True
    entre = _entre(ordem, esquerda, direita)
    percurso = [esquerda, *entre, direita]
    viagem = 0
    for saida, chegada in zip(percurso, percurso[1:]):
        trecho = matriz.tempo[saida][chegada]
        if trecho is None:
            return True
        viagem += trecho
    permanencia = 0
    for indice in entre:
        duracao = atividades[indice].duracao_em_segundos
        if duracao is None:
            return True
        permanencia += duracao
    return viagem + permanencia <= _segundos_entre(fim, inicio)


def _entre(ordem: tuple[int, ...], esquerda: int, direita: int) -> list[int]:
    lista = list(ordem)
    return lista[lista.index(esquerda) + 1 : lista.index(direita)]


def _menor(novo: tuple[int, int], antigo: tuple[int, int]) -> bool:
    return novo[0] < antigo[0] or (novo[0] == antigo[0] and novo[1] < antigo[1])


def _texto(atual_valida: bool, atual: tuple[int, int], novo: tuple[int, int]) -> str:
    reduz_tempo = novo[0] < atual[0]
    reduz_distancia = novo[0] == atual[0] and novo[1] < atual[1]
    if not atual_valida and reduz_tempo:
        return "A ordem sugerida acompanha os horários definidos e reduz o tempo total de deslocamento."
    if not atual_valida and reduz_distancia:
        return "A ordem sugerida acompanha os horários definidos e reduz a distância."
    if not atual_valida:
        return "A ordem sugerida acompanha os horários definidos pelo usuário."
    if reduz_tempo:
        return "A ordem sugerida reduz o tempo total de deslocamento."
    return "A ordem sugerida mantém o tempo e reduz a distância."


def _escolha(
    indices: tuple[int, ...],
    adequada: bool,
    atual: tuple[int, int],
    sugerido: tuple[int, int],
    justificativa: str,
) -> OrdemEscolhida:
    return OrdemEscolhida(
        indices,
        adequada,
        atual[0],
        atual[1],
        sugerido[0],
        sugerido[1],
        justificativa,
    )


def _duracao(inicio: time | None, fim: time | None) -> int | None:
    if inicio is None or fim is None or fim < inicio:
        return None
    return _segundos_entre(inicio, fim)


def _segundos_entre(inicio: time, fim: time) -> int:
    instante_inicial = _no_dia(inicio)
    instante_final = _no_dia(fim)
    return int((instante_final - instante_inicial).total_seconds())


def _no_dia(relogio: time) -> datetime:
    return datetime.min.replace(
        hour=relogio.hour,
        minute=relogio.minute,
        second=relogio.second,
        microsecond=relogio.microsecond,
    )
