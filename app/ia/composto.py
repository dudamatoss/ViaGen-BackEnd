"""Plano composto: de uma lista de pedidos do modelo a um plano de N operações, validado inteiro.

O modelo pede (`propor_alteracao(operacoes[])`); aqui o backend **expande** os pedidos em operações
simples (as mesmas seis que o plano de uma operação já grava) e valida o conjunto:

- cada operação é planejada por `planejar_alteracao` sobre o **estado resultante da anterior** (um
  contexto em memória, atualizado com a mesma função `aplicar` da execução), então o plano que o cartão
  mostra é o que a execução fará;
- `ajustar_chegada`, `deslocar_a_partir_de` e `ajustar_ritmo` são instruções de alto nível: viram
  `alterar_horarios`, `transferir_entre_dias`, `remover_atividade` e `adicionar_parada`, com o motivo de
  cada uma no texto do cartão. **Nada é apagado sem estar no cartão**;
- a criação de lugar só vem de candidato verificado do Places (`lugar_ref`); o modelo não escolhe id;
- qualquer operação recusada recusa o plano todo, com a pergunta certa. Nada é gravado aqui.

O limite é de `MAXIMO_DE_OPERACOES` (8). A confirmação, a execução atômica e o 409 são os de sempre
(`servicos/confirmacao_de_alteracao.py`, `servicos/execucao_de_alteracao.py`).
"""

import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import time
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.alteracao import (
    _IMPACTO,
    _achar_parada,
    _esclarecer,
    _plano,
    planejar_alteracao,
)
from app.ia.contexto import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.ia.recomendacoes import Candidato
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, _exigir_dia_coerente, aplicar
from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES, operacao_executavel

OPERACOES_SIMPLES = (
    "adicionar_parada", "remover_atividade", "substituir_lugar",
    "alterar_horarios", "reorganizar_sequencia", "transferir_entre_dias",
)
INSTRUCOES = ("ajustar_chegada", "deslocar_a_partir_de", "ajustar_ritmo")
OPERACOES_DO_PEDIDO = (*OPERACOES_SIMPLES, *INSTRUCOES)

_TIPOS_FIXOS = frozenset({"hospedagem", "deslocamento"})  # nunca saem do dia por causa de chegada/ritmo
_TIPOS_FORA_DA_CONTA = frozenset({"chegada", "hospedagem", "deslocamento", "restaurante", "livre"})
_MARGEM_PADRAO = 60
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
    margem_minutos: int | None = None
    minutos: int | None = None
    nivel: Literal["tranquilo", "movimentado"] | None = None
    maximo_por_dia: int | None = None
    nomes_a_remover: list[str] | None = None
    lugares_refs: list[str] | None = None
    duracao_minutos: int | None = None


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


@dataclass
class Expansao:
    primitivas: list[Primitiva]
    cabecalho: str
    tipo: str
    avisos: list[str] = field(default_factory=list)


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


# ---------- estado em memória ----------


def aplicar_ao_contexto(contexto: ContextoDaViagem, operacao: OperacaoPlanejada) -> ContextoDaViagem:
    """Contexto depois da operação, calculado pela mesma `aplicar` da execução. Levanta `ExecucaoRecusada`.

    Serve ao plano composto: a operação seguinte é planejada sobre este estado. Parada afetada perde o
    deslocamento (a execução retira os trajetos do dia) e a parada trocada perde o lugar.
    """

    proposta = contexto.proposta
    if proposta is None:
        raise ExecucaoRecusada("Não há proposta para alterar.", "invalida")
    originais = {parada.id: parada for dia in proposta.dias for parada in dia.paradas}
    dias = [
        DiaAlvo(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            paradas=[
                ParadaAlvo(
                    id=parada.id,
                    id_do_dia=dia.id,
                    ordem_no_dia=parada.ordem_no_dia,
                    nome_da_parada=parada.nome_da_parada,
                    cidade=parada.cidade,
                    pais=parada.pais,
                    id_lugar=None if parada.lugar is None else parada.lugar.id,
                    hora_de_inicio=parada.hora_de_inicio,
                    hora_de_fim=parada.hora_de_fim,
                    horario_visita=parada.horario_visita,
                    comentario=parada.comentario,
                    tipo_da_parada=parada.tipo_da_parada,
                    atividade_principal=parada.atividade_principal,
                    descricao=parada.descricao,
                    destaques=parada.destaques,
                    dicas=parada.dicas,
                )
                for parada in dia.paradas
            ],
        )
        for dia in proposta.dias
    ]
    efeito = aplicar(operacao, dias)
    por_id = {alvo.id: alvo for alvo in efeito.dias}
    novos_dias = []
    for dia in proposta.dias:
        alvo = por_id[dia.id]
        paradas = []
        for atual in sorted(alvo.paradas, key=lambda item: item.ordem_no_dia):
            base = originais.get(atual.id)
            duracao = _duracao(atual.hora_de_inicio, atual.hora_de_fim)
            campos = dict(
                ordem_no_dia=atual.ordem_no_dia,
                nome_da_parada=atual.nome_da_parada,
                cidade=atual.cidade,
                pais=atual.pais,
                hora_de_inicio=atual.hora_de_inicio,
                hora_de_fim=atual.hora_de_fim,
                duracao_em_minutos=duracao,
                comentario=atual.comentario,
                tipo_da_parada=atual.tipo_da_parada,
                atividade_principal=atual.atividade_principal,
                descricao=atual.descricao,
                destaques=atual.destaques,
                dicas=atual.dicas,
            )
            if base is not None:
                mantem_lugar = base.lugar is not None and base.lugar.id == atual.id_lugar
                campos["lugar"] = base.lugar if mantem_lugar else None
                campos["deslocamento"] = None if dia.id in efeito.afetados else base.deslocamento
                paradas.append(base.model_copy(update=campos))
            else:
                paradas.append(
                    ParadaDoContexto(
                        id=atual.id,
                        horario_visita=atual.horario_visita,
                        lugar=None,
                        deslocamento=None,
                        **campos,
                    )
                )
        novos_dias.append(dia.model_copy(update={"paradas": paradas}))
    return contexto.model_copy(update={"proposta": proposta.model_copy(update={"dias": novos_dias})})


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


