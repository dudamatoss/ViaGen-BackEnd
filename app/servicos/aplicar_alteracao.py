"""Aplica uma operação já resolvida sobre cópias dos dias. Não grava."""

import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, time

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada

MENSAGEM_ROTEIRO_MUDOU = "O roteiro mudou desde este plano. A alteração não foi aplicada."
MENSAGEM_JA_EXECUTADA = "Esta alteração já foi executada."
MENSAGEM_CANCELADA = "Esta alteração foi cancelada e não pode ser executada."
MENSAGEM_PROPOSTA = "A proposta deste plano não é mais a vigente."
MENSAGEM_PARADA = "A parada deste plano não está mais nesse dia."
MENSAGEM_DIA = "O dia deste plano não está mais na proposta vigente."
MENSAGEM_ORDEM = "A ordem pedida não cabe mais nas atividades deste dia."
MENSAGEM_HORARIO = "O horário pedido não cabe mais no dia. A alteração não foi aplicada."
MENSAGEM_CIDADE = "A cidade desta alteração não pertence mais à viagem."
MENSAGEM_LUGAR = "O lugar desta alteração não está mais no catálogo. Nenhum lugar foi inventado."
MENSAGEM_INVALIDA = "Esta alteração não pode ser aplicada ao roteiro."


@dataclass
class ParadaAlvo:
    id: uuid.UUID
    id_do_dia: uuid.UUID
    ordem_no_dia: int
    nome_da_parada: str
    cidade: str
    pais: str
    id_lugar: uuid.UUID | None
    hora_de_inicio: time | None
    hora_de_fim: time | None
    horario_visita: str = "ainda_nao_verificado"
    comentario: str | None = None


@dataclass
class DiaAlvo:
    id: uuid.UUID
    numero_do_dia: int
    data_dia: date
    paradas: list[ParadaAlvo] = field(default_factory=list)


@dataclass
class EfeitoDaAlteracao:
    dias: list[DiaAlvo]
    afetados: list[uuid.UUID]
    retirar_trajetos: bool


def aplicar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    """Devolve os dias depois da operação. A lista recebida não muda."""

    copia = deepcopy(dias)
    if operacao.tipo == "adicionar_parada":
        return _adicionar(operacao, copia)
    if operacao.tipo == "remover_atividade":
        return _remover(operacao, copia)
    if operacao.tipo == "substituir_lugar":
        return _substituir(operacao, copia)
    if operacao.tipo == "alterar_horarios":
        return _horarios(operacao, copia)
    if operacao.tipo == "reorganizar_sequencia":
        return _reorganizar(operacao, copia)
    if operacao.tipo == "transferir_entre_dias":
        return _transferir(operacao, copia)
    raise ExecucaoRecusada(MENSAGEM_INVALIDA)


def _adicionar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    if not operacao.nome_da_parada or not operacao.cidade or not operacao.pais or operacao.ordem_no_dia is None:
        raise ExecucaoRecusada(MENSAGEM_INVALIDA)
    if any(parada.ordem_no_dia == operacao.ordem_no_dia for parada in dia.paradas):
        raise ExecucaoRecusada(MENSAGEM_ORDEM)
    _exigir_horario(dia, operacao.hora_de_inicio, operacao.hora_de_fim, None)
    dia.paradas.append(
        ParadaAlvo(
            id=uuid.uuid4(),
            id_do_dia=dia.id,
            ordem_no_dia=operacao.ordem_no_dia,
            nome_da_parada=operacao.nome_da_parada,
            cidade=operacao.cidade,
            pais=operacao.pais,
            id_lugar=operacao.id_do_lugar,
            hora_de_inicio=operacao.hora_de_inicio,
            hora_de_fim=operacao.hora_de_fim,
        )
    )
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _remover(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    _exigir_parada(dia, operacao.id_da_parada)
    dia.paradas = [parada for parada in dia.paradas if parada.id != operacao.id_da_parada]
    _compactar(dia)
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _substituir(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(dia, operacao.id_da_parada)
    if not operacao.nome_novo or not operacao.cidade or not operacao.pais:
        raise ExecucaoRecusada(MENSAGEM_INVALIDA)
    parada.nome_da_parada = operacao.nome_novo
    parada.cidade = operacao.cidade
    parada.pais = operacao.pais
    parada.id_lugar = operacao.id_do_lugar
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _horarios(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(dia, operacao.id_da_parada)
    _exigir_horario(dia, operacao.hora_de_inicio, operacao.hora_de_fim, parada.id)
    parada.hora_de_inicio = operacao.hora_de_inicio
    parada.hora_de_fim = operacao.hora_de_fim
    return EfeitoDaAlteracao(dias, [dia.id], False)


def _reorganizar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    por_ordem = {parada.ordem_no_dia: parada for parada in dia.paradas}
    pedida = list(operacao.nova_ordem)
    if len(pedida) != len(por_ordem) or sorted(pedida) != sorted(por_ordem):
        raise ExecucaoRecusada(MENSAGEM_ORDEM)
    sequencia = [por_ordem[numero] for numero in pedida]
    for indice, parada in enumerate(sequencia, start=1):
        parada.ordem_no_dia = indice
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _transferir(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    origem = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(origem, operacao.id_da_parada)
    destino = next(
        (dia for dia in dias if dia.numero_do_dia == operacao.numero_do_dia_destino),
        None,
    )
    if destino is None or destino.id == origem.id or operacao.ordem_no_dia_destino is None:
        raise ExecucaoRecusada(MENSAGEM_DIA)
    if any(item.ordem_no_dia == operacao.ordem_no_dia_destino for item in destino.paradas):
        raise ExecucaoRecusada(MENSAGEM_ORDEM)
    _exigir_horario(destino, parada.hora_de_inicio, parada.hora_de_fim, None)
    origem.paradas = [item for item in origem.paradas if item.id != parada.id]
    parada.id_do_dia = destino.id
    parada.ordem_no_dia = operacao.ordem_no_dia_destino
    destino.paradas.append(parada)
    _compactar(origem)
    return EfeitoDaAlteracao(dias, [origem.id, destino.id], True)


def _exigir_dia(dias: list[DiaAlvo], identificador: uuid.UUID | None) -> DiaAlvo:
    dia = next((item for item in dias if item.id == identificador), None)
    if dia is None:
        raise ExecucaoRecusada(MENSAGEM_DIA)
    return dia


def _exigir_parada(dia: DiaAlvo, identificador: uuid.UUID | None) -> ParadaAlvo:
    parada = next((item for item in dia.paradas if item.id == identificador), None)
    if parada is None:
        raise ExecucaoRecusada(MENSAGEM_PARADA)
    return parada


def _exigir_horario(
    dia: DiaAlvo,
    inicio: time | None,
    fim: time | None,
    ignorar: uuid.UUID | None,
) -> None:
    if inicio is not None and fim is not None and fim < inicio:
        raise ExecucaoRecusada(MENSAGEM_HORARIO)
    if inicio is None or fim is None:
        return
    for parada in dia.paradas:
        if parada.id == ignorar or parada.hora_de_inicio is None or parada.hora_de_fim is None:
            continue
        if inicio < parada.hora_de_fim and parada.hora_de_inicio < fim:
            raise ExecucaoRecusada(MENSAGEM_HORARIO)


def _compactar(dia: DiaAlvo) -> None:
    ordenadas = sorted(dia.paradas, key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
    for indice, parada in enumerate(ordenadas, start=1):
        parada.ordem_no_dia = indice
    dia.paradas = ordenadas
