"""Constantes, tipos e auxiliares básicos do plano composto.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import uuid
from dataclasses import dataclass, field
from datetime import time
from typing import Literal
from pydantic import BaseModel, ConfigDict, ValidationError
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.alteracao import _esclarecer, _plano
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.servicos.recomendacoes import Candidato


OPERACOES_SIMPLES = (
    "adicionar_parada", "remover_atividade", "substituir_lugar",
    "alterar_horarios", "reorganizar_sequencia", "transferir_entre_dias",
)


# Tarefa 12: hospedagem e aeroportos. São operações da viagem (não do dia) e o servidor as valida como as simples.
OPERACOES_NOVAS = ("definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida")


INSTRUCOES = ("ajustar_chegada", "ajustar_saida", "deslocar_a_partir_de", "ajustar_ritmo")


OPERACOES_DO_PEDIDO = (*OPERACOES_SIMPLES, *OPERACOES_NOVAS, *INSTRUCOES)


ANTECEDENCIA_PADRAO_DA_SAIDA = 180


_TIPOS_FIXOS = frozenset({"hospedagem", "deslocamento"})  # nunca saem do dia por causa de chegada/ritmo


_TIPOS_FORA_DA_CONTA = frozenset({"chegada", "hospedagem", "deslocamento", "restaurante", "livre"})


_MARGEM_PADRAO = 60


_MAXIMO_DE_RETIRADAS_AO_ADAPTAR = 2


_MENOR_ATIVIDADE = 30


_JANELA_DO_DIA = (9 * 60, 22 * 60)


_FIM_DO_DIA = 23 * 60 + 59


_FOLGA_ENTRE_ATIVIDADES = 30


_MAXIMO_TRANQUILO_PADRAO = 3


_DURACAO_PADRAO = 90


class ItemDeOperacao(BaseModel):
    """Um pedido do modelo. Campo que não se aplica fica nulo. Sem identificador do banco."""

    model_config = ConfigDict(extra="forbid")

    operacao: Literal[OPERACOES_DO_PEDIDO]  # type: ignore[valid-type]
    numero_do_dia: int | None = None
    numero_do_dia_destino: int | None = None
    ordem_no_dia: int | None = None
    nome_da_parada: str | None = None
    nome_novo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    hora_de_inicio: str | None = None
    hora_de_fim: str | None = None
    nova_ordem: list[int] | None = None
    lugar_ref: str | None = None
    # instruções
    hora_de_chegada: str | None = None
    hora_de_saida: str | None = None
    margem_minutos: int | None = None
    minutos: int | None = None
    nivel: Literal["tranquilo", "movimentado"] | None = None
    maximo_por_dia: int | None = None
    nomes_a_remover: list[str] | None = None
    lugares_refs: list[str] | None = None
    duracao_minutos: int | None = None
    # D1 (Tarefa 11): o que fazer com a atividade que não cabe depois da chegada. Sem escolha e com dia seguinte,
    # o servidor pergunta; nunca move para outro dia por conta própria.
    se_nao_couber: Literal["retirar", "passar_para_dia", "manter", "adaptar"] | None = None


@dataclass
class Primitiva:
    """Uma operação simples a planejar. `alternativas` entram se a principal for recusada."""

    saida: SaidaDeAlteracao
    candidato: Candidato | None = None
    motivo: str | None = None
    alternativas: list["Primitiva"] = field(default_factory=list)
    # Atividade alvo (do contexto). A numeração do dia muda a cada retirada: o `ordem_no_dia` é refeito
    # sobre o estado vigente na hora de planejar.
    id_do_alvo: uuid.UUID | None = None
    # Tarefa 12: pedido de hospedagem/aeroporto (planejado por `_planejar_nova`, não por `planejar_alteracao`).
    item_novo: "ItemDeOperacao | None" = None


@dataclass
class Expansao:
    primitivas: list[Primitiva]
    cabecalho: str
    tipo: str
    avisos: list[str] = field(default_factory=list)
    # Resumo estruturado (D3): a frase do que a pessoa pediu e o motivo curto da retirada/reorganização.
    entendi: str | None = None
    motivo: str | None = None


@dataclass
class ResultadoDoPlano:
    plano: PlanoDeAlteracao
    candidatos: list[Candidato | None] = field(default_factory=list)
    # Pedido que recusou o plano (1-based) e quantos pedidos havia: o assistente guarda os itens para o
    # turno em que a pessoa responder à pergunta (os outros pedidos não se perdem).
    posicao: int | None = None
    total: int = 0


# ---------- tempo ----------


def _minutos(valor: time | None) -> int | None:
    return None if valor is None else valor.hour * 60 + valor.minute


def _hora(minutos: int) -> time:
    return time(minutos // 60, minutos % 60)


def _texto_hora(minutos: int) -> str:
    return f"{minutos // 60:02d}:{minutos % 60:02d}"


def _ler_hora(texto: str | None) -> time | None:
    if not texto:
        return None
    try:
        return ParametrosDeAlteracao.model_validate({"hora_de_inicio": texto}).hora_de_inicio
    except ValidationError:
        return None


def _duracao(inicio: time | None, fim: time | None) -> int | None:
    a, b = _minutos(inicio), _minutos(fim)
    if a is None or b is None or b < a:
        return None
    return b - a


# ---------- perguntas ----------


def _pergunta(codigo: str, pergunta: str, opcoes: list[str] | None = None) -> PlanoDeAlteracao:
    return _plano(
        classificacao="esclarecimento",
        codigo=codigo,
        resumo=f"{pergunta} Nenhuma alteração foi executada.",
        informacoes_ausentes=[codigo],
        avisos=[],
        pergunta=pergunta,
        opcoes=opcoes or [],
    )


def plano_de_pergunta(codigo: str, pergunta: str, opcoes: list[str] | None = None) -> PlanoDeAlteracao:
    """Plano de esclarecimento/recusa com pergunta e opções (sem operação). Para quem está fora do planejador."""

    return _pergunta(codigo, pergunta, opcoes)


def _dia_ou_pergunta(estado: ContextoDaViagem, numero: int | None) -> DiaDoContexto | PlanoDeAlteracao:
    proposta = estado.proposta
    saida = SaidaDeAlteracao(texto="x", operacao="alterar_horarios", parametros=ParametrosDeAlteracao(numero_do_dia=numero))
    if numero is None and proposta is not None and len(proposta.dias) == 1:
        return proposta.dias[0]
    if numero is not None and proposta is not None:
        for dia in proposta.dias:
            if dia.numero_do_dia == numero:
                return dia
    return _esclarecer("dia_inexistente", saida, estado, None)


def _saida_horario(dia: int, ordem: int, inicio: int, fim: int | None) -> SaidaDeAlteracao:
    return SaidaDeAlteracao(
        texto="x",
        operacao="alterar_horarios",
        parametros=ParametrosDeAlteracao(
            numero_do_dia=dia,
            ordem_no_dia=ordem,
            hora_de_inicio=_hora(inicio),
            hora_de_fim=None if fim is None else _hora(fim),
        ),
    )


def _saida_remover(dia: int, ordem: int) -> SaidaDeAlteracao:
    return SaidaDeAlteracao(
        texto="x", operacao="remover_atividade",
        parametros=ParametrosDeAlteracao(numero_do_dia=dia, ordem_no_dia=ordem),
    )


def _ordenar_por_ordem_decrescente(primitivas: list[Primitiva]) -> list[Primitiva]:
    """Retiradas e trocas de dia primeiro, da última atividade para a primeira (a numeração das de trás não muda)."""

    saem = [p for p in primitivas if p.saida.operacao in ("remover_atividade", "transferir_entre_dias")]
    resto = [p for p in primitivas if p not in saem]
    saem.sort(key=lambda p: -(p.saida.parametros.ordem_no_dia or 0))
    return [*saem, *resto]


def _ordenar_por_ordem_decrescente_por_dia(primitivas: list[Primitiva]) -> list[Primitiva]:
    return sorted(
        primitivas,
        key=lambda p: (p.saida.parametros.numero_do_dia or 0, -(p.saida.parametros.ordem_no_dia or 0)),
    )


# ---------- plano ----------


def _com_motivo(operacao: OperacaoPlanejada, motivo: str | None) -> OperacaoPlanejada:
    if not motivo:
        return operacao
    texto = operacao.explicacao.rstrip(".")
    return operacao.model_copy(update={"explicacao": f"{texto} ({motivo})."})


_MOTIVOS_DE_RECUSA = {
    "horarios_sobrepostos": "O horário pedido cruza outra atividade do dia.",
    "destino_extra": "A cidade desse lugar não pertence à viagem.",
    "ordem_incompativel": "A nova ordem não corresponde às atividades do dia.",
    "data_fora_do_periodo": "A data do dia está fora do período da viagem.",
}


def _recusa(plano: PlanoDeAlteracao, posicao: int, total: int, rotulo: str | None = None) -> PlanoDeAlteracao:
    """Recusa de uma operação: o plano todo fica sem cartão e a pessoa recebe uma pergunta.

    Plano recusado sem pergunta (por exemplo, "interpretada" por horário que cruza outra atividade) ganha
    uma pergunta montada do motivo. Em plano de várias operações a pergunta diz qual pedido falhou.
    """

    pergunta = plano.pergunta
    if not pergunta:
        motivo = _MOTIVOS_DE_RECUSA.get(plano.codigo or "", "Não consegui validar essa mudança.")
        pergunta = f"{motivo} Como você prefere ajustar o pedido?"
        plano = plano.model_copy(update={"pergunta": pergunta})
    if total > 1:
        # R-5: "No pedido 2 de 2 (incluir o Museu): …": o cliente vê DO QUE se fala, não só um número.
        pergunta = (
            f"No pedido {posicao} de {total} ({rotulo}): {pergunta}" if rotulo else f"No pedido {posicao} de {total}: {pergunta}"
        )
        plano = plano.model_copy(
            update={"pergunta": pergunta, "resumo": f"{pergunta} Nenhuma alteração foi executada."}
        )
    return plano


def _dias_ordenados(estado: ContextoDaViagem) -> list[DiaDoContexto]:
    return sorted(estado.proposta.dias, key=lambda dia: dia.numero_do_dia) if estado.proposta else []