# ---------- expansão das instruções ----------


def _primitiva_do_item(item: ItemDeOperacao, resolver: Callable[[str | None], Candidato | None]) -> Primitiva | PlanoDeAlteracao:
    valores = item.model_dump(include={
        "numero_do_dia", "numero_do_dia_destino", "ordem_no_dia", "nome_da_parada", "nome_novo",
        "cidade", "pais", "hora_de_inicio", "hora_de_fim", "nova_ordem",
    })
    candidato = None
    if item.lugar_ref:
        if item.operacao not in ("adicionar_parada", "substituir_lugar"):
            return _pergunta("lugar_ref_invalido", "Só posso usar um lugar pesquisado para incluir ou trocar uma atividade. Qual é o pedido?")
        candidato = resolver(item.lugar_ref)
        if candidato is None:
            nome = (item.nome_da_parada or item.nome_novo or "").strip()
            alvo = f"“{nome}”" if nome else "esse lugar"
            return _pergunta(
                "lugar_desconhecido",
                f"{alvo[0].upper() + alvo[1:] if not nome else alvo} ainda não foi pesquisado no mapa, então ele ainda não pode entrar no roteiro como lugar verificado. "
                f"Quer que eu pesquise {alvo} na cidade da viagem?",
            )
        campo = "nome_da_parada" if item.operacao == "adicionar_parada" else "nome_novo"
        valores[campo] = candidato.nome
        valores["cidade"] = candidato.cidade or valores.get("cidade")
        valores["pais"] = candidato.pais or valores.get("pais")
    try:
        parametros = ParametrosDeAlteracao.model_validate(valores)
    except ValidationError:
        return _pergunta("parametros_invalidos", "Não entendi os horários ou números do pedido. Pode repetir (horário no formato 14:30)?")
    return Primitiva(SaidaDeAlteracao(texto="Alteração em validação.", operacao=item.operacao, parametros=parametros), candidato)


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


def _expandir_deslocar(estado: ContextoDaViagem, item: ItemDeOperacao) -> Expansao | PlanoDeAlteracao:
    dia = _dia_ou_pergunta(estado, item.numero_do_dia)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    referencia = SaidaDeAlteracao(
        texto="x", operacao="alterar_horarios",
        parametros=ParametrosDeAlteracao(numero_do_dia=dia.numero_do_dia, ordem_no_dia=item.ordem_no_dia, nome_da_parada=item.nome_da_parada),
    )
    parada, codigo = _achar_parada(dia, referencia)
    if parada is None:
        return _esclarecer(codigo or "parada_inexistente", referencia, estado, dia)
    if not item.minutos or abs(item.minutos) > 720:
        return _pergunta("minutos_invalidos", "Quantos minutos você quer empurrar o horário (por exemplo, 60 para uma hora mais tarde, -30 para meia hora mais cedo)?")
    if parada.hora_de_inicio is None:
        return _pergunta("parada_sem_horario", f"“{parada.nome_da_parada}” não tem horário definido. Que horário ela deve ter?")
    alvos = sorted((p for p in dia.paradas if p.ordem_no_dia >= parada.ordem_no_dia and p.hora_de_inicio is not None), key=lambda p: p.ordem_no_dia)
    # Empurrando para depois, a última sai primeiro (para antes, a primeira): nenhum passo intermediário se sobrepõe.
    ordem = list(reversed(alvos)) if item.minutos > 0 else alvos
    primitivas = []
    for atividade in ordem:
        inicio = _minutos(atividade.hora_de_inicio) + item.minutos
        fim = None if atividade.hora_de_fim is None else _minutos(atividade.hora_de_fim) + item.minutos
        if inicio < 0 or max(inicio, fim or 0) > _FIM_DO_DIA:
            return _pergunta(
                "atividade_cruza_meia_noite",
                f"Empurrar {abs(item.minutos)} minutos levaria “{atividade.nome_da_parada}” para fora do dia (antes das 00:00 ou depois das 23:59). "
                "Quer um deslocamento menor ou remover alguma atividade do fim do dia?",
            )
        primitivas.append(Primitiva(_saida_horario(dia.numero_do_dia, atividade.ordem_no_dia, inicio, fim), id_do_alvo=atividade.id))
    sentido = "mais tarde" if item.minutos > 0 else "mais cedo"
    return Expansao(
        primitivas,
        f"Empurrar {abs(item.minutos)} minutos {sentido} “{parada.nome_da_parada}” e as {len(alvos) - 1} atividades seguintes do dia {dia.numero_do_dia}.",
        "deslocar_a_partir_de",
    )


def _expandir_chegada(estado: ContextoDaViagem, item: ItemDeOperacao) -> Expansao | PlanoDeAlteracao:
    dia = _dia_ou_pergunta(estado, item.numero_do_dia)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    chegada = _minutos(_ler_hora(item.hora_de_chegada))
    if chegada is None:
        return _pergunta("chegada_sem_horario", f"A que horas você chega no dia {dia.numero_do_dia}? (por exemplo, 15:00)")
    margem = _MARGEM_PADRAO if item.margem_minutos is None else item.margem_minutos
    if not 0 <= margem <= 240:
        return _pergunta("margem_invalida", "A folga entre a chegada e a primeira atividade deve ficar entre 0 e 240 minutos. Qual você prefere?")
    pronto = min(chegada + margem, _FIM_DO_DIA)
    cursor = pronto
    sair: list[ParadaDoContexto] = []
    horarios: list[tuple[ParadaDoContexto, int, int | None, str]] = []
    for atividade in sorted(dia.paradas, key=lambda p: p.ordem_no_dia):
        inicio, fim = _minutos(atividade.hora_de_inicio), _minutos(atividade.hora_de_fim)
        if inicio is None:
            continue
        duracao = None if fim is None else fim - inicio
        tipo = atividade.tipo_da_parada
        if tipo == "chegada":
            if inicio < chegada:
                novo_fim = None if duracao is None else chegada + duracao
                horarios.append((atividade, chegada, novo_fim, f"a chegada é às {_texto_hora(chegada)}"))
                cursor = max(cursor, novo_fim or chegada)
            else:
                cursor = max(cursor, fim if fim is not None else inicio)
            continue
        if inicio >= cursor:
            cursor = max(cursor, fim if fim is not None else inicio)
            continue
        if tipo in _TIPOS_FIXOS:
            novo_fim = None if duracao is None else cursor + duracao
            if max(cursor, novo_fim or 0) > _FIM_DO_DIA:
                return _pergunta("atividade_cruza_meia_noite", f"“{atividade.nome_da_parada}” não cabe depois da chegada sem passar da meia-noite. O que prefere fazer com ela?")
            horarios.append((atividade, cursor, novo_fim, f"só pode começar depois da chegada, às {_texto_hora(cursor)}"))
            cursor = novo_fim or cursor
        elif fim is not None and fim - cursor >= _MENOR_ATIVIDADE:
            horarios.append((atividade, cursor, fim, f"começaria antes da chegada; passa a começar às {_texto_hora(cursor)}"))
            cursor = fim
        else:
            sair.append(atividade)
    if not sair and not horarios:
        return _pergunta(
            "nada_a_ajustar",
            f"O dia {dia.numero_do_dia} já começa depois da chegada às {_texto_hora(chegada)} (com {margem} minutos de folga). Nada precisa mudar. Quer outra folga ou outro horário de chegada?",
        )
    seguintes = sorted(
        (d for d in (estado.proposta.dias if estado.proposta else []) if d.numero_do_dia > dia.numero_do_dia),
        key=lambda d: d.numero_do_dia,
    )
    primitivas: list[Primitiva] = []
    motivo_de_sair = f"não cabe depois da chegada às {_texto_hora(chegada)}"
    for atividade in sair:
        tentados = [d.numero_do_dia for d in seguintes]
        sem_destino = (
            "não há dia seguinte"
            if not tentados
            else f"não coube no mesmo horário nos dias seguintes ({', '.join(map(str, tentados))})"
        )
        remover = Primitiva(
            _saida_remover(dia.numero_do_dia, atividade.ordem_no_dia),
            motivo=f"{motivo_de_sair} e {sem_destino}; será RETIRADA do roteiro",
            id_do_alvo=atividade.id,
        )
        if seguintes and atividade.tipo_da_parada not in _TIPOS_FIXOS:
            # Tenta o dia seguinte, depois os outros, sempre no mesmo horário; só então retira (com o motivo).
            movimentos = [
                Primitiva(
                    SaidaDeAlteracao(
                        texto="x", operacao="transferir_entre_dias",
                        parametros=ParametrosDeAlteracao(
                            numero_do_dia=dia.numero_do_dia, ordem_no_dia=atividade.ordem_no_dia,
                            numero_do_dia_destino=destino.numero_do_dia,
                        ),
                    ),
                    motivo=f"{motivo_de_sair}; vai para o dia {destino.numero_do_dia} no mesmo horário"
                    + (
                        ""
                        if destino is seguintes[0]
                        else f" (não coube nos dias {', '.join(str(d.numero_do_dia) for d in seguintes[: seguintes.index(destino)])})"
                    ),
                    id_do_alvo=atividade.id,
                )
                for destino in seguintes
            ]
            primeiro, *outros = movimentos
            primeiro.alternativas = [*outros, remover]
            primitivas.append(primeiro)
        else:
            primitivas.append(remover)
    # Horários: do último para o primeiro (todos andam para depois).
    for atividade, inicio, fim, motivo in sorted(horarios, key=lambda h: -h[1]):
        primitivas.append(Primitiva(_saida_horario(dia.numero_do_dia, atividade.ordem_no_dia, inicio, fim), motivo=motivo, id_do_alvo=atividade.id))
    return Expansao(
        _ordenar_por_ordem_decrescente(primitivas),
        f"Ajustar o dia {dia.numero_do_dia} para a chegada às {_texto_hora(chegada)}, com {margem} minutos de folga.",
        "ajustar_chegada",
    )


def _ordenar_por_ordem_decrescente(primitivas: list[Primitiva]) -> list[Primitiva]:
    """Retiradas e trocas de dia primeiro, da última atividade para a primeira (a numeração das de trás não muda)."""

    saem = [p for p in primitivas if p.saida.operacao in ("remover_atividade", "transferir_entre_dias")]
    resto = [p for p in primitivas if p not in saem]
    saem.sort(key=lambda p: -(p.saida.parametros.ordem_no_dia or 0))
    return [*saem, *resto]


def _expandir_ritmo(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
) -> Expansao | PlanoDeAlteracao:
    proposta = estado.proposta
    if proposta is None:
        return _pergunta("proposta_ausente", "Não há roteiro para ajustar.")
    if item.nivel is None:
        return _pergunta("ritmo_sem_nivel", "Você quer um roteiro mais tranquilo ou mais movimentado?")
    if item.nivel == "tranquilo":
        return _expandir_tranquilo(estado, item)
    return _expandir_movimentado(estado, item, resolver)


def _prioridade(atividade: ParadaDoContexto) -> tuple[bool, int, int]:
    """Menor primeiro = sai primeiro: lugar não confirmado, depois a mais curta, depois a mais tardia."""

    return (atividade.lugar is not None, _duracao(atividade.hora_de_inicio, atividade.hora_de_fim) or 0, -atividade.ordem_no_dia)


def _expandir_tranquilo(estado: ContextoDaViagem, item: ItemDeOperacao) -> Expansao | PlanoDeAlteracao:
    proposta = estado.proposta
    maximo = _MAXIMO_TRANQUILO_PADRAO if item.maximo_por_dia is None else item.maximo_por_dia
    if not 1 <= maximo <= 6:
        return _pergunta("maximo_invalido", "Quantas atividades principais por dia você quer, de 1 a 6?")
    dias = proposta.dias
    if item.numero_do_dia is not None:
        dia = _dia_ou_pergunta(estado, item.numero_do_dia)
        if isinstance(dia, PlanoDeAlteracao):
            return dia
        dias = [dia]
    pedidos = [texto.strip().casefold() for texto in (item.nomes_a_remover or []) if texto.strip()]
    primitivas: list[Primitiva] = []
    for dia in dias:
        principais = [p for p in dia.paradas if p.tipo_da_parada not in _TIPOS_FORA_DA_CONTA]
        excesso = len(principais) - maximo
        if excesso <= 0:
            continue
        escolhidas: list[ParadaDoContexto] = []
        for pedido in pedidos:
            achadas = [p for p in principais if p.nome_da_parada.strip().casefold() == pedido and p not in escolhidas]
            if len(achadas) == 1 and len(escolhidas) < excesso:
                escolhidas.append(achadas[0])
        faltam = excesso - len(escolhidas)
        if faltam > 0:
            restantes = sorted((p for p in principais if p not in escolhidas), key=_prioridade)
            escolhidas.extend(restantes[:faltam])
        motivo = f"ritmo mais tranquilo: o dia {dia.numero_do_dia} tinha {len(principais)} atividades principais e o limite é {maximo}"
        for atividade in escolhidas:
            primitivas.append(Primitiva(_saida_remover(dia.numero_do_dia, atividade.ordem_no_dia), motivo=motivo, id_do_alvo=atividade.id))
    if not primitivas:
        return _pergunta("nada_a_ajustar", f"Nenhum dia passa de {maximo} atividades principais. O roteiro já é tranquilo nesse critério. Quer um limite menor?")
    return Expansao(
        _ordenar_por_ordem_decrescente_por_dia(primitivas),
        f"Deixar o ritmo mais tranquilo, com até {maximo} atividades principais por dia. Critério de retirada: atividade sem lugar confirmado, depois a mais curta, depois a mais tardia (ou as que você indicou).",
        "ajustar_ritmo",
    )


def _ordenar_por_ordem_decrescente_por_dia(primitivas: list[Primitiva]) -> list[Primitiva]:
    return sorted(
        primitivas,
        key=lambda p: (p.saida.parametros.numero_do_dia or 0, -(p.saida.parametros.ordem_no_dia or 0)),
    )


def _expandir_movimentado(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
) -> Expansao | PlanoDeAlteracao:
    if not item.lugares_refs:
        return _pergunta(
            "ritmo_sem_lugares",
            "Para um roteiro mais movimentado eu incluo lugares verificados no mapa. Quer que eu pesquise opções (por exemplo, bares, museus ou parques) para você escolher?",
        )
    dia = _dia_ou_pergunta(estado, item.numero_do_dia)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    duracao = _DURACAO_PADRAO if item.duracao_minutos is None else item.duracao_minutos
    if not 30 <= duracao <= 240:
        return _pergunta("duracao_invalida", "Cada atividade nova pode durar de 30 a 240 minutos. Quanto você prefere?")
    ocupados = sorted(
        (_minutos(p.hora_de_inicio), (_minutos(p.hora_de_fim) if p.hora_de_fim else _minutos(p.hora_de_inicio) + 60))
        for p in dia.paradas
        if p.hora_de_inicio is not None
    )
    primitivas: list[Primitiva] = []
    for ref in item.lugares_refs[: MAXIMO_DE_OPERACOES]:
        candidato = resolver(ref)
        if candidato is None:
            return _pergunta("lugar_desconhecido", "Não encontrei um dos lugares entre as opções pesquisadas. Qual você quer incluir?")
        inicio = _primeira_folga(ocupados, duracao)
        if inicio is None:
            return _pergunta(
                "sem_horario_livre",
                f"Não há horário livre de {duracao} minutos no dia {dia.numero_do_dia} para incluir “{candidato.nome}”. Quer escolher outro dia ou retirar alguma atividade antes?",
            )
        ocupados = sorted([*ocupados, (inicio, inicio + duracao)])
        parametros = ParametrosDeAlteracao(
            numero_do_dia=dia.numero_do_dia, nome_da_parada=candidato.nome, cidade=candidato.cidade,
            pais=candidato.pais, hora_de_inicio=_hora(inicio), hora_de_fim=_hora(inicio + duracao),
        )
        primitivas.append(
            Primitiva(
                SaidaDeAlteracao(texto="x", operacao="adicionar_parada", parametros=parametros),
                candidato,
                motivo=f"ritmo mais movimentado: horário livre no dia {dia.numero_do_dia}",
            )
        )
    return Expansao(
        primitivas,
        f"Deixar o dia {dia.numero_do_dia} mais movimentado com {len(primitivas)} lugar(es) verificado(s) no mapa, em horários livres.",
        "ajustar_ritmo",
    )


def _primeira_folga(ocupados: list[tuple[int, int]], duracao: int) -> int | None:
    """Primeiro início (múltiplo de 30 min) em que cabe `duracao` com folga das atividades vizinhas."""

    inicio = _JANELA_DO_DIA[0]
    while inicio + duracao <= _JANELA_DO_DIA[1]:
        fim = inicio + duracao
        if all(
            fim + _FOLGA_ENTRE_ATIVIDADES <= o_inicio or inicio >= o_fim + _FOLGA_ENTRE_ATIVIDADES
            for o_inicio, o_fim in ocupados
        ):
            return inicio
        inicio += 30
    return None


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


def _recusa(plano: PlanoDeAlteracao, posicao: int, total: int) -> PlanoDeAlteracao:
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
        pergunta = f"No pedido {posicao} de {total}: {pergunta}"
        plano = plano.model_copy(
            update={"pergunta": pergunta, "resumo": f"{pergunta} Nenhuma alteração foi executada."}
        )
    return plano


def planejar_operacoes(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    resolver: Callable[[str | None], Candidato | None],
) -> ResultadoDoPlano:
    """Valida o plano inteiro, operação a operação, cada uma sobre o estado da anterior. Não grava."""

    if contexto.proposta is None:
        return ResultadoDoPlano(_pergunta("proposta_ausente", "Não há roteiro vigente para alterar."))
    if not itens:
        return ResultadoDoPlano(_pergunta("informacao_insuficiente", "Qual alteração você quer fazer no roteiro?"))
    if len(itens) > MAXIMO_DE_OPERACOES:
        return ResultadoDoPlano(
            _pergunta("muitas_operacoes", f"São mais de {MAXIMO_DE_OPERACOES} mudanças de uma vez. Pode dividir em pedidos menores?")
        )
    estado = contexto
    operacoes: list[OperacaoPlanejada] = []
    candidatos: list[Candidato | None] = []
    avisos: list[str] = []
    impactos: list[str] = []
    cabecalhos: list[str] = []
    tipos: list[str] = []
    so_um_simples = len(itens) == 1 and itens[0].operacao in OPERACOES_SIMPLES
    unico_plano: PlanoDeAlteracao | None = None

    for posicao, item in enumerate(itens, start=1):
        if item.operacao in OPERACOES_SIMPLES:
            primitiva = _primitiva_do_item(item, resolver)
            if isinstance(primitiva, PlanoDeAlteracao):
                return ResultadoDoPlano(_recusa(primitiva, posicao, len(itens)), posicao=posicao, total=len(itens))
            expansao = Expansao([primitiva], "", item.operacao)
        elif item.operacao == "deslocar_a_partir_de":
            expansao = _expandir_deslocar(estado, item)
        elif item.operacao == "ajustar_chegada":
            expansao = _expandir_chegada(estado, item)
        else:
            expansao = _expandir_ritmo(estado, item, resolver)
        if isinstance(expansao, PlanoDeAlteracao):
            return ResultadoDoPlano(_recusa(expansao, posicao, len(itens)), posicao=posicao, total=len(itens))
        if expansao.cabecalho:
            cabecalhos.append(expansao.cabecalho)
        tipos.append(expansao.tipo)
        for primitiva in expansao.primitivas:
            sem_horario = _inclusao_sem_horario(estado, primitiva)
            if sem_horario is not None:
                return ResultadoDoPlano(_recusa(sem_horario, posicao, len(itens)), posicao=posicao, total=len(itens))
            resultado = _planejar_primitiva(estado, primitiva, mensagem if so_um_simples else None)
            if isinstance(resultado, PlanoDeAlteracao):
                return ResultadoDoPlano(_recusa(resultado, posicao, len(itens)), posicao=posicao, total=len(itens))
            operacao, usada, plano_da_operacao, novo_estado = resultado
            unico_plano = plano_da_operacao
            operacoes.append(_com_motivo(operacao, usada.motivo))
            candidatos.append(usada.candidato)
            avisos.extend(aviso for aviso in plano_da_operacao.avisos if aviso not in avisos)
            impactos.extend(i for i in plano_da_operacao.impactos if i != _IMPACTO and i not in impactos)
            estado = novo_estado
            if len(operacoes) > MAXIMO_DE_OPERACOES:
                return ResultadoDoPlano(
                    _pergunta(
                        "muitas_operacoes",
                        f"O pedido resultaria em mais de {MAXIMO_DE_OPERACOES} mudanças. Pode dividir em pedidos menores ou limitar a um dia?",
                    ),
                    posicao=posicao,
                    total=len(itens),
                )

    vai_para_operacoes = not so_um_simples or any(item is not None for item in candidatos)
    if vai_para_operacoes:
        # Este plano será gravado em `operacoes` e executado por `aplicar_varias`, que exige os dias afetados
        # coerentes (ordem cronológica, janelas válidas, sem sobreposição). A mesma conferência roda aqui:
        # o cartão validado não pode dar 409 no botão por causa de um dia que já estava incoerente.
        incoerente = _dia_final_incoerente(estado, operacoes)
        if incoerente is not None:
            return ResultadoDoPlano(incoerente, posicao=len(itens), total=len(itens))
    if so_um_simples and not vai_para_operacoes:
        # Uma operação simples sem lugar de candidato: o plano é exatamente o de sempre (mesmo resumo, impactos e cartão).
        return ResultadoDoPlano(unico_plano, candidatos)

    tipo = tipos[0] if len(itens) == 1 and tipos[0] in INSTRUCOES else "plano_composto"
    if so_um_simples:
        # Uma operação simples com lugar de candidato: o texto é o do plano simples; só a forma de gravação muda.
        return ResultadoDoPlano(unico_plano.model_copy(update={"tipo_do_plano": "plano_composto"}), candidatos)
    cabecalho = " ".join(cabecalhos) if cabecalhos else f"{len(operacoes)} mudanças no roteiro."
    retiradas = [o.nome_da_parada for o in operacoes if o.tipo == "remover_atividade"]
    if retiradas:
        cabecalho += f" Saem do roteiro: {', '.join(retiradas)} (o motivo de cada uma está abaixo)."
        impactos.append(f"{len(retiradas)} atividade(s) serão retiradas do roteiro: {', '.join(retiradas)}.")
    corpo = " ".join(f"{indice}. {operacao.explicacao}" for indice, operacao in enumerate(operacoes, start=1))
    resumo = f"{cabecalho} {corpo}"
    plano = _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=f"{tipo}:{len(operacoes)}",
        resumo=resumo,
        operacoes=operacoes,
        avisos=avisos,
        impactos=[
            _IMPACTO,
            f"São {len(operacoes)} mudanças aplicadas juntas: se alguma não puder ser feita na confirmação, nenhuma é aplicada.",
            *impactos,
        ],
        tipo_do_plano=tipo,
    )
    return ResultadoDoPlano(plano, candidatos)


def _inclusao_sem_horario(estado: ContextoDaViagem, primitiva: Primitiva) -> PlanoDeAlteracao | None:
    """Incluir sem horário (ex.: "à noite") nunca vira parada de horário nulo no fim do dia.

    O período do dia é virar um horário concreto: o modelo deve passá-lo; se não passou, a pergunta traz as folgas
    reais do dia como opções.
    """

    saida = primitiva.saida
    if saida.operacao != "adicionar_parada" or saida.parametros.hora_de_inicio is not None:
        return None
    dia = _dia_ou_pergunta(estado, saida.parametros.numero_do_dia)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    ocupados = sorted(
        (_minutos(p.hora_de_inicio), (_minutos(p.hora_de_fim) if p.hora_de_fim else _minutos(p.hora_de_inicio) + 60))
        for p in dia.paradas
        if p.hora_de_inicio is not None
    )
    opcoes: list[str] = []
    for ancora in (_JANELA_DO_DIA[0], 14 * 60, 19 * 60):
        livres = [(i, f) for i, f in [(a, a + _DURACAO_PADRAO) for a in range(ancora, _JANELA_DO_DIA[1], 30)]
                  if f <= _JANELA_DO_DIA[1] and all(f + _FOLGA_ENTRE_ATIVIDADES <= o_i or i >= o_f + _FOLGA_ENTRE_ATIVIDADES for o_i, o_f in ocupados)]
        if livres:
            texto = f"{_texto_hora(livres[0][0])}–{_texto_hora(livres[0][1])}"
            if texto not in opcoes:
                opcoes.append(texto)
    nome = saida.parametros.nome_da_parada or "o lugar"
    pergunta = f"Que horário você quer para “{nome}” no dia {dia.numero_do_dia}?"
    if opcoes:
        pergunta += f" Há folga em: {'; '.join(opcoes)}."
    return _pergunta("inclusao_sem_horario", pergunta, opcoes)


_FRASE_DA_INCOERENCIA = {
    "cronologia": "ficaria fora da ordem cronológica",
    "horario": "ficaria com atividades de horários sobrepostos",
    "horario_invalido": "teria uma atividade com o horário final antes do inicial",
}


def _dia_final_incoerente(estado: ContextoDaViagem, operacoes: list[OperacaoPlanejada]) -> PlanoDeAlteracao | None:
    """Pergunta se algum dia afetado terminaria incoerente (a mesma regra de `aplicar_varias`), ou `None`."""

    if estado.proposta is None:
        return None
    ids = {operacao.id_do_dia for operacao in operacoes if operacao.id_do_dia is not None}
    destinos = {operacao.numero_do_dia_destino for operacao in operacoes if operacao.numero_do_dia_destino}
    for dia in estado.proposta.dias:
        if dia.id not in ids and dia.numero_do_dia not in destinos:
            continue
        alvo = DiaAlvo(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            paradas=[
                ParadaAlvo(
                    id=p.id, id_do_dia=dia.id, ordem_no_dia=p.ordem_no_dia, nome_da_parada=p.nome_da_parada,
                    cidade=p.cidade, pais=p.pais, id_lugar=None, hora_de_inicio=p.hora_de_inicio, hora_de_fim=p.hora_de_fim,
                )
                for p in dia.paradas
            ],
        )
        try:
            _exigir_dia_coerente(alvo)
        except ExecucaoRecusada as erro:
            frase = _FRASE_DA_INCOERENCIA.get(erro.motivo or "", "ficaria incoerente")
            return _pergunta(
                "dia_incoerente",
                f"Depois dessas mudanças o dia {dia.numero_do_dia} {frase}. "
                "Se os horários atuais do dia já estão assim, ajuste-os antes. Como você prefere resolver?",
            )
    return None


def _com_ordem_atual(estado: ContextoDaViagem, primitiva: Primitiva, id_do_alvo: uuid.UUID | None) -> Primitiva | None:
    """Refaz dia e ordem da atividade alvo no estado vigente (as retiradas anteriores renumeram o dia)."""

    if id_do_alvo is None or estado.proposta is None:
        return primitiva
    for dia in estado.proposta.dias:
        for atividade in dia.paradas:
            if atividade.id == id_do_alvo:
                parametros = primitiva.saida.parametros.model_copy(
                    update={"numero_do_dia": dia.numero_do_dia, "ordem_no_dia": atividade.ordem_no_dia}
                )
                saida = primitiva.saida.model_copy(update={"parametros": parametros})
                return Primitiva(saida, primitiva.candidato, primitiva.motivo, primitiva.alternativas, id_do_alvo)
    return None


def _planejar_primitiva(
    estado: ContextoDaViagem,
    primitiva: Primitiva,
    mensagem: str | None,
):
    """Planeja uma operação simples sobre o estado. Tenta as alternativas se a principal for recusada.

    Devolve `(operacao, primitiva_usada, plano, novo_estado)` ou o plano de recusa.
    """

    ultima: PlanoDeAlteracao | None = None
    for candidata in [primitiva, *primitiva.alternativas]:
        candidata = _com_ordem_atual(estado, candidata, primitiva.id_do_alvo)
        if candidata is None:
            return _pergunta("operacao_recusada", "Uma atividade do pedido não está mais no dia depois das mudanças anteriores. Pode ajustar o pedido?")
        plano = planejar_alteracao(estado, candidata.saida, mensagem, (candidata.candidato,) if candidata.candidato else ())
        if plano.situacao != "validada" or operacao_executavel(plano) is None:
            ultima = ultima or plano
            continue
        operacao = plano.operacoes[0]
        if operacao.tipo == "adicionar_parada":
            operacao = operacao.model_copy(update={"id_da_nova_parada": uuid.uuid4()})
        try:
            novo = aplicar_ao_contexto(estado, operacao)
        except ExecucaoRecusada as erro:
            ultima = ultima or _pergunta("operacao_recusada", f"{erro} Pode ajustar o pedido?")
            continue
        return operacao, candidata, plano, novo
    return ultima or _pergunta("operacao_recusada", "Não consegui montar essa mudança. Pode ajustar o pedido?")


# ---------- guarda: incluir não é substituir ----------

# B4.6. "Inclui o Museu no dia 2 e tira o Passeio" virou, 3 de 3 vezes, remover(Passeio) + substituir(Castelo → Museu):
# o Castelo não foi citado e saía do roteiro. Quem pede só para incluir não pediu para tirar outra parada. A guarda
# roda antes de validar o plano: recusa a operação de remover/substituir uma parada que a pessoa não citou, devolve
# ao modelo o caminho certo (adicionar_parada ou perguntar) e mantém as demais operações do pedido.

_VERBO_DE_INCLUIR = re.compile(
    r"\b(inclu\w*|adicion\w*|acrescent\w*|encaix\w*|coloc\w*|bot[ae]\w*|po(?:e|nha|ho)\b|inser\w*|agend\w*|marc[ae]\w*|"
    r"quero\s+(?:ir|conhecer|visitar)|queria\s+(?:ir|conhecer|visitar))"
)
_VERBO_DE_TIRAR_OU_TROCAR = re.compile(
    r"\b(tir[aeo]\w*|remov\w*|retir\w*|exclu\w*|cancel\w*|apag\w*|elimin\w*|troc\w*|substitu\w*|some\b|sumir|"
    r"no\s+lugar|em\s+vez|ao\s+inves|deix\w*\s+de\s+fora|fora\s+do\s+roteiro|muda\w*\s+(?:o|a)\b)"
)
_ESCOPO_AMPLO = re.compile(
    r"\b(tudo|todas?|todos|inteir[oa]|do\s+zero|refa[zc]\w*|monta\w*\s+de\s+novo|limp[ae]\w*|esvazi\w*|zera\w*)\b"
)
_RITMO_OU_CHEGADA = re.compile(
    r"\b(cheg\w*|pous\w*|voo|atras\w*|corrid\w*|cansad\w*|ritmo|tranquil\w*|leve|leves|puxad\w*|movimentad\w*|"
    r"menos\s+coisa\w*|desembarc\w*)\b"
)
_ORDINAL = re.compile(
    r"\b(primeir[oa]s?|segund[oa]s?|terceir[oa]s?|quart[oa]s?|quint[oa]s?|sext[oa]s?|setim[oa]s?|oitav[oa]s?|"
    r"ultim[oa]s?|penultim[oa]s?)\b(?!\s+dia)|\b(?:parada|atividade|item|passeio|n[ºo°]|numero)\s*\d|\b\d+\s*[ºª°]"
)
_PALAVRAS_SEM_PESO = frozenset(
    {"para", "como", "pela", "pelo", "pelas", "pelos", "entre", "sobre", "visita", "tour", "dos", "das", "uma", "com"}
)


def _normal(texto: str | None) -> str:
    base = unicodedata.normalize("NFKD", (texto or "").casefold())
    return " ".join("".join(c for c in base if not unicodedata.combining(c)).split())


def _citada(nome: str, texto_normal: str) -> bool:
    """Alguma palavra com peso do nome da parada (4+ letras) aparece no texto (inteira ou como radical de 5+ letras)."""

    palavras_do_texto = set(re.findall(r"[a-z0-9]+", texto_normal))
    for palavra in re.findall(r"[a-z0-9]+", _normal(nome)):
        if len(palavra) < 4 or palavra in _PALAVRAS_SEM_PESO:
            continue
        for candidata in palavras_do_texto:
            if candidata == palavra or (len(candidata) >= 5 and len(palavra) >= 5 and (candidata.startswith(palavra[:5]) or palavra.startswith(candidata[:5]))):
                return True
    return False


def _parada_do_item(contexto: ContextoDaViagem, item: ItemDeOperacao) -> ParadaDoContexto | None:
    proposta = contexto.proposta
    if proposta is None:
        return None
    dias = [d for d in proposta.dias if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia]
    if item.numero_do_dia is None and len(proposta.dias) != 1:
        dias = list(proposta.dias)
    alvo = _normal(item.nome_da_parada)
    for dia in dias:
        for parada in dia.paradas:
            if item.ordem_no_dia is not None and parada.ordem_no_dia == item.ordem_no_dia and not alvo:
                return parada
            if alvo and (alvo == _normal(parada.nome_da_parada) or alvo in _normal(parada.nome_da_parada) or _normal(parada.nome_da_parada) in alvo):
                return parada
        if item.ordem_no_dia is not None:
            for parada in dia.paradas:
                if parada.ordem_no_dia == item.ordem_no_dia:
                    return parada
    return None


def guarda_de_troca(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    anteriores: tuple[str, ...] = (),
) -> ResultadoDoPlano | None:
    """Recusa remover/substituir uma parada que a pessoa não citou quando ela só pediu para incluir. None = segue.

    Cita a parada: o nome (palavra com peso), um ordinal ("a segunda", "parada 2"), ou a conversa imediatamente
    anterior (pergunta ou pedido em que a parada já foi nomeada) com um verbo de troca/remoção na mensagem atual.
    Não bloqueia: pedido de ritmo/chegada (`ajustar_*` fazem as retiradas por regra declarada), escopo amplo
    ("tira tudo do dia 2"), mensagem sem verbo de incluir, nem remoção que o número de verbos de tirar/trocar da
    mensagem comporta ("inclui X e tira o almoço" licencia uma retirada pelo tipo, sem o nome).
    """

    texto = _normal(mensagem)
    if not texto or not _VERBO_DE_INCLUIR.search(texto):
        return None
    if any(item.operacao in INSTRUCOES for item in itens):
        return None
    if _ESCOPO_AMPLO.search(texto) or _RITMO_OU_CHEGADA.search(texto):
        return None
    verbos = len(_VERBO_DE_TIRAR_OU_TROCAR.findall(texto))
    contexto_anterior = _normal(" ".join(anteriores))
    ordinal = _ORDINAL.search(texto) is not None
    sem_citacao: list[tuple[int, ItemDeOperacao, ParadaDoContexto]] = []
    citadas = 0
    for posicao, item in enumerate(itens, start=1):
        if item.operacao not in ("remover_atividade", "substituir_lugar"):
            continue
        parada = _parada_do_item(contexto, item)
        if parada is None:
            continue  # o planejador recusa o alvo que não existe
        if _citada(parada.nome_da_parada, texto) or (ordinal and item.ordem_no_dia is not None):
            citadas += 1
        elif verbos and contexto_anterior and _citada(parada.nome_da_parada, contexto_anterior):
            citadas += 1  # a conversa anterior já nomeou a parada e a pessoa respondeu com verbo de troca/remoção
        else:
            sem_citacao.append((posicao, item, parada))
    folga = max(verbos - citadas, 0)
    if len(sem_citacao) <= folga:
        return None
    posicao, item, parada = sem_citacao[folga]
    nome = parada.nome_da_parada
    inclusao = next((i for i in itens if i.operacao in ("adicionar_parada", "substituir_lugar") and (i.nome_da_parada or i.nome_novo)), None)
    novo = (inclusao.nome_novo or inclusao.nome_da_parada) if inclusao is not None and inclusao.operacao == "adicionar_parada" else (item.nome_novo or None)
    novo_texto = novo or "o lugar novo"
    pergunta = f"Você quer trocar {nome} ou encaixar {novo_texto} antes ou depois dele?"
    plano = _pergunta(
        "troca_nao_pedida",
        pergunta,
        [f"Trocar {nome}", f"Encaixar {novo_texto} antes de {nome}", f"Encaixar {novo_texto} depois de {nome}"],
    )
    return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
