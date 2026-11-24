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
    ordem_pedida,
    _achar_parada,
    _esclarecer,
    _plano,
    planejar_alteracao,
)
from app.ia.contexto import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.esclarecimento import _opcoes_de_atividades
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.ia.recomendacoes import Candidato
from app.ia.resumo import montar_resumo_estruturado, resumo_curto
from app.ia.validacao import _compativel as _cidade_compativel
from app.ia.validacao import _normalizar as _normalizar_cidade
from app.ia.validacao import LIMITE_DE_VIZINHANCA_EM_KM, graus_em_km, lugar_verificado_aceito, pontos_localizados
from app.mapas.pesquisa import categoria_aceita
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, _exigir_dia_coerente, aplicar, ordem_cronologica
from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES, operacao_executavel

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
        entendi=f"Você quer empurrar {abs(item.minutos)} minutos {sentido} “{parada.nome_da_parada}” e o que vem depois no dia {dia.numero_do_dia}.",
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
    motivo_de_sair = f"não cabe depois da chegada às {_texto_hora(chegada)}"
    passar = item.se_nao_couber == "passar_para_dia"
    destino_dia: DiaDoContexto | None = None
    if sair and item.se_nao_couber == "manter":
        # A3: "Manter e ajustar a chegada" tem caminho real: o servidor diz até que horas a pessoa precisa chegar
        # para nada mudar e pergunta o novo horário (não repete a pergunta das opções, não prepara plano).
        primeiro = min(_minutos(a.hora_de_inicio) or 0 for a in sair)
        limite = max(primeiro - margem, 0)
        return _pergunta(
            "chegada_novo_horario",
            f"Para manter tudo como está, a chegada no dia {dia.numero_do_dia} teria de ser até as {_texto_hora(limite)} "
            f"(com {margem} minutos de folga). A que horas você consegue chegar?",
        )
    adaptar = item.se_nao_couber == "adaptar"
    if adaptar and len(sair) <= _MAXIMO_DE_RETIRADAS_AO_ADAPTAR:
        item = item.model_copy(update={"se_nao_couber": "retirar"})
    elif adaptar:
        item = item.model_copy(update={"se_nao_couber": None})
    if sair and item.se_nao_couber is None and seguintes:
        # D1: mudar de dia só com consentimento. Retirar também é perguntado, porque a pessoa pode preferir
        # passar a atividade para o dia seguinte ou mudar a chegada. Sem dia seguinte só resta retirar.
        nomes = ", ".join(f"“{a.nome_da_parada}”" for a in sair[:3]) + (f" e mais {len(sair) - 3}" if len(sair) > 3 else "")
        verbo = "não cabe" if len(sair) == 1 else "não cabem"
        return _pergunta(
            "chegada_atividade_nao_cabe",
            f"Com a chegada às {_texto_hora(chegada)}, {nomes} {verbo} no dia {dia.numero_do_dia}. O que você prefere?",
            ["Retirar do roteiro", f"Passar para o dia {seguintes[0].numero_do_dia}", "Manter e mudar o horário de chegada"],
        )
    if sair and passar:
        if not seguintes:
            return _pergunta("dia_inexistente", f"Não há dia depois do dia {dia.numero_do_dia} para receber a atividade. Quer retirá-la do roteiro?", ["Retirar do roteiro"])
        possiveis = ", ".join(str(d.numero_do_dia) for d in seguintes)
        destino_dia = next((d for d in seguintes if d.numero_do_dia == item.numero_do_dia_destino), None)
        if destino_dia is None:
            # M1: destino ausente ou inválido (inexistente ou anterior ao dia da chegada) nunca cai no dia seguinte.
            return _pergunta(
                "dia_inexistente",
                f"Para qual dia você quer passar? Depois do dia {dia.numero_do_dia}, tenho o(s) dia(s) {possiveis}.",
                [f"Passar para o dia {d.numero_do_dia}" for d in seguintes],
            )
    primitivas: list[Primitiva] = []
    for atividade in sair:
        if destino_dia is not None and atividade.tipo_da_parada not in _TIPOS_FIXOS:
            primitivas.append(
                Primitiva(
                    SaidaDeAlteracao(
                        texto="x", operacao="transferir_entre_dias",
                        parametros=ParametrosDeAlteracao(
                            numero_do_dia=dia.numero_do_dia, ordem_no_dia=atividade.ordem_no_dia,
                            numero_do_dia_destino=destino_dia.numero_do_dia,
                        ),
                    ),
                    motivo=f"{motivo_de_sair}; passa para o dia {destino_dia.numero_do_dia} no mesmo horário, a seu pedido",
                    id_do_alvo=atividade.id,
                )
            )
        else:
            porque = (
                ("você pediu para adaptar o dia" if adaptar else "você escolheu retirar")
                if item.se_nao_couber == "retirar"
                else "não há dia seguinte"
            )
            primitivas.append(
                Primitiva(
                    _saida_remover(dia.numero_do_dia, atividade.ordem_no_dia),
                    motivo=f"{motivo_de_sair} e {porque}; será RETIRADA do roteiro",
                    id_do_alvo=atividade.id,
                )
            )
    # Horários: do último para o primeiro (todos andam para depois).
    for atividade, inicio, fim, motivo in sorted(horarios, key=lambda h: -h[1]):
        primitivas.append(Primitiva(_saida_horario(dia.numero_do_dia, atividade.ordem_no_dia, inicio, fim), motivo=motivo, id_do_alvo=atividade.id))
    if sair:
        # A4: o motivo explica uma vez, sem repetir os nomes (eles aparecem em `afetadas`).
        motivo_curto = f"Não cabem depois da chegada às {_texto_hora(chegada)}." if len(sair) > 1 else f"Não cabe depois da chegada às {_texto_hora(chegada)}."
    else:
        motivo_curto = "O que começaria antes da chegada passa a começar depois dela."
    return Expansao(
        _ordenar_por_ordem_decrescente(primitivas),
        f"Ajustar o dia {dia.numero_do_dia} para a chegada às {_texto_hora(chegada)}, com {margem} minutos de folga.",
        "ajustar_chegada",
        entendi=f"Você chega no dia {dia.numero_do_dia} às {_texto_hora(chegada)}.",
        motivo=motivo_curto,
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
        entendi=f"Você quer um roteiro mais tranquilo, com até {maximo} atividades principais por dia.",
        motivo=f"Tiramos o que passava de {maximo} por dia: primeiro o que não tem local confirmado, depois o mais curto (ou o que você indicou).",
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
        entendi=f"Você quer o dia {dia.numero_do_dia} mais movimentado.",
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


# ---------- B14: D19 (referência ao estado original), D20 (período dito) e D21 (refeição em horário incomum) ----------

_PERIODOS = {"manha": (6 * 60, 12 * 60), "tarde": (12 * 60, 18 * 60), "noite": (18 * 60, 24 * 60)}
_NOME_DO_PERIODO = {"manha": "de manhã", "tarde": "à tarde", "noite": "à noite"}
_DIT_MANHA = re.compile(r"\b(?:de|pela|na|a|para\s+a|no\s+comeco\s+da)\s+manha\b|\bcedinho\b")
_DIT_TARDE = re.compile(r"(?<!mais )\b(?:de|pela|na|a|para\s+a)\s+tarde\b(?!\s+demais)")
_DIT_NOITE = re.compile(r"\b(?:de|pela|na|a|para\s+a)\s+noite\b")
_FOLGA_DO_PERIODO = 15


def periodo_dito(mensagem: str | None) -> str | None:
    """"de manhã", "à tarde" ou "à noite" dito pela pessoa; `None` se não disse ou se disse mais de um (ambíguo)."""

    texto = _normal(mensagem)
    achados = {
        nome for nome, padrao in (("manha", _DIT_MANHA), ("tarde", _DIT_TARDE), ("noite", _DIT_NOITE)) if padrao.search(texto)
    }
    return next(iter(achados)) if len(achados) == 1 else None


_ORACAO_DE_CHEGADA = re.compile(r"\b(?:chego|chegamos|chegar|chegada|chegando|pouso|pousamos|pousar|voo)\b")


def _periodo_do_item(
    mensagem: str | None,
    item: ItemDeOperacao,
    candidato: Candidato | None,
    inclusoes: int,
    itens: list[ItemDeOperacao] | None = None,
    contexto: ContextoDaViagem | None = None,
    resolver: Callable[[str | None], Candidato | None] | None = None,
) -> str | None:
    """D20/B15/B16/B18: a quem o período dito pertence. Vale para o item cujo nome (lugar escolhido, atividade citada ou nome
    novo) aparece na mesma oração. Com UM item de inclusão/troca e a oração do período sem nome algum, é dele. Oração que cita
    a atividade de OUTRO item, ou qualquer outra atividade do roteiro ("…e o jantar fica de noite", "o Castelo continua de
    manhã"), ou a chegada da pessoa ("chego de manhã") nunca contamina a inclusão/troca."""

    nomes = [n for n in (candidato.nome if candidato is not None else None, item.nome_da_parada, item.nome_novo) if n]
    def _nomes_do(o: ItemDeOperacao) -> list[str | None]:
        escolhido = resolver(o.lugar_ref) if resolver is not None and o.lugar_ref else None  # B19: o lugar escolhido do outro item
        return [o.nome_da_parada, o.nome_novo, escolhido.nome if escolhido is not None else None]

    outros = [n for o in (itens or []) if o is not item for n in _nomes_do(o) if n and n not in nomes]
    if contexto is not None and contexto.proposta is not None:
        outros += [p.nome_da_parada for d in contexto.proposta.dias for p in d.paradas if p.nome_da_parada and p.nome_da_parada not in nomes]
    # B19: divide o texto ACENTUADO: o verbo "é" ("o voo é à noite") não pode virar o conectivo "e" e separar o sujeito do período.
    oracoes = [(_normal(o), periodo_dito(o)) for o in _CLAUSULAS.split((mensagem or "").casefold())]
    com_periodo = [(oracao, periodo) for oracao, periodo in oracoes if periodo is not None and not _ORACAO_DE_CHEGADA.search(oracao)]
    for oracao, periodo in com_periodo:
        # B20: o nome só conta fora da referência ("Taberna à noite depois do museu": o museu é referência, não o dono do período)
        if any(_citada(nome, _sem_referencias(oracao)) for nome in nomes):
            return periodo
    if inclusoes <= 1 and len(com_periodo) == 1:
        oracao, periodo = com_periodo[0]
        # B19: "antes do Castelo", "depois do jantar", "até…", "entre…" citam uma REFERÊNCIA de horário, não outra atividade.
        return None if any(_citada(nome, _sem_referencias(oracao)) for nome in outros) else periodo
    if inclusoes > 1:
        # B19: oração do período sem nome nenhum ("…, de manhã antes do Castelo", "põe ele de manhã") herda o item da
        # oração anterior que citou algum item da mensagem; vale só se esse for este item.
        ultimo_era_meu = False
        for oracao, periodo in oracoes:
            citados_meus = any(_citada(nome, _sem_referencias(oracao)) for nome in nomes)
            citados_de_outros = any(_citada(nome, _sem_referencias(oracao)) for nome in outros)
            if periodo is not None and not _ORACAO_DE_CHEGADA.search(oracao) and not citados_meus and not citados_de_outros:
                if ultimo_era_meu:
                    return periodo
                continue
            if citados_meus or citados_de_outros:
                ultimo_era_meu = citados_meus
    return None  # sem oração clara: nada é aplicado (lado seguro)


_REFERENCIA_DE_HORARIO = re.compile(r"\b(?:antes|depois|apos|ate|entre)\b.*$")


def _sem_referencias(oracao: str) -> str:
    """Tira da oração o trecho que começa em "antes de/depois de/após/até/entre": o que vem ali é referência de horário."""

    return _REFERENCIA_DE_HORARIO.sub("", oracao)


def _folga_no_periodo(ocupados: list[tuple[int, int]], duracao: int, periodo: str) -> int | None:
    """Primeiro início (de 30 em 30 min) dentro do período, na janela útil do dia, sem cruzar atividade (folga de 15 min)."""

    inicio_do_periodo, fim_do_periodo = _PERIODOS[periodo]
    inicio = max(inicio_do_periodo, _JANELA_DO_DIA[0])
    limite = min(fim_do_periodo, _JANELA_DO_DIA[1])
    while inicio + duracao <= limite:
        fim = inicio + duracao
        if all(fim + _FOLGA_DO_PERIODO <= o_i or inicio >= o_f + _FOLGA_DO_PERIODO for o_i, o_f in ocupados):
            return inicio
        inicio += 30
    return None


def _janela_da_operacao(operacao: OperacaoPlanejada, novo_estado: ContextoDaViagem) -> tuple[int, int] | None:
    """Janela (início, fim) em minutos da atividade que a operação incluiu ou trocou, ou `None`."""

    if operacao.tipo == "adicionar_parada":
        ini, fim = _minutos(operacao.hora_de_inicio), _minutos(operacao.hora_de_fim)
        return None if ini is None else (ini, fim if fim is not None else ini + _DURACAO_PADRAO)
    if operacao.tipo == "substituir_lugar" and novo_estado.proposta is not None:
        for dia in novo_estado.proposta.dias:
            for p in dia.paradas:
                if p.id == operacao.id_da_parada and p.hora_de_inicio is not None:
                    ini, fim = _minutos(p.hora_de_inicio), _minutos(p.hora_de_fim)
                    return ini, fim if fim is not None else ini + _DURACAO_PADRAO
    return None


def _ocupados_sem(novo_estado: ContextoDaViagem, numero_do_dia: int | None, ignorar: uuid.UUID | None) -> list[tuple[int, int]]:
    if novo_estado.proposta is None:
        return []
    for dia in novo_estado.proposta.dias:
        if dia.numero_do_dia == numero_do_dia:
            return [
                (_minutos(p.hora_de_inicio), _minutos(p.hora_de_fim) if p.hora_de_fim else _minutos(p.hora_de_inicio) + 60)
                for p in dia.paradas
                if p.id != ignorar and p.hora_de_inicio is not None
            ]
    return []


_REFEICOES = (
    ("almoço", ("almoco",), (11 * 60, 15 * 60)),
    ("jantar", ("jantar",), (18 * 60, 23 * 60)),
    ("café da manhã", ("cafe da manha",), (6 * 60, 10 * 60 + 30)),
)


_NAO_E_REFEICAO = re.compile(r"\b(lanche|brunch|cafeteria|padaria|doceria|sorvet\w*|sobremesa|confeitaria|drinks?|pub|bar)\b|\bcafe\b(?!\s+da\s+manha)")
_PEDIU_FORA_DO_COMUM = re.compile(r"\b(tardio|tardinho|cedo|cedinho|tarde)\b")


def _pediu_horario_incomum(mensagem: str | None, chaves: tuple[str, ...]) -> bool:
    """"almoço tardio", "jantar cedo", "café tarde": a pessoa pediu a refeição fora do horário comum (na mesma oração)."""

    chaves = (*chaves, "cafe") if "cafe da manha" in chaves else chaves  # "café tarde" = café da manhã tarde
    for oracao in _CLAUSULAS.split(_normal(mensagem)):
        if _PEDIU_FORA_DO_COMUM.search(oracao) and (not chaves or any(chave in oracao for chave in chaves)):
            return True
    return False


def aviso_de_refeicao(
    nome: str | tuple[str, ...] | list[str],
    janela: tuple[int, int] | None,
    *,
    tipo: str | None = None,
    mensagem: str | None = None,
) -> str | None:
    """D21: almoço fora de 11–15h, jantar fora de 18–23h, café da manhã fora de 6–10:30 gera aviso curto (não bloqueia).

    B15: (a) refeição pedida explicitamente fora do comum ("almoço tardio", "jantar cedo") não gera aviso; (b) a refeição
    também é reconhecida pelo TIPO restaurante quando o nome não diz (troca do jantar por "Taberna da Rua": vale o nome
    da atividade trocada, que vem em `nome`; sem nome de refeição, restaurante fora de qualquer janela de refeição
    avisa); (c) lanche, brunch, café, padaria, bar e afins não são refeição.
    """

    if janela is None:
        return None
    nomes = [nome] if isinstance(nome, str) else list(nome)
    normais = [_normal(n) for n in nomes if n]
    for normal in normais:
        for rotulo, chaves, (cedo, tarde) in _REFEICOES:
            if any(chave in normal for chave in chaves):
                if cedo <= janela[0] <= tarde or _pediu_horario_incomum(mensagem, chaves):
                    return None
                return (
                    f"“{nomes[normais.index(normal)]}” ficaria às {_texto_hora(janela[0])}, fora do horário comum de {rotulo} "
                    f"({_texto_hora(cedo)}–{_texto_hora(tarde)}). Confira antes de confirmar."
                )
    if tipo == "restaurante" and normais and not any(_NAO_E_REFEICAO.search(n) for n in normais):
        if any(cedo <= janela[0] <= tarde for _r, _c, (cedo, tarde) in _REFEICOES) or _pediu_horario_incomum(mensagem, ()):
            return None
        return (
            f"“{nomes[0]}” ficaria às {_texto_hora(janela[0])}, fora dos horários comuns de refeição "
            "(café 06:00–10:30, almoço 11:00–15:00, jantar 18:00–23:00). Confira antes de confirmar."
        )
    return None


def _alvo_unico_no_original(contexto: ContextoDaViagem, item: ItemDeOperacao) -> ParadaDoContexto | None:
    """D19: a atividade citada pelo nome no dia do item, no estado ORIGINAL, quando só uma bate."""

    if contexto.proposta is None or not item.nome_da_parada:
        return None
    alvo = _normal(item.nome_da_parada)
    dias = [d for d in contexto.proposta.dias if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia]
    achadas = [p for d in dias for p in d.paradas if _normal(p.nome_da_parada) == alvo or alvo in _normal(p.nome_da_parada) or _normal(p.nome_da_parada) in alvo]
    return achadas[0] if len(achadas) == 1 else None


# ---------- R-2: reordenar atividades do dia (troca de faixas de horário) ----------


def _expandir_reordenacao(estado: ContextoDaViagem, item: ItemDeOperacao) -> Expansao | PlanoDeAlteracao | None:
    """"Coloca o almoço antes do museu": a nova ordem vira troca de faixas de horário, sem pedir dado à pessoa.

    Se a ordem pedida já é a cronológica, devolve `None` (o planejador de `reorganizar_sequencia` só renumera). Senão,
    cada atividade mantém a SUA duração e ocupa as faixas de início do dia na nova ordem, sem sobreposição. As
    operações saem numa sequência que nunca cruza horários no meio do plano (com uma parada provisória no fim do dia
    quando duas atividades trocam de lugar). Atividade sem horário impede o cálculo: volta ao planejador de sempre.
    """

    saida = SaidaDeAlteracao(
        texto="x", operacao="reorganizar_sequencia",
        parametros=ParametrosDeAlteracao(
            numero_do_dia=item.numero_do_dia, nome_da_parada=item.nome_da_parada,
            ordem_no_dia=item.ordem_no_dia, nova_ordem=item.nova_ordem,
        ),
    )
    try:
        dia, completa, recusa = ordem_pedida(estado, saida)
    except ValidationError:
        return None
    if recusa is not None or dia is None or completa is None:
        return None  # a recusa/pergunta é a do planejador de sempre
    por_ordem = {p.ordem_no_dia: p for p in dia.paradas}
    paradas = [por_ordem[n] for n in sorted(por_ordem)]
    if any(p.hora_de_inicio is None for p in paradas):
        return None
    if ordem_cronologica([por_ordem[n].hora_de_inicio for n in completa]):
        return None
    atuais = {p.id: (_minutos(p.hora_de_inicio), _minutos(p.hora_de_fim)) for p in paradas}
    duracao = {p.id: ((fim - ini) if fim is not None and fim > ini else 60) for p, (ini, fim) in zip(paradas, [atuais[p.id] for p in paradas])}
    faixas = sorted(ini for ini, _ in atuais.values())
    alvo: dict[uuid.UUID, tuple[int, int]] = {}
    fim_anterior = 0
    for posicao, numero in enumerate(completa):
        parada = por_ordem[numero]
        inicio = max(faixas[posicao], fim_anterior)
        # D21: a refeição não vai para antes do seu horário comum quando dá para esperar (a outra atividade cede o lugar).
        for _rotulo, chaves, (cedo, _tarde) in _REFEICOES:
            if any(chave in _normal(parada.nome_da_parada) for chave in chaves):
                inicio = max(inicio, cedo)
        fim = inicio + duracao[parada.id]
        if fim > _FIM_DO_DIA:
            return _pergunta(
                "atividade_cruza_meia_noite",
                f"Na nova ordem, “{parada.nome_da_parada}” passaria da meia-noite. Quer tirar alguma atividade do dia {dia.numero_do_dia}?",
            )
        alvo[parada.id] = (inicio, fim)
        fim_anterior = fim + (_FOLGA_ENTRE_ATIVIDADES if False else 0)
    # Ordem de aplicação sem cruzar horários no meio: aplica quem cabe na faixa livre; no impasse, estaciona uma.
    atual = {pid: (ini, fim if fim is not None else ini + duracao[pid]) for pid, (ini, fim) in atuais.items()}
    nomes = {p.id: p for p in paradas}
    pendentes = [pid for pid, janela in alvo.items() if janela != atual[pid]]
    ordem_de_aplicacao: list[tuple[uuid.UUID, tuple[int, int]]] = []

    def livre(pid: uuid.UUID, janela: tuple[int, int]) -> bool:
        return all(not (janela[0] < f and i < janela[1]) for outro, (i, f) in atual.items() if outro != pid)

    for _ in range(4 * len(paradas) + 2):
        if not pendentes:
            break
        proximo = next((pid for pid in pendentes if livre(pid, alvo[pid])), None)
        if proximo is not None:
            atual[proximo] = alvo[proximo]
            ordem_de_aplicacao.append((proximo, alvo[proximo]))
            pendentes.remove(proximo)
            continue
        # Impasse (troca): estaciona a primeira pendente depois de tudo o que existe no dia.
        fim_do_dia_atual = max(f for _, f in atual.values()) + 15

        def libera_alguem(candidato: uuid.UUID) -> bool:
            guardada = atual[candidato]
            atual[candidato] = (fim_do_dia_atual, fim_do_dia_atual + duracao[candidato])
            ok = any(q != candidato and livre(q, alvo[q]) for q in pendentes)
            atual[candidato] = guardada
            return ok

        pid = next((c for c in pendentes if libera_alguem(c)), pendentes[0])
        ini = fim_do_dia_atual
        janela = (ini, ini + duracao[pid])
        if janela[1] > _FIM_DO_DIA:
            return _pergunta("atividade_cruza_meia_noite", f"Não consegui reorganizar o dia {dia.numero_do_dia} sem passar da meia-noite. Quer tirar alguma atividade?")
        atual[pid] = janela
        ordem_de_aplicacao.append((pid, janela))
    if pendentes:
        return None
    # A última aplicação de cada atividade é a final; operações provisórias ficam, mas o resultado é o alvo.
    primitivas = [
        Primitiva(_saida_horario(dia.numero_do_dia, nomes[pid].ordem_no_dia, janela[0], janela[1]), id_do_alvo=pid)
        for pid, janela in ordem_de_aplicacao
    ]
    if len(primitivas) > MAXIMO_DE_OPERACOES:
        return None
    quem = [por_ordem[n].nome_da_parada for n in completa]
    return Expansao(
        primitivas,
        f"Reordenar o dia {dia.numero_do_dia}.",
        "reorganizar_sequencia",
        entendi=f"Você quer reordenar o dia {dia.numero_do_dia}: {', '.join(quem[:3])}{'…' if len(quem) > 3 else ''}.",
        motivo="Reordenar muda os horários: cada atividade mantém a duração e ocupa as faixas do dia na nova ordem.",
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


def _com_a_atividade_citada(
    plano: PlanoDeAlteracao, contexto: ContextoDaViagem, estado: ContextoDaViagem, item: ItemDeOperacao
) -> PlanoDeAlteracao:
    """D19: a pergunta de ambiguidade inclui a atividade que a pessoa citou (do estado original), nunca só as outras."""

    if not item.nome_da_parada or contexto.proposta is None:
        return plano
    alvo = _normal(item.nome_da_parada)
    if any(alvo in _normal(o) for o in plano.opcoes):
        return plano  # a citada já está entre as opções
    citadas = [
        (d, p)
        for d in contexto.proposta.dias
        if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia
        for p in d.paradas
        if alvo in _normal(p.nome_da_parada) or _normal(p.nome_da_parada) in alvo
    ]
    if not citadas:
        return plano
    dia = citadas[0][0]
    opcoes = _opcoes_de_atividades(dia, [p for _d, p in citadas]) + [o for o in plano.opcoes if o not in {*_opcoes_de_atividades(dia, [p for _d, p in citadas])}]
    pergunta = f"Qual atividade você quer dizer? {'; '.join(f'{i}. {o}' for i, o in enumerate(opcoes, start=1))}."
    return plano.model_copy(update={"pergunta": pergunta, "opcoes": opcoes, "resumo": f"{pergunta} Nenhuma alteração foi executada."})


def _rotulo_do_item(item: ItemDeOperacao, resolver: Callable[[str | None], Candidato | None]) -> str:
    """Descrição curta, em português, do pedido (para a pergunta dizer DO QUE fala, sem "pedido 2 de 2")."""

    candidato = resolver(item.lugar_ref) if item.lugar_ref else None
    nome = (candidato.nome if candidato is not None else None) or item.nome_da_parada or item.nome_novo
    if item.operacao == "adicionar_parada":
        return f"incluir {nome}" if nome else "incluir o lugar"
    if item.operacao == "remover_atividade":
        return f"tirar {item.nome_da_parada}" if item.nome_da_parada else "tirar a atividade"
    if item.operacao == "substituir_lugar":
        return f"trocar {item.nome_da_parada} por {nome}" if item.nome_da_parada and nome else "trocar o lugar"
    if item.operacao == "alterar_horarios":
        return f"mudar o horário de {item.nome_da_parada}" if item.nome_da_parada else "mudar o horário"
    if item.operacao == "transferir_entre_dias":
        return f"passar {item.nome_da_parada or 'a atividade'} para o dia {item.numero_do_dia_destino}"
    if item.operacao == "reorganizar_sequencia":
        return f"reordenar o dia {item.numero_do_dia}" if item.numero_do_dia else "reordenar o dia"
    if item.operacao == "ajustar_chegada":
        return "a chegada"
    if item.operacao == "ajustar_saida":
        return "a saída"
    if item.operacao == "definir_hospedagem":
        return f"trocar a hospedagem para {nome}" if nome else "trocar a hospedagem"
    if item.operacao in ("definir_aeroporto_chegada", "definir_aeroporto_saida"):
        quando = "de chegada" if item.operacao == "definir_aeroporto_chegada" else "de saída"
        return f"definir o aeroporto {quando}"
    if item.operacao == "deslocar_a_partir_de":
        return "empurrar os horários"
    return "o ritmo do roteiro"


def _pergunta_de_sobreposicao(
    estado: ContextoDaViagem, primitiva: Primitiva, resolver: Callable[[str | None], Candidato | None]
) -> PlanoDeAlteracao | None:
    """R-5: "o horário cruza outra atividade" vira pergunta que diz o quê, com quem cruza e onde há folga."""

    parametros = primitiva.saida.parametros
    dia = _dia_ou_pergunta(estado, parametros.numero_do_dia)
    inicio, fim = _minutos(parametros.hora_de_inicio), _minutos(parametros.hora_de_fim)
    if isinstance(dia, PlanoDeAlteracao) or inicio is None or fim is None:
        return None
    alvo = primitiva.id_do_alvo
    cruzam = [
        p for p in dia.paradas
        if p.id != alvo and p.hora_de_inicio is not None and p.hora_de_fim is not None
        and inicio < _minutos(p.hora_de_fim) and _minutos(p.hora_de_inicio) < fim
    ]
    if not cruzam:
        return None
    do_alvo = next((p.nome_da_parada for p in dia.paradas if p.id == alvo), None) if alvo is not None else None
    nome = (primitiva.candidato.nome if primitiva.candidato is not None else None) or parametros.nome_da_parada or do_alvo or "essa atividade"
    com = "; ".join(f"“{p.nome_da_parada}” ({_texto_hora(_minutos(p.hora_de_inicio))}–{_texto_hora(_minutos(p.hora_de_fim))})" for p in cruzam[:2])
    folgas = _folgas_do_dia(dia)
    pergunta = f"Às {_texto_hora(inicio)}–{_texto_hora(fim)}, “{nome}” cruza {com} no dia {dia.numero_do_dia}."
    pergunta += f" Há folga em: {'; '.join(folgas)}. Qual horário você prefere?" if folgas else " Qual outro horário você prefere?"
    return _pergunta("horarios_sobrepostos", pergunta, folgas)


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
    entendimentos: list[str] = []
    motivos: list[str] = []
    tipos: list[str] = []
    so_um_simples = len(itens) == 1 and itens[0].operacao in OPERACOES_SIMPLES
    unico_plano: PlanoDeAlteracao | None = None
    reordenou = False
    ampliou = False  # D20 acrescentou uma operação de horário: deixa de ser "uma operação simples"
    consumidas: set[uuid.UUID] = set()  # D19: atividades que uma operação anterior do plano já retirou/trocou
    inclusoes = sum(1 for i in itens if i.operacao in ("adicionar_parada", "substituir_lugar"))
    avisos_de_periodo: list[str] = []  # B16: o aviso de período também fica visível no resumo/fala do cartão
    ausentes: list[str] = []  # Tarefa 12: dado que a pessoa ainda não deu (ex.: hora do voo); o cartão sai mesmo assim

    for posicao, item in enumerate(itens, start=1):
        if item.operacao == "reorganizar_sequencia" and (reordenacao := _expandir_reordenacao(estado, item)) is not None:
            expansao = reordenacao
            reordenou = True
        elif item.operacao in OPERACOES_SIMPLES:
            primitiva = _primitiva_do_item(item, resolver)
            if isinstance(primitiva, PlanoDeAlteracao):
                return ResultadoDoPlano(_recusa(primitiva, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            expansao = Expansao([primitiva], "", item.operacao)
        elif item.operacao == "deslocar_a_partir_de":
            expansao = _expandir_deslocar(estado, item)
        elif item.operacao == "ajustar_chegada":
            expansao = _com_hora_da_chegada(estado, item, _expandir_chegada(estado, item))
        elif item.operacao == "ajustar_saida":
            expansao = _expandir_saida(estado, item, resolver)
        elif item.operacao in OPERACOES_NOVAS:
            expansao = _expandir_nova(estado, item, resolver, mensagem)
        else:
            expansao = _expandir_ritmo(estado, item, resolver)
        if isinstance(expansao, PlanoDeAlteracao):
            return ResultadoDoPlano(_recusa(expansao, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
        if expansao.cabecalho:
            cabecalhos.append(expansao.cabecalho)
        avisos.extend(aviso for aviso in expansao.avisos if aviso not in avisos)
        if expansao.entendi:
            entendimentos.append(expansao.entendi)
        if expansao.motivo:
            motivos.append(expansao.motivo)
        tipos.append(expansao.tipo)
        for primitiva in expansao.primitivas:
            if item.operacao in ("remover_atividade", "substituir_lugar", "alterar_horarios", "transferir_entre_dias") and primitiva.id_do_alvo is None:
                alvo_original = _alvo_unico_no_original(contexto, item)
                if alvo_original is not None:
                    if item.operacao == "remover_atividade" and alvo_original.id in consumidas:
                        # D19: "troca o Passeio pelo Museu e tira o Passeio": a troca já retirou o Passeio. Não é erro nem
                        # ambiguidade: o pedido está atendido, e remover agora tiraria o Museu que acabou de entrar.
                        continue
                    primitiva.id_do_alvo = alvo_original.id
            era_sem_horario = primitiva.saida.operacao == "adicionar_parada" and primitiva.saida.parametros.hora_de_inicio is None
            sem_horario = _inclusao_sem_horario(estado, primitiva)
            if sem_horario is not None:
                return ResultadoDoPlano(_recusa(sem_horario, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            if era_sem_horario and primitiva.saida.parametros.hora_de_inicio is not None:
                parametros = primitiva.saida.parametros
                aviso = (
                    f"Você não disse o horário: usei a única folga do dia ({parametros.hora_de_inicio.strftime('%H:%M')}–"
                    f"{parametros.hora_de_fim.strftime('%H:%M')}). Confira no cartão."
                )
                if aviso not in avisos:
                    avisos.append(aviso)
            resultado = _planejar_primitiva(estado, primitiva, mensagem if so_um_simples else None)
            if isinstance(resultado, PlanoDeAlteracao):
                if resultado.codigo in ("parada_inexistente", "referencia_ambigua"):
                    resultado = _com_a_atividade_citada(resultado, contexto, estado, item)
                if resultado.codigo == "horarios_sobrepostos" and not resultado.pergunta:
                    detalhada = _pergunta_de_sobreposicao(estado, primitiva, resolver)
                    resultado = detalhada or resultado
                if item.operacao == "ajustar_chegada" and item.se_nao_couber == "passar_para_dia" and not resultado.pergunta:
                    resultado = _pergunta(
                        "chegada_destino_ocupado",
                        f"Não consegui passar para o dia {item.numero_do_dia_destino or 'seguinte'}: o horário cruza outra atividade de lá. "
                        "Prefere retirar do roteiro ou escolher outro dia?",
                        ["Retirar do roteiro", "Escolher outro dia"],
                    )
                return ResultadoDoPlano(_recusa(resultado, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            operacao, usada, plano_da_operacao, novo_estado = resultado
            if operacao.tipo in ("remover_atividade", "substituir_lugar") and operacao.id_da_parada is not None:
                consumidas.add(operacao.id_da_parada)
            unico_plano = plano_da_operacao
            ausentes.extend(a for a in plano_da_operacao.informacoes_ausentes if a not in ausentes)
            operacoes.append(_com_motivo(operacao, usada.motivo))
            candidatos.append(usada.candidato)
            avisos.extend(aviso for aviso in plano_da_operacao.avisos if aviso not in avisos)
            impactos.extend(i for i in plano_da_operacao.impactos if i != _IMPACTO and i not in impactos)
            estado_antes = estado
            estado = novo_estado
            # D20: período dito ("de manhã") é respeitado na inclusão/troca: ajusta para faixa livre do período ou avisa.
            # B15: o período vale só para o item da mesma oração (ou para o único item de inclusão/troca da mensagem).
            periodo = _periodo_do_item(mensagem, item, usada.candidato, inclusoes, itens, contexto, resolver) if item.operacao in ("adicionar_parada", "substituir_lugar") else None
            if periodo is not None:
                janela = _janela_da_operacao(operacao, estado)
                faixa = _PERIODOS[periodo]
                if janela is not None and not faixa[0] <= janela[0] < faixa[1]:
                    ocupados = _ocupados_sem(estado, operacao.numero_do_dia, operacao.id_da_nova_parada or operacao.id_da_parada)
                    novo_inicio = _folga_no_periodo(ocupados, janela[1] - janela[0], periodo)
                    nome_da_atividade = (usada.candidato.nome if usada.candidato is not None else None) or operacao.nome_novo or operacao.nome_da_parada or "A atividade"
                    if novo_inicio is None:
                        avisos.append(
                            f"{_NOME_DO_PERIODO[periodo].capitalize()} não há espaço livre para “{nome_da_atividade}”; "
                            f"ficou às {_texto_hora(janela[0])}."
                        )
                        avisos_de_periodo.append(avisos[-1])
                    elif operacao.tipo == "substituir_lugar" and operacao.id_da_parada is not None:
                        ajuste = Primitiva(
                            _saida_horario(operacao.numero_do_dia or 1, operacao.ordem_no_dia or 1, novo_inicio, novo_inicio + (janela[1] - janela[0])),
                            id_do_alvo=operacao.id_da_parada,
                            motivo=f"você pediu {_NOME_DO_PERIODO[periodo]}",
                        )
                        extra = _planejar_primitiva(estado, ajuste, None)
                        if isinstance(extra, PlanoDeAlteracao):
                            avisos.append(f"{_NOME_DO_PERIODO[periodo].capitalize()} não coube para “{nome_da_atividade}”; ficou às {_texto_hora(janela[0])}.")
                            avisos_de_periodo.append(avisos[-1])
                        else:
                            op_extra, usada_extra, _plano_extra, estado = extra
                            operacoes.append(_com_motivo(op_extra, usada_extra.motivo))
                            candidatos.append(None)
                            ampliou = True
                    elif operacao.tipo == "adicionar_parada":
                        # a inclusão é refeita no horário livre do período (o modelo tinha escolhido outro)
                        parametros_novos = primitiva.saida.parametros.model_copy(
                            update={"hora_de_inicio": _hora(novo_inicio), "hora_de_fim": _hora(novo_inicio + (janela[1] - janela[0]))}
                        )
                        nova = Primitiva(
                            primitiva.saida.model_copy(update={"parametros": parametros_novos}), primitiva.candidato,
                            f"você pediu {_NOME_DO_PERIODO[periodo]}", [], primitiva.id_do_alvo,
                        )
                        refeito = _planejar_primitiva(estado_antes, nova, None)
                        if isinstance(refeito, PlanoDeAlteracao):
                            avisos.append(f"{_NOME_DO_PERIODO[periodo].capitalize()} não coube para “{nome_da_atividade}”; ficou às {_texto_hora(janela[0])}.")
                            avisos_de_periodo.append(avisos[-1])
                        else:
                            operacoes[-1] = _com_motivo(refeito[0], refeito[1].motivo)
                            unico_plano = refeito[2]
                            estado = refeito[3]
            if sum(1 for o in operacoes if not _eh_registro(o)) > MAXIMO_DE_OPERACOES:
                return ResultadoDoPlano(
                    _pergunta(
                        "muitas_operacoes",
                        f"O pedido resultaria em mais de {MAXIMO_DE_OPERACOES} mudanças. Pode dividir em pedidos menores ou limitar a um dia?",
                    ),
                    posicao=posicao,
                    total=len(itens),
                )

    # Dois aeroportos sem hora: um aviso só (a pergunta do horário é da fala, uma vez).
    sem_hora = [a for a in avisos if a.startswith("Ainda não sei o horário do voo")]
    if len(sem_hora) > 1:
        avisos = [a for a in avisos if a not in sem_hora] + [
            "Ainda não sei o horário dos voos de chegada e de saída; o primeiro e o último dia não foram reorganizados."
        ]
    # N4: o registro da hora do voo não conta no teto de 8: se passar, a hora vai junto de outra operação do plano.
    while len(operacoes) > MAXIMO_DE_OPERACOES and any(_eh_registro(o) for o in operacoes):
        indice = next(i for i, o in enumerate(operacoes) if _eh_registro(o))
        registro = operacoes.pop(indice)
        guardado = candidatos.pop(indice) if indice < len(candidatos) else None
        destino = next((j for j, o in enumerate(operacoes) if not o.tipo.startswith("definir_") and o.registra_voo is None), None)
        if destino is None:
            operacoes.insert(indice, registro)
            candidatos.insert(indice, guardado)
            break
        operacoes[destino] = operacoes[destino].model_copy(
            update={
                "hora_do_voo": registro.hora_do_voo,
                "antecedencia_em_minutos": registro.antecedencia_em_minutos,
                "registra_voo": "chegada" if registro.tipo.endswith("chegada") else "saida",
            }
        )
    if len(operacoes) > MAXIMO_DE_OPERACOES:
        return ResultadoDoPlano(
            _pergunta("muitas_operacoes", f"O pedido resultaria em mais de {MAXIMO_DE_OPERACOES} mudanças. Pode dividir em pedidos menores ou limitar a um dia?"),
            posicao=len(itens),
            total=len(itens),
        )
    if reordenou or ampliou:
        so_um_simples = False  # a reordenação (ou o ajuste de período) virou várias operações: é plano composto
    # D21: refeição em horário incomum gera aviso curto no cartão (não bloqueia).
    if estado.proposta is not None:
        por_id = {p.id: p for d in estado.proposta.dias for p in d.paradas}
        for indice, operacao in enumerate(operacoes):
            alvo_id = operacao.id_da_nova_parada or operacao.id_da_parada
            parada = por_id.get(alvo_id) if alvo_id is not None else None
            if parada is None or operacao.tipo not in ("alterar_horarios", "adicionar_parada", "substituir_lugar"):
                continue
            candidato = candidatos[indice] if indice < len(candidatos) else None
            tipo = parada.tipo_da_parada or (candidato.categoria if candidato is not None and (candidato.categoria or "").casefold() == "restaurante" else None)
            # B15: na troca, vale a identidade da atividade trocada (o jantar trocado por "Taberna" segue sendo o jantar)
            nomes = tuple(n for n in (operacao.nome_da_parada, operacao.nome_novo, parada.nome_da_parada) if n)
            aviso = aviso_de_refeicao(
                nomes, (_minutos(parada.hora_de_inicio), 0) if parada.hora_de_inicio else None, tipo=tipo, mensagem=mensagem
            )
            if aviso and aviso not in avisos:
                avisos.append(aviso)
    vai_para_operacoes = not so_um_simples or any(item is not None for item in candidatos)
    if vai_para_operacoes:
        # Este plano será gravado em `operacoes` e executado por `aplicar_varias`, que exige os dias afetados
        # coerentes (ordem cronológica, janelas válidas, sem sobreposição). A mesma conferência roda aqui:
        # o cartão validado não pode dar 409 no botão por causa de um dia que já estava incoerente.
        incoerente = _dia_final_incoerente(estado, operacoes)
        if incoerente is not None:
            return ResultadoDoPlano(incoerente, posicao=len(itens), total=len(itens))
    if so_um_simples and not vai_para_operacoes:
        # Uma operação simples sem lugar de candidato: o plano é o de sempre (mesmo resumo, impactos e cartão);
        # só ganha o resumo estruturado (aditivo).
        estruturado = montar_resumo_estruturado(operacoes)
        return ResultadoDoPlano(
            _destacar_periodo(
                unico_plano.model_copy(
                    update={"resumo_estruturado": estruturado, "avisos": [*unico_plano.avisos, *[a for a in avisos if a not in unico_plano.avisos]]}
                ),
                avisos_de_periodo,
            ),
            candidatos,
        )

    tipo = itens[0].operacao if len(itens) == 1 and itens[0].operacao in INSTRUCOES else "plano_composto"
    if so_um_simples:
        # Uma operação simples com lugar de candidato: o texto é o do plano simples; só a forma de gravação muda.
        estruturado = montar_resumo_estruturado(operacoes)
        return ResultadoDoPlano(
            _destacar_periodo(
                unico_plano.model_copy(
                    update={
                        "tipo_do_plano": "plano_composto",
                        "resumo_estruturado": estruturado,
                        "avisos": [*unico_plano.avisos, *[a for a in avisos if a not in unico_plano.avisos]],
                    }
                ),
                avisos_de_periodo,
            ),
            candidatos,
        )
    retiradas = [o.nome_da_parada for o in operacoes if o.tipo == "remover_atividade"]
    # A4: a retirada aparece em `afetadas` (acao "removida") e o `motivo` a explica uma vez; não vai também para `impactos`.
    # D3: o texto do plano é curto e vem do resumo estruturado; a explicação técnica de cada operação continua
    # em `operacoes[].explicacao` (para "ver detalhes"), sem a lista numerada no resumo.
    precisa_de_motivo = bool(retiradas) or any(o.tipo in ("transferir_entre_dias", "reorganizar_sequencia") for o in operacoes) or any(
        t_ in ("ajustar_chegada", "ajustar_saida", "ajustar_ritmo", "reorganizar_sequencia") for t_ in tipos
    )
    estruturado = montar_resumo_estruturado(
        operacoes,
        entendi=" ".join(entendimentos) or None,
        motivo=" ".join(motivos) if motivos and precisa_de_motivo else None,
    )
    resumo = resumo_curto(estruturado)
    plano = _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=f"{tipo}:{len(operacoes)}",
        resumo=resumo,
        resumo_estruturado=estruturado,
        operacoes=operacoes,
        avisos=avisos,
        informacoes_ausentes=ausentes,
        impactos=[
            _IMPACTO,
            f"São {len(operacoes)} mudanças aplicadas juntas: se alguma não puder ser feita na confirmação, nenhuma é aplicada.",
            *impactos,
        ],
        tipo_do_plano=tipo,
    )
    return ResultadoDoPlano(_destacar_periodo(plano, avisos_de_periodo), candidatos)


def _destacar_periodo(plano: PlanoDeAlteracao, avisos_de_periodo: list[str]) -> PlanoDeAlteracao:
    """B16: quando o período pedido não coube, o aviso sai também no `motivo` do resumo e no texto do cartão (a fala
    publicada é o resumo), não só em `avisos`: a pessoa lê que o pedido de período não foi atendido."""

    if not avisos_de_periodo:
        return plano
    aviso = " ".join(avisos_de_periodo)
    estruturado = plano.resumo_estruturado
    if estruturado is not None:
        # B18: um motivo que já existe fica como está (o aviso já vai em `avisos` e no resumo): nada de texto duplicado no cartão.
        if not estruturado.motivo:
            estruturado = estruturado.model_copy(update={"motivo": aviso if len(aviso) <= 200 else aviso[:199].rstrip() + "…"})
    return plano.model_copy(update={"resumo_estruturado": estruturado, "resumo": f"{plano.resumo} {aviso}"})


def _folgas_do_dia(dia: DiaDoContexto) -> list[str]:
    """Folgas reais do dia (manhã, tarde, noite), no formato "HH:MM–HH:MM", para oferecer como opções."""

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
    return opcoes


def _folgas_com_duracao(dia: DiaDoContexto, duracao: int) -> list[tuple[int, int]]:
    """Primeira janela livre de `duracao` minutos em cada período do dia (manhã, tarde, noite), em minutos desde 00:00."""

    ocupados = sorted(
        (_minutos(p.hora_de_inicio), (_minutos(p.hora_de_fim) if p.hora_de_fim else _minutos(p.hora_de_inicio) + 60))
        for p in dia.paradas
        if p.hora_de_inicio is not None
    )
    janelas: list[tuple[int, int]] = []
    for ancora in (_JANELA_DO_DIA[0], 14 * 60, 19 * 60):
        for inicio in range(ancora, _JANELA_DO_DIA[1], 30):
            fim = inicio + duracao
            if fim > _JANELA_DO_DIA[1]:
                break
            if all(fim + _FOLGA_ENTRE_ATIVIDADES <= o_i or inicio >= o_f + _FOLGA_ENTRE_ATIVIDADES for o_i, o_f in ocupados):
                if (inicio, fim) not in janelas:
                    janelas.append((inicio, fim))
                break
    return janelas


def folgas_de_encaixe(
    estado: ContextoDaViagem, item: ItemDeOperacao, candidato: Candidato | None, dia_fixo: int | None = None
) -> list[tuple[int, str, str]]:
    """E2-R1/D19: onde encaixar a inclusão que cruzou outra atividade: (dia, "HH:MM", "HH:MM"), da melhor para a pior.

    Ordem: o dia proposto (ou o único permitido, se a pessoa o escolheu) e depois os demais em ordem de número; em cada dia, só
    as folgas PLAUSÍVEIS para o lugar (regra E2-3), na duração proposta (início/fim do modelo, `duracao_minutos` ou o padrão).
    """

    inicio = _minutos(_ler_hora(item.hora_de_inicio))
    fim = _minutos(_ler_hora(item.hora_de_fim))
    duracao = fim - inicio if inicio is not None and fim is not None and fim > inicio else (item.duracao_minutos or _DURACAO_PADRAO)
    dias = _dias_ordenados(estado)
    proposto = item.numero_do_dia
    ordem = ([d for d in dias if d.numero_do_dia == dia_fixo] if dia_fixo else
             [*[d for d in dias if d.numero_do_dia == proposto], *[d for d in dias if d.numero_do_dia != proposto]])
    achados: list[tuple[int, str, str]] = []
    for dia in ordem:
        for ini, fim_do_encaixe in _folgas_com_duracao(dia, duracao):
            if _folga_plausivel(f"{_texto_hora(ini)}–{_texto_hora(fim_do_encaixe)}", candidato):
                achados.append((dia.numero_do_dia, _texto_hora(ini), _texto_hora(fim_do_encaixe)))
                break  # a primeira folga plausível de cada dia
    return achados


def _folga_plausivel(folga: str, candidato: Candidato | None) -> bool:
    """E2-3: a única folga só vira o horário se for plausível para o lugar (museu às 21h não: pergunta).

    Visita de dia: começa entre 08:00 e 18:00. Restaurante, bar, balada e afins: até 21:00.
    """

    inicio = _minutos(_ler_hora(folga.split("–")[0]))
    if inicio is None:
        return False
    categoria = _normal(candidato.categoria if candidato is not None else "")
    noturno = any(palavra in categoria for palavra in ("restaur", "bar", "balada", "noturna", "pub", "cafe", "jantar"))
    return 8 * 60 <= inicio <= (21 * 60 if noturno else 18 * 60)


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
    opcoes = _folgas_do_dia(dia)
    if len(opcoes) == 1 and _folga_plausivel(opcoes[0], primitiva.candidato):
        # P6: uma só folga no dia → ela é o horário (o cartão mostra e a pessoa confirma ou edita); sem pergunta.
        inicio, fim = opcoes[0].split("–")
        parametros = saida.parametros.model_copy(update={"hora_de_inicio": _ler_hora(inicio), "hora_de_fim": _ler_hora(fim)})
        primitiva.saida = saida.model_copy(update={"parametros": parametros})
        return None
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
                atualizacao = {"numero_do_dia": dia.numero_do_dia, "ordem_no_dia": atividade.ordem_no_dia}
                if primitiva.saida.parametros.nome_da_parada:
                    # D19: o alvo é a MESMA atividade (mesmo id) mesmo que uma operação anterior do plano a tenha
                    # renomeado (troca de lugar): o nome passa a ser o vigente, senão `_achar_parada` acusaria ambiguidade.
                    atualizacao["nome_da_parada"] = atividade.nome_da_parada
                parametros = primitiva.saida.parametros.model_copy(update=atualizacao)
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

    if primitiva.item_novo is not None:
        return _planejar_nova(estado, primitiva)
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


# ---------- R-1: a escolha do que fazer com o que não cabe é da PESSOA, não do modelo ----------

_ESCOLHA_RETIRAR = re.compile(r"\b(retir\w*|tir[ae]\w*|remov\w*|exclu\w*|cancel\w*)\b")
_ESCOLHA_PASSAR = re.compile(r"\b(pass[ae]\w*|mov\w*|transfer\w*|pro\s+dia|para\s+o\s+dia)\b")
_ESCOLHA_MANTER = re.compile(r"\b(mant\w*|mudar\s+o\s+horario\s+de\s+chegada|muda\w*\s+a\s+chegada)\b")
_PEDE_ADAPTAR = re.compile(r"\b(adapt\w*|ajust\w*|reorganiz\w*|encaix\w*|arrum\w*)\b")


def _apoio(texto: str, padrao: re.Pattern[str]) -> bool:
    """O padrão aparece em alguma oração SEM negação antes ("não precisa adaptar", "não tira nada", "sem retirar" não valem)."""

    for oracao in _CLAUSULAS.split(texto):
        for achado in padrao.finditer(oracao):
            if not re.search(r"\b(nao|nem|sem|nunca|jamais)\b(?:\s+\w+){0,2}\s*$", oracao[: achado.start()]):
                return True
    return False


def normalizar_escolha_da_chegada(itens: list[ItemDeOperacao], mensagem: str | None) -> list[ItemDeOperacao]:
    """`se_nao_couber` só vale quando a PESSOA escolheu (dito ou opção clicada); o modelo não escolhe por ela.

    Rodada real: "Chego às 12h, adapta o primeiro dia" levou o modelo a mandar `se_nao_couber="manter"` sozinho, e o
    servidor perguntou "A que horas você consegue chegar?" (o horário já tinha sido dito). Regras:
    - escolha do modelo sem apoio na mensagem é descartada;
    - "adapta/ajusta/reorganiza o dia" sem escolha explícita é a delegação de reorganizar o DIA CITADO: o que não cabe
      sai dele, com o motivo no cartão. Nunca muda de dia sozinho (D1) e nunca pergunta o que a pessoa já disse.
    """

    texto = _normal(mensagem)
    saida: list[ItemDeOperacao] = []
    for item in itens:
        if item.operacao not in ("ajustar_chegada", "ajustar_saida", "definir_aeroporto_chegada", "definir_aeroporto_saida"):
            saida.append(item)
            continue
        escolha = item.se_nao_couber
        apoio = {"retirar": _ESCOLHA_RETIRAR, "passar_para_dia": _ESCOLHA_PASSAR, "manter": _ESCOLHA_MANTER}
        if escolha is not None and escolha in apoio and not _apoio(texto, apoio[escolha]):
            escolha = None
        if escolha is None and _apoio(texto, _PEDE_ADAPTAR):
            # "adapta o primeiro dia" delega a reorganização do DIA CITADO. Valor interno (a ferramenta não o oferece):
            # `_expandir_chegada` retira o que não cabe quando são poucas atividades (≤ 2; o cartão mostra e exige
            # confirmação) e pergunta quando seria a maior parte do dia. Nunca muda de dia, nunca pede o horário.
            escolha = "adaptar"
        if item.operacao in ("ajustar_saida", "definir_aeroporto_saida") and escolha == "passar_para_dia":
            escolha = None  # o último dia não tem dia seguinte para receber a atividade
        saida.append(item.model_copy(update={"se_nao_couber": escolha}))
    return saida


def guarda_de_troca(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    anteriores: tuple[str, ...] = (),
) -> ResultadoDoPlano | None:
    """Recusa remover/substituir uma parada que a pessoa não citou quando ela só pediu para incluir. None = segue.

    Cita a parada: o nome (palavra com peso), um ordinal ("a segunda", "parada 2"), ou a conversa imediatamente
    anterior (pergunta ou pedido em que a parada já foi nomeada) com um verbo de troca/remoção na mensagem atual.
    Não bloqueia: escopo amplo ("tira tudo do dia 2"), mensagem sem verbo de incluir, nem remoção que o número de verbos de tirar/trocar da
    mensagem comporta ("inclui X e tira o almoço" licencia uma retirada pelo tipo, sem o nome).
    """

    texto = _normal(mensagem)
    if not texto or not _VERBO_DE_INCLUIR.search(texto):
        return None
    # D2 (Tarefa 11): pedido de chegada/ritmo e instruções `ajustar_*` não desligam mais a guarda. Ela só olha
    # os itens `remover_atividade`/`substituir_lugar`; as retiradas das instruções são feitas pelo servidor, com
    # motivo, e não passam por aqui.
    if _ESCOPO_AMPLO.search(texto):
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


# ---------- guarda de escopo (D2) ----------
#
# O pedido tem um escopo: o dia que a pessoa citou e as atividades que ela nomeou. O plano não pode alterar dia nem
# retirar/trocar atividade fora dele "por conta própria". Consequência em outro dia vira PERGUNTA antes do cartão.
# A resposta da pessoa à própria pergunta da guarda autoriza o escopo que a pergunta ofereceu (A1).

_ORDINAIS_DE_DIA = {
    "primeir": 1, "segund": 2, "terceir": 3, "quart": 4, "quint": 5, "sext": 6, "setim": 7, "oitav": 8, "non": 9, "decim": 10,
}
_ORD = r"(?:primeir|segund|terceir|quart|quint|sext|setim|oitav|non|decim)"
# "dia 2", "dias 1 e 3", "dias 1 a 3". Não casa data ("dia 15/12", "dia 15 de dezembro").
_DIA_NUMERO = re.compile(r"\bdias?\s+(\d{1,2}(?:\s*(?:,|e|a|ate|ao)\s*\d{1,2})*)\b(?!\s*/\s*\d)(?!\s+de\s+\w)")
_NUMERO_ORDINAL_DIA = re.compile(r"\b(\d{1,2})\s*[ºo°]\s*dia\b")
# "segundo dia", "primeiro e segundo dia", "primeiro, segundo e terceiro dias"
_ORDINAL_DIA = re.compile(rf"\b({_ORD}\w*(?:\s*(?:,|e|ou)\s*{_ORD}\w*)*)\s+dias?\b")
_ULTIMO_DIA = re.compile(r"\bultimo\s+dia\b")
_SO_ESTE_ESCOPO = re.compile(r"\b(so|somente|apenas)\b")
# Perguntas que a própria guarda escreve: a próxima resposta da pessoa as responde.
_PERGUNTA_DE_ESCOPO = re.compile(r"mexeria no dia|valeria para todos os dias|nao pediu para (?:retirar|trocar)")
_PERGUNTA_DE_ATIVIDADE = re.compile(r"nao pediu para (?:retirar|trocar)")
# R2-A3: só o consentimento AFIRMATIVO autoriza; resposta negativa ou neutra volta ao escopo da mensagem.
_NEGATIVO = re.compile(r"\b(nao|nem|nunca|deixa|deixe|mantem|manter|mantenha|sem|cancela|esquece)\b")
_AFIRMATIVO = re.compile(
    r"\b(sim|pode|podes|ok|okay|isso|claro|certo|beleza|bora|aceito|quero|tambem|inclu\w*|alter\w*|mexe|mexer|faz|fazer|"
    r"vai|vamos|tira\w*|retir\w*|troc\w*)\b"
)


# Recusa mesmo depois de abertura afirmativa ("pode deixar" é a forma usual de dizer que não precisa).
_NEGA_EM_QUALQUER_POSICAO = re.compile(r"\b(deix\w*|mant[eé]m|manter|mantenha|mantem|cancela|esquece|fica|ficam|ficar)\b")
# D-F2: dizer que a atividade FICA não é pedir para retirá-la, mesmo citando o nome dela.
_DIZ_QUE_FICA = re.compile(r"\b(fica|ficam|ficar|deix\w*|mant\w*|nem\s+pensar)\b")
_ABERTURA_AFIRMATIVA = frozenset(
    "sim pode podes ok okay claro certo beleza bora aceito isso quero tambem inclui incluir inclua faz fazer vai vamos tira retira troca".split()
)


def _resposta(mensagem: str | None) -> str:
    """"sim", "nao" ou "neutro" à pergunta da guarda.

    Abertura afirmativa ("sim, sem problema", "pode incluir, não tem problema") consente mesmo com "sem/não" depois,
    exceto quando a negação vem colada à abertura ("sim, não") ou depois de "mas". Sem abertura afirmativa, qualquer
    negação nega. R3-B1.
    """

    texto = _normal(mensagem)
    if not texto:
        return "neutro"
    if _NEGA_EM_QUALQUER_POSICAO.search(texto):
        return "nao"  # F-1: "pode deixar", "ok, mantém o Castelo", "ok, deixa o dia 2 como está" são recusas
    palavras = re.findall(r"\w+", texto)
    if palavras and palavras[0] in _ABERTURA_AFIRMATIVA:
        colada = len(palavras) > 1 and palavras[1] in ("nao", "nem")
        depois_de_mas = re.search(r"\bmas\b.*\b(nao|nem)\b", texto) is not None
        return "nao" if (colada or depois_de_mas) else "sim"
    if _NEGATIVO.search(texto):
        return "nao"
    return "sim" if _AFIRMATIVO.search(texto) else "neutro"


def _consente(mensagem: str | None) -> bool:
    return _resposta(mensagem) == "sim"
_VERBO_DE_REMOVER = re.compile(
    r"\b(tir[aeo]\w*|remov\w*|retir\w*|exclu\w*|cancel\w*|apag\w*|elimin\w*|some\b|sumir|deix\w*\s+de\s+fora|fora\s+do\s+roteiro)"
)
_VERBO_DE_TROCAR = re.compile(r"\b(troc\w*|substitu\w*|no\s+lugar|em\s+vez|ao\s+inves)")


def dias_citados(contexto: ContextoDaViagem, mensagem: str | None) -> set[int]:
    """Números de dia que a mensagem cita ("dia 2", "primeiro e segundo dia", "dias 1 a 3", "último dia").

    Número que não existe na viagem (maior que a quantidade de dias) não vale: "dia 15" de uma data não é o dia 15.
    """

    texto = _normal(mensagem)
    dias: set[int] = set()
    for achado in _DIA_NUMERO.finditer(texto):
        numeros = [int(n) for n in re.findall(r"\d+", achado.group(1))]
        if re.search(r"\b(?:a|ate|ao)\b", achado.group(1)) and len(numeros) == 2 and numeros[0] <= numeros[1]:
            dias.update(range(numeros[0], numeros[1] + 1))
        else:
            dias.update(numeros)
    dias.update(int(n) for n in _NUMERO_ORDINAL_DIA.findall(texto))
    for grupo in _ORDINAL_DIA.findall(texto):
        dias.update(_ORDINAIS_DE_DIA[o] for o in re.findall(_ORD, grupo))
    existentes = {d.numero_do_dia for d in contexto.proposta.dias} if contexto.proposta is not None else set()
    if _ULTIMO_DIA.search(texto) and existentes:
        dias.add(max(existentes))
    return {d for d in dias if not existentes or d in existentes}


def _dias_do_escopo(contexto: ContextoDaViagem, mensagem: str | None, anteriores: tuple[str, ...]) -> set[int]:
    """Dias da mensagem + os que a pessoa autorizou ao responder a pergunta de escopo da guarda (A1).

    Se a última fala do assistente foi a pergunta da guarda, a resposta ("Incluir o dia 2", "pode", "sim") vale para
    os dias que a pergunta oferecia e para os que a pessoa já tinha citado. "Só o dia 1" volta ao escopo da mensagem.
    """

    citados = dias_citados(contexto, mensagem)
    if not anteriores or not _PERGUNTA_DE_ESCOPO.search(_normal(anteriores[-1])):
        return citados
    if _SO_ESTE_ESCOPO.search(_normal(mensagem)) and citados:
        return citados
    original = dias_citados(contexto, anteriores[-2]) if len(anteriores) >= 2 else set()
    if _resposta(mensagem) == "nao":
        # "não", "não quero mexer no dia 2", "deixa o dia 2": o dia citado numa negativa NÃO é autorizado; vale o
        # escopo que a pessoa tinha pedido antes.
        return original
    if not _consente(mensagem):
        return citados | original  # "hum", "talvez": neutro, não autoriza o dia da pergunta
    return citados | original | dias_citados(contexto, anteriores[-1])


_CLAUSULAS = re.compile(r"\s*(?:[,;.!?]|\be\b|\bmas\b|\bpor[eé]m\b)\s*")


def _diz_que_fica(texto: str, nome: str) -> bool:
    """A mensagem diz, na oração que cita ESTA atividade, que ela fica (e sem verbo de retirar na mesma oração).

    D-F2 por atividade: em "tira a torre e deixa o mosteiro" só o Mosteiro fica; a Torre segue licenciada.
    """

    for oracao in _CLAUSULAS.split(texto):
        if oracao and _citada(nome, oracao) and _DIZ_QUE_FICA.search(oracao) and not _VERBO_DE_REMOVER.search(oracao):
            return True
    return False


def _verbos_sem_atividade(contexto: ContextoDaViagem, texto: str, verbo: re.Pattern[str]) -> int:
    """Quantos verbos do padrão aparecem em orações que não citam nenhuma atividade da viagem."""

    nomes = [p.nome_da_parada for d in (contexto.proposta.dias if contexto.proposta else []) for p in d.paradas]
    total = 0
    for oracao in _CLAUSULAS.split(texto):
        if oracao and not any(_citada(nome, oracao) for nome in nomes):
            total += len(verbo.findall(oracao))
    return total


def _retirada_negada(texto: str, nome: str) -> bool:
    """O nome aparece como objeto de um verbo de retirar NEGADO e de nenhum verbo de retirar afirmado.

    "não tira o mosteiro, tira a torre" e "não tira o mosteiro tira a torre" (sem separador): cada verbo cobre o trecho
    até o próximo verbo; só a Torre é pedida. B12.
    """

    negada = afirmada = False
    for oracao in _CLAUSULAS.split(texto):
        verbos = list(_VERBO_DE_REMOVER.finditer(oracao))
        if not verbos:
            # Negação elíptica (B13): "tira a torre e não o mosteiro", "tira a torre, o mosteiro não": a oração cita o nome,
            # não tem verbo (herda o da anterior) e traz a negação.
            if _citada(nome, oracao) and re.search(r"\b(nao|nem|sem|nunca|jamais)\b", oracao):
                negada = True
            continue
        for indice, achado in enumerate(verbos):
            fim = verbos[indice + 1].start() if indice + 1 < len(verbos) else len(oracao)
            if not _citada(nome, oracao[achado.end() : fim]):
                continue
            if re.search(r"\b(nao|nem|sem|nunca|jamais)\b(?:\s+\w+){0,2}\s*$", oracao[: achado.start()]):
                negada = True
            else:
                afirmada = True
    return negada and not afirmada


def _nome_unico_na_viagem(contexto: ContextoDaViagem, nome: str) -> bool:
    """Só uma parada da viagem tem esse nome. "Jantar", "Almoço", "Hotel" se repetem: não identificam o dia."""

    if contexto.proposta is None:
        return False
    alvo = _normal(nome)
    return sum(1 for d in contexto.proposta.dias for p in d.paradas if _normal(p.nome_da_parada) == alvo) == 1


def _esta_nomeada(
    contexto: ContextoDaViagem, item: ItemDeOperacao, texto: str, citados: set[int] | None = None
) -> bool:
    """A atividade do item foi nomeada na mensagem de um jeito que dispensa citar o dia dela.

    R2-A2: nome que se repete em outros dias ("Jantar") não libera o dia: o dia citado restringe a atividade.
    """

    parada = _parada_do_item(contexto, item) if (item.nome_da_parada or item.ordem_no_dia is not None) else None
    if parada is None:
        return False
    if _diz_que_fica(texto, parada.nome_da_parada) or _retirada_negada(texto, parada.nome_da_parada):
        return False  # "mantém/não tira o Castelo": citar a atividade para dizer que ela fica não libera o dia dela
    if _ORDINAL.search(texto) is not None and item.ordem_no_dia is not None:
        return True
    if not (_citada(parada.nome_da_parada, texto) and _nome_unico_na_viagem(contexto, parada.nome_da_parada)):
        return False
    # R3-M1: "Jantar na Lapa" (nome único) não libera o dia dela quando a palavra citada ("jantar") também casa com
    # uma atividade de um dia citado: o dia citado restringe a atividade.
    for dia in contexto.proposta.dias if contexto.proposta is not None else []:
        if dia.numero_do_dia in (citados or set()) and any(_citada(p.nome_da_parada, texto) for p in dia.paradas):
            return False
    return True


def guarda_de_escopo(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    anteriores: tuple[str, ...] = (),
) -> ResultadoDoPlano | None:
    """Pergunta quando o plano mexe em dia ou atividade que a pessoa não citou. None = segue.

    - Dia: se a mensagem cita dia(s) e o plano altera outro dia (ou leva atividade para outro), pergunta antes.
      O dia de origem de uma atividade NOMEADA não precisa ser citado ("passa a Torre para o dia 2"). Mensagem sem
      dia (resposta curta a uma pergunta, "tira o almoço") não restringe. `ajustar_ritmo` sem dia, com dia citado,
      valeria para todos os dias: pergunta.
    - Atividade: `remover_atividade`/`substituir_lugar` de parada que a mensagem não nomeia só passa se houver
      verbo de tirar (para remover) ou de trocar (para substituir) sobrando para ela; "muda o horário" não libera.
    - Escopo amplo ("tudo", "do zero") libera as duas. A resposta à pergunta da guarda autoriza o escopo oferecido.
    """

    texto = _normal(mensagem)
    if not texto or _ESCOPO_AMPLO.search(texto) or contexto.proposta is None:
        return None
    citados = _dias_do_escopo(contexto, mensagem, anteriores)
    if citados:
        citado = sorted(citados)[0]
        for posicao, item in enumerate(itens, start=1):
            if item.se_nao_couber is not None:
                continue  # a pessoa já escolheu o que fazer ("passar para o dia 2"): o consentimento está dado
            if item.operacao == "ajustar_ritmo" and item.numero_do_dia is None:
                plano = _pergunta(
                    "escopo_nao_pedido",
                    f"Você falou do dia {citado}, mas esse ajuste de ritmo valeria para todos os dias. Quer só o dia {citado} ou o roteiro inteiro?",
                    [f"Só o dia {citado}", "Todos os dias"],
                )
                return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
            fora = {d for d in (item.numero_do_dia, item.numero_do_dia_destino) if d is not None and d not in citados}
            if item.numero_do_dia in fora and item.operacao != "ajustar_chegada":
                origem_livre = _esta_nomeada(contexto, item, texto, citados) or (
                    item.operacao == "transferir_entre_dias" and item.numero_do_dia_destino in citados
                )
                if origem_livre:
                    fora.discard(item.numero_do_dia)
            if fora:
                dia = sorted(fora)[0]
                plano = _pergunta(
                    "escopo_nao_pedido",
                    f"Você falou do dia {citado}, mas isso também mexeria no dia {dia}. Quer que eu inclua o dia {dia} ou altero só o dia {citado}?",
                    [f"Só o dia {citado}", f"Incluir o dia {dia}"],
                )
                return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
    anterior = _normal(" ".join(anteriores))
    # R2-M1: "pode", "isso mesmo" à pergunta "Você não pediu para retirar X…" é o consentimento para X (não repete a pergunta).
    consentida = (
        _normal(anteriores[-1])
        if anteriores and _PERGUNTA_DE_ATIVIDADE.search(_normal(anteriores[-1])) and _consente(mensagem)
        else ""
    )
    ordinal = _ORDINAL.search(texto) is not None
    # Verbo "de tirar/trocar" que está numa oração que cita uma atividade da viagem pertence a ELA ("tira a torre e
    # deixa o mosteiro": o "tira" é da Torre); só o verbo sem atividade citada licencia uma retirada pelo tipo.
    sobra = {
        "remover_atividade": _verbos_sem_atividade(contexto, texto, _VERBO_DE_REMOVER),
        "substituir_lugar": _verbos_sem_atividade(contexto, texto, _VERBO_DE_TROCAR),
    }
    pendentes: list[tuple[int, ItemDeOperacao, ParadaDoContexto]] = []
    for posicao, item in enumerate(itens, start=1):
        if item.operacao not in sobra:
            continue
        parada = _parada_do_item(contexto, item)
        if parada is None:
            continue
        # D-F2: "nem pensar, o castelo fica" cita o Castelo para dizer que ele fica: a citação não licencia a retirada.
        diz_que_fica = _diz_que_fica(texto, parada.nome_da_parada) or _retirada_negada(texto, parada.nome_da_parada)
        if (_citada(parada.nome_da_parada, texto) or (ordinal and item.ordem_no_dia is not None)) and not diz_que_fica:
            continue
        if consentida and _citada(parada.nome_da_parada, consentida):
            continue
        if anterior and _citada(parada.nome_da_parada, anterior) and sobra[item.operacao]:
            sobra[item.operacao] -= 1
            continue
        pendentes.append((posicao, item, parada))
    for posicao, item, parada in pendentes:
        if sobra[item.operacao] > 0:
            sobra[item.operacao] -= 1  # um verbo licencia uma retirada pelo tipo ("tira o almoço")
            continue
        acao = "retirar" if item.operacao == "remover_atividade" else "trocar"
        plano = _pergunta(
            "escopo_nao_pedido",
            f"Você não pediu para {acao} {parada.nome_da_parada}. Quer que eu faça isso mesmo assim?",
            [f"Sim, {acao} {parada.nome_da_parada}", "Não, manter como está"],
        )
        return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
    return None


# ---------- Tarefa 12: hospedagem e aeroportos ----------

_TIPOS_DE_AEROPORTO = frozenset({"airport", "international_airport"})
_AVISO_SEM_RESERVA = "Isto é um registro do seu planejamento, não uma reserva."


def _saida_neutra() -> SaidaDeAlteracao:
    return SaidaDeAlteracao(texto="x", operacao="alterar_horarios", parametros=ParametrosDeAlteracao())


def _eh_aeroporto(candidato: Candidato) -> bool:
    """A mesma regra da busca (`mapas.pesquisa.categoria_aceita`): tipo principal e tipos do Google; sem tipo, não se recusa."""

    return categoria_aceita("aeroporto", candidato.tipo_principal, list(candidato.tipos))


def _dias_ordenados(estado: ContextoDaViagem) -> list[DiaDoContexto]:
    return sorted(estado.proposta.dias, key=lambda dia: dia.numero_do_dia) if estado.proposta else []


def _destinos_do_estado(estado: ContextoDaViagem) -> list[str]:
    nomes: list[str] = []
    for destino in estado.destinos:
        nome = destino.cidade or destino.nome_destino
        if nome and nome not in nomes:
            nomes.append(nome)
    return nomes


def _da_viagem(estado: ContextoDaViagem, candidato: Candidato, *, com_partida: bool = True) -> bool:
    """Mesma regra do plano e da execução: cidade da viagem (sem homônimo distante) ou a até 100 km das paradas."""

    return lugar_verificado_aceito(
        estado, candidato.cidade, candidato.pais, candidato.latitude, candidato.longitude, candidato.sigla_do_pais,
        com_partida=com_partida,
    )


def plano_inviavel_por_cidade(estado: ContextoDaViagem, cidade: str, o_que: str, *, nao_encontrado: bool = False) -> PlanoDeAlteracao:
    """Mesma recusa estruturada de `_fora_da_viagem`, para quando só se sabe o NOME da cidade (antes de pesquisar)."""

    destinos = _destinos_do_estado(estado)
    da_viagem = f" (destinos: {', '.join(destinos)})" if destinos else ""
    if nao_encontrado:  # D17(b): a busca voltou, mas nenhum resultado é do lugar pedido
        pergunta = (
            f"Não encontrei {o_que} em {cidade} perto desta viagem{da_viagem}. "
            "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
        )
    else:
        pergunta = (
            f"Não consigo definir {o_que} em {cidade}: ela não faz parte desta viagem{da_viagem}. "
            "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
        )
    primeira = destinos[0] if destinos else "a viagem"
    return _pergunta("inviavel_geografico", pergunta, [f"Procurar em {primeira}", "Manter como está"])


def _fora_da_viagem(estado: ContextoDaViagem, candidato: Candidato, o_que: str) -> PlanoDeAlteracao:
    """Recusa objetiva (S4.3): o lugar não é da viagem. Explica e oferece uma alternativa dentro dela."""

    destinos = _destinos_do_estado(estado)
    onde = ", ".join(parte for parte in (candidato.cidade, candidato.pais) if parte) or "outro lugar"
    da_viagem = f" (destinos: {', '.join(destinos)})" if destinos else ""
    pergunta = (
        f"Não consigo definir {candidato.nome} como {o_que}: fica em {onde}, que não faz parte desta viagem{da_viagem}. "
        "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
    )
    primeira = destinos[0] if destinos else "a viagem"
    return _pergunta("inviavel_geografico", pergunta, [f"Procurar em {primeira}", "Manter como está"])


_GENERICAS_DE_NOME = frozenset({"hotel", "hoteis", "pousada", "hostel", "resort", "rio", "janeiro", "in", "de", "da", "do", "dos", "das", "e", "the", "by", "a", "o", "em", "no", "na"})


_ORDINAIS = {"primeiro": 1, "primeira": 1, "segundo": 2, "segunda": 2, "terceiro": 3, "terceira": 3, "quarto": 4, "quarta": 4}


# Substantivo depois do ordinal/número: "o segundo DIA livre", "a primeira ATIVIDADE", "item 3 do dia 1" não escolhem hotel.
_SUBSTANTIVO_DEPOIS = (
    r"(?!\s+(?:dia|dias|noite|noites|atividade|atividades|restaurante|restaurantes|passeio|passeios|almoco|jantar|cafe|parada|"
    r"paradas|manha|tarde|vez|lugar|lugares|museu|bar|praia|parque|viagem|trecho|voo|etapa|compromisso|evento|programa|do\s+dia|da\s+noite|"
    r"do\s+roteiro|no\s+dia|na\s+noite|(?:do|da|de)\s+(?:almoco|jantar|cafe|dia|noite|manha|tarde|roteiro|viagem))\b)"
)


def ordinal_escolhido(mensagem: str | None) -> int | None:
    """"o segundo", "opção 2", "a 3", "inclua a opção 1 no roteiro", "2º": a posição escolhida na lista (base 1), se houver.

    R1: com substantivo depois ("o segundo dia livre", "a primeira atividade", "item 3 do dia 1") não é escolha de hotel.
    """

    texto = _normal(mensagem)
    achado = re.search(r"\b(?:opcao|alternativa|numero|item|n)\s*(?:o\s*)?(\d)\b" + _SUBSTANTIVO_DEPOIS, texto)
    if achado:
        return int(achado.group(1))
    achado = re.search(r"\b(\d)\s*[ºo°]\b" + _SUBSTANTIVO_DEPOIS, texto) or re.search(
        r"\b(?:a|o|pelo|pela)\s+(\d)\b" + _SUBSTANTIVO_DEPOIS, texto
    )
    if achado:
        return int(achado.group(1))
    for palavra, numero in _ORDINAIS.items():
        # com artigo ("o segundo", "pela terceira"): "um quarto no Leblon" não é a 4ª opção
        if re.search(rf"\b(?:o|a|pelo|pela|no|na)\s+{palavra}\b" + _SUBSTANTIVO_DEPOIS, texto) or texto == palavra:
            return numero
    return None


def _hotel_nomeado(candidato: Candidato, mensagem: str | None, *, por_posicao: bool = True) -> bool:
    """A mensagem ESCOLHE este hotel: o nomeia, repete uma opção da lista ou a indica pela posição ("o segundo", "opção 2").

    Nomear: as palavras do nome que não são genéricas nem a própria área pedida estão na mensagem ("Ritz Leblon Hotel" não é
    nomeado por "um hotel no Leblon"; falta "ritz"). Sem nenhuma palavra distintiva ("Rio Hotel", "Janeiro Hotel") vale o nome
    inteiro. Hotel batizado só com o nome da área ("Santa Teresa Hotel") nunca é nomeado por um pedido de área.
    """

    from app.ia.destino_citado import area_pedida

    texto = _normal(mensagem)
    if not texto:
        return False
    posicao = ordinal_escolhido(mensagem) if por_posicao else None
    if posicao is not None and candidato.por_area:
        # A posição é a da lista que a pessoa VIU (`numero` do candidato guardado), não a da busca do servidor.
        return posicao == candidato.numero
    nome_inteiro = _normal(candidato.nome)
    if nome_inteiro and (nome_inteiro == texto or f" {nome_inteiro} " in f" {texto} "):
        return True  # o clique na opção (texto igual) ou o nome completo dentro da frase
    palavras_da_mensagem = set(texto.replace(",", " ").split())
    area = area_pedida(mensagem) or frozenset()
    primeiro_trecho = re.split(r"\s[-–—|]\s|,", candidato.nome)[0]
    distintivas = [
        p for p in _normal(primeiro_trecho).replace("-", " ").split() if len(p) >= 3 and p not in _GENERICAS_DE_NOME and p not in area
    ]
    if not distintivas:
        # só palavras genéricas ou da área: o nome inteiro (sem a área pedida) precisa estar na mensagem
        todas = [p for p in _normal(primeiro_trecho).split() if p not in area]
        return bool(todas) and not area and all(p in palavras_da_mensagem for p in todas)
    return all(p in palavras_da_mensagem for p in distintivas)


def lista_de_hotel_imediata(
    candidatos: tuple[Candidato, ...], ultima_fala_do_assistente: str | None, lista_exibida_agora: bool = False
) -> bool:
    """R1: a fala IMEDIATAMENTE anterior do assistente é a lista de área (cita algum hotel da lista) ou a pergunta `hospedagem_escolha`."""

    if lista_exibida_agora and any(c.por_area for c in candidatos):
        return True  # o último turno exibiu a lista de área (registro do servidor; o texto da fala pode não citar os nomes)
    texto = _normal(ultima_fala_do_assistente)
    if not texto:
        return False
    if "qual destes hoteis prefere" in texto:
        return True
    return any(
        _normal(nome) and _normal(nome) in texto for c in candidatos if c.por_area for nome in (c.nome, *c.opcoes_da_area)
    )


_COM_VERBO = re.compile(
    r"\b(inclu\w*|adicion\w*|coloc\w*|poe|bota\w*|quero|queria|gostei|vamos|ver|mostr\w*|detalh\w*|fal\w*|conta|diga|tir\w*|remov\w*|troc\w*|"
    r"reserv\w*|escolh\w*|fico|ficar|prefiro)\b"
)
# E2-1: pergunta de INFORMAÇÃO sobre a opção ("o primeiro é caro?", "o segundo é longe?", "e o primeiro?") vai ao modelo, não vira
# "o que fazer com ele?".
_PERGUNTA_DE_INFORMACAO = re.compile(
    r"\b(e|eh|fica|ficam|custa|custam|tem|qual|quais|quanto|quantos|quando|onde|como|porque|abre|fecha|funciona|horario|horarios|"
    r"preco|caro|barato|longe|perto|nota|avaliacao|avaliado|melhor|pior|diferenca)\b"
)


def escolha_sem_verbo(
    candidatos: tuple[Candidato, ...], mensagem: str | None, lista_acabou_de_ser_exibida: bool
) -> Candidato | None:
    """P2: mensagem curta que só ESCOLHE uma opção da lista que o turno anterior acabou de mostrar ("a terceira", "opção 2").

    `lista_acabou_de_ser_exibida` vem do registro da lista exibida no turno anterior (não do texto da fala). Sem verbo de
    incluir/ver/tirar e SEM cara de pergunta ("?", "é caro", "fica longe", "qual…"): o servidor pergunta "o que fazer com ela?"
    com dois botões; pergunta de informação segue para o modelo.
    """

    texto = _normal(mensagem)
    if (
        not texto
        or not lista_acabou_de_ser_exibida
        or not candidatos
        or "?" in (mensagem or "")
        or len(texto.split()) > 5
        or texto.startswith(("nao", "nem"))
        or _COM_VERBO.search(texto)
        or _PERGUNTA_DE_INFORMACAO.search(texto)
    ):
        return None
    posicao = ordinal_escolhido(mensagem)
    if posicao is None:
        return None
    return next((c for c in candidatos if c.numero == posicao), None)


def hotel_escolhido_da_lista(
    candidatos: tuple[Candidato, ...], mensagem: str | None, *, imediato: bool = False
) -> Candidato | None:
    """O hotel que a mensagem ESCOLHE entre os da última lista de área mostrada, se for um só.

    Por nome (nome inteiro/palavras distintivas) vale sempre; por POSIÇÃO ("o segundo", "opção 2") só no turno imediatamente
    seguinte à lista (`imediato`) e sem substantivo depois do ordinal (R1).
    """

    da_area = [c for c in candidatos if c.por_area]
    achados = [c for c in da_area if _hotel_nomeado(c, mensagem, por_posicao=imediato)]
    return achados[0] if len(achados) == 1 else None


def _expandir_nova(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
    mensagem: str | None = None,
) -> Expansao | PlanoDeAlteracao:
    if estado.proposta is None or not estado.proposta.dias:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    candidato: Candidato | None = None
    if item.lugar_ref:
        candidato = resolver(item.lugar_ref)
        if candidato is None:
            return _pergunta(
                "lugar_desconhecido",
                "Esse lugar ainda não foi pesquisado no mapa, então ele ainda não pode entrar no roteiro como lugar verificado. "
                "Quer que eu pesquise na cidade da viagem?",
            )
    if item.operacao == "definir_hospedagem":
        if candidato is None:
            return _pergunta("hospedagem_sem_lugar", "Qual é o hotel? Diga o nome para eu conferir no mapa.")
        if not categoria_aceita("hospedagem", candidato.tipo_principal, list(candidato.tipos)):
            return _pergunta(
                "hospedagem_invalida",
                f"{candidato.nome} não aparece no mapa como hospedagem. Quer que eu procure outro hotel?",
                ["Procurar outro hotel", "Manter a hospedagem atual"],
            )
        if not _da_viagem(estado, candidato, com_partida=False):
            return _fora_da_viagem(estado, candidato, "hospedagem")
        if candidato.por_area and not _hotel_nomeado(candidato, mensagem):
            # D18: a pessoa pediu uma ÁREA, não um hotel: o assistente não escolhe por ela; mostra as opções verificadas.
            opcoes = list(candidato.opcoes_da_area) or [candidato.nome]
            return _pergunta("hospedagem_escolha", "Qual destes hotéis prefere? Escolha um e eu preparo a alteração.", opcoes[:4])
        return Expansao([Primitiva(_saida_neutra(), candidato, item_novo=item)], "", item.operacao)
    chegada = item.operacao == "definir_aeroporto_chegada"
    texto_da_hora = item.hora_de_chegada if chegada else item.hora_de_saida
    hora = _ler_hora(texto_da_hora)
    if texto_da_hora and hora is None:
        return _pergunta("parametros_invalidos", "Não entendi o horário do voo. Pode repetir (horário no formato 14:30)?")
    if candidato is None and hora is None:
        rotulo = "chegada" if chegada else "saída"
        return _pergunta("aeroporto_sem_dados", f"Qual é o aeroporto de {rotulo}? Diga o nome para eu conferir no mapa.")
    if candidato is not None and not _eh_aeroporto(candidato):
        return _pergunta(
            "aeroporto_invalido",
            f"{candidato.nome} não aparece no mapa como aeroporto. Quer que eu procure o aeroporto certo?",
            ["Procurar o aeroporto", "Cancelar"],
        )
    if candidato is not None and not _da_viagem(estado, candidato, com_partida=False):
        return _fora_da_viagem(estado, candidato, "aeroporto")
    primitivas = [Primitiva(_saida_neutra(), candidato, item_novo=item)]
    avisos: list[str] = []
    entendi = None
    dias = _dias_ordenados(estado)
    if hora is None:
        quando = "chegada" if chegada else "saída"
        avisos.append(
            f"Ainda não sei o horário do voo de {quando}; o dia {dias[0].numero_do_dia if chegada else dias[-1].numero_do_dia} "
            f"não foi reorganizado."
        )
        return Expansao(primitivas, "", item.operacao, avisos=avisos)
    if chegada:
        ajuste = _expandir_chegada(
            estado,
            ItemDeOperacao(
                operacao="ajustar_chegada",
                numero_do_dia=dias[0].numero_do_dia,
                hora_de_chegada=item.hora_de_chegada,
                margem_minutos=item.margem_minutos,
                se_nao_couber=item.se_nao_couber,
            ),
        )
        if isinstance(ajuste, PlanoDeAlteracao):
            if ajuste.codigo != "nada_a_ajustar":
                return ajuste
            return Expansao(primitivas, "", item.operacao, avisos=avisos)
        return Expansao(
            [*primitivas, *ajuste.primitivas], ajuste.cabecalho, item.operacao,
            avisos=avisos, entendi=ajuste.entendi, motivo=ajuste.motivo,
        )
    ajuste = _ajustes_da_saida(
        estado, dias[-1], _minutos(hora), item.margem_minutos, item.se_nao_couber,
    )
    if isinstance(ajuste, PlanoDeAlteracao):
        return ajuste
    return Expansao(
        [*primitivas, *ajuste.primitivas], ajuste.cabecalho, item.operacao,
        avisos=ajuste.avisos, entendi=ajuste.entendi, motivo=ajuste.motivo,
    )


def _com_hora_da_chegada(estado: ContextoDaViagem, item: ItemDeOperacao, expansao):
    """D10: `ajustar_chegada` no dia 1 também guarda a hora do voo (`viagens.hora_de_chegada`). Em outro dia, não."""

    dias = _dias_ordenados(estado)
    if not dias:
        return expansao
    numero = item.numero_do_dia if item.numero_do_dia is not None else (dias[0].numero_do_dia if len(dias) == 1 else None)
    if isinstance(expansao, PlanoDeAlteracao):
        if expansao.codigo == "nada_a_ajustar" and numero == dias[0].numero_do_dia and _ler_hora(item.hora_de_chegada) is not None:
            # P8: o dia 1 já começa depois da chegada, mas a hora do voo é dado novo: o plano é só o registro dela (sem pergunta).
            hora = _texto_hora(_minutos(_ler_hora(item.hora_de_chegada)))
            registro = Primitiva(
                _saida_neutra(),
                item_novo=ItemDeOperacao(operacao="definir_aeroporto_chegada", hora_de_chegada=item.hora_de_chegada),
            )
            return Expansao(
                [registro], "", item.operacao,
                avisos=[f"O dia {numero} já começa depois da chegada às {hora}; só registrei o horário do voo."],
                entendi=f"Você chega no dia {numero} às {hora}.",
            )
        return expansao
    if not isinstance(expansao, Expansao):
        return expansao
    if numero != dias[0].numero_do_dia:
        return expansao
    registro = Primitiva(
        _saida_neutra(),
        item_novo=ItemDeOperacao(operacao="definir_aeroporto_chegada", hora_de_chegada=item.hora_de_chegada),
    )
    return Expansao(
        [registro, *expansao.primitivas], expansao.cabecalho, expansao.tipo,
        avisos=expansao.avisos, entendi=expansao.entendi, motivo=expansao.motivo,
    )


def _expandir_saida(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
) -> Expansao | PlanoDeAlteracao:
    """`ajustar_saida`: o último dia (ou o dia citado) termina `antecedência` antes do voo. Grava só a hora do voo."""

    del resolver
    ordenados = _dias_ordenados(estado)
    if not ordenados:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    ultimo = ordenados[-1].numero_do_dia
    if item.numero_do_dia is not None and item.numero_do_dia != ultimo:
        # D10: o voo de saída vale para o último dia (é nele que `viagens.hora_de_saida` se aplica).
        return _pergunta(
            "saida_dia_invalido",
            f"O voo de saída vale para o último dia da viagem (dia {ultimo}). Quer ajustar o dia {ultimo} ao voo?",
            [f"Ajustar o dia {ultimo}", "Cancelar"],
        )
    dia = _dia_ou_pergunta(estado, ultimo)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    hora = _ler_hora(item.hora_de_saida)
    if hora is None:
        return _pergunta("saida_sem_horario", f"A que horas é o seu voo de saída no dia {dia.numero_do_dia}? (por exemplo, 20:00)")
    ajuste = _ajustes_da_saida(estado, dia, _minutos(hora), item.margem_minutos, item.se_nao_couber)
    if isinstance(ajuste, PlanoDeAlteracao):
        return ajuste
    registro = Primitiva(
        _saida_neutra(),
        item_novo=ItemDeOperacao(operacao="definir_aeroporto_saida", hora_de_saida=item.hora_de_saida, margem_minutos=item.margem_minutos),
    )
    return Expansao([registro, *ajuste.primitivas], ajuste.cabecalho, "ajustar_saida", avisos=ajuste.avisos, entendi=ajuste.entendi, motivo=ajuste.motivo)


def _ajustes_da_saida(
    estado: ContextoDaViagem,
    dia: DiaDoContexto,
    voo: int | None,
    margem: int | None,
    escolha: str | None,
) -> Expansao | PlanoDeAlteracao:
    """Encurta ou retira o que passaria do limite (voo − antecedência). Sem hora do voo ninguém chama esta função."""

    if voo is None:
        return _pergunta("saida_sem_horario", f"A que horas é o seu voo de saída no dia {dia.numero_do_dia}? (por exemplo, 20:00)")
    antecedencia = _antecedencia_da_saida(estado, margem)
    if not 0 <= antecedencia <= 1440:
        return _pergunta("margem_invalida", "A antecedência antes do voo deve ficar entre 0 e 24 horas. Qual você prefere?")
    limite = voo - antecedencia
    horas_de_antecedencia = f"{antecedencia // 60} h" + (f" {antecedencia % 60:02d} min" if antecedencia % 60 else "")
    avisos = [
        f"Considerei {horas_de_antecedencia} de antecedência antes do voo; se preferir outra, é só dizer.",
        "O tempo até o aeroporto será conferido ao calcular o dia.",
    ]
    cabecalho = f"Ajustar o dia {dia.numero_do_dia} ao voo às {_texto_hora(voo)}, com {horas_de_antecedencia} de antecedência."
    entendi = f"Você sai no dia {dia.numero_do_dia}, voo às {_texto_hora(voo)}."
    if limite <= 0:
        return _pergunta("margem_invalida", "Com essa antecedência o dia não teria horário útil antes do voo. Qual antecedência você prefere?")
    sair: list[ParadaDoContexto] = []
    encurtar: list[tuple[ParadaDoContexto, int, int, str]] = []
    for atividade in sorted(dia.paradas, key=lambda p: p.ordem_no_dia):
        inicio, fim = _minutos(atividade.hora_de_inicio), _minutos(atividade.hora_de_fim)
        if inicio is None or atividade.tipo_da_parada in _TIPOS_FIXOS or atividade.tipo_da_parada in ("chegada", "livre"):
            continue
        termino = fim if fim is not None else inicio
        if termino <= limite:
            continue
        if limite - inicio >= _MENOR_ATIVIDADE:
            encurtar.append((atividade, inicio, limite, f"precisa terminar às {_texto_hora(limite)}, antes do voo"))
        else:
            sair.append(atividade)
    if not sair and not encurtar:
        return Expansao([], cabecalho, "ajustar_saida", avisos=avisos, entendi=entendi, motivo=None)
    if sair and escolha == "manter":
        primeiro = min(_minutos(a.hora_de_inicio) or 0 for a in sair)
        novo_voo = primeiro + _MENOR_ATIVIDADE + antecedencia
        return _pergunta(
            "saida_novo_horario",
            f"Para manter tudo como está, o voo de saída no dia {dia.numero_do_dia} teria de ser depois das {_texto_hora(novo_voo)} "
            f"(com {horas_de_antecedencia} de antecedência). A que horas é o seu voo?",
        )
    adaptar = escolha == "adaptar"
    if adaptar and len(sair) <= _MAXIMO_DE_RETIRADAS_AO_ADAPTAR:
        escolha = "retirar"
    elif adaptar:
        escolha = None
    if sair and escolha is None:
        nomes = ", ".join(f"“{a.nome_da_parada}”" for a in sair[:3]) + (f" e mais {len(sair) - 3}" if len(sair) > 3 else "")
        verbo = "não cabe" if len(sair) == 1 else "não cabem"
        return _pergunta(
            "saida_atividade_nao_cabe",
            f"Com o voo às {_texto_hora(voo)}, {nomes} {verbo} no dia {dia.numero_do_dia}. O que você prefere?",
            ["Retirar do roteiro", "Manter e mudar o horário do voo"],
        )
    primitivas: list[Primitiva] = []
    for atividade in sair:
        primitivas.append(
            Primitiva(
                _saida_remover(dia.numero_do_dia, atividade.ordem_no_dia),
                motivo=f"não cabe antes do voo às {_texto_hora(voo)} e você escolheu retirar; será RETIRADA do roteiro",
                id_do_alvo=atividade.id,
            )
        )
    for atividade, inicio, fim, motivo in encurtar:
        primitivas.append(Primitiva(_saida_horario(dia.numero_do_dia, atividade.ordem_no_dia, inicio, fim), motivo=motivo, id_do_alvo=atividade.id))
    motivo_curto = (
        f"Não cabe antes do voo às {_texto_hora(voo)}." if len(sair) == 1
        else f"Não cabem antes do voo às {_texto_hora(voo)}." if sair
        else "O que passaria do limite antes do voo termina mais cedo."
    )
    return Expansao(_ordenar_por_ordem_decrescente(primitivas), cabecalho, "ajustar_saida", avisos=avisos, entendi=entendi, motivo=motivo_curto)


def _antecedencia_da_saida(estado: ContextoDaViagem, margem: int | None) -> int:
    if margem is not None:
        return margem
    guardada = estado.viagem.antecedencia_da_saida_em_minutos
    return ANTECEDENCIA_PADRAO_DA_SAIDA if guardada is None else guardada


def _eh_registro(operacao: OperacaoPlanejada) -> bool:
    """Registro só da hora do voo (aeroporto sem lugar), que o plano acrescenta a `ajustar_chegada/saida` (D10)."""

    return operacao.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida") and operacao.nome_novo is None and operacao.registra_voo is None


def _planejar_nova(estado: ContextoDaViagem, primitiva: Primitiva):
    """Planeja hospedagem/aeroporto sobre o estado. Devolve `(operacao, primitiva, plano, novo_estado)` ou a recusa."""

    item = primitiva.item_novo
    candidato = primitiva.candidato
    if item is None or estado.proposta is None or not estado.proposta.dias:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    if candidato is not None and not _da_viagem(estado, candidato, com_partida=False):
        return _fora_da_viagem(estado, candidato, "hospedagem" if item.operacao == "definir_hospedagem" else "aeroporto")
    if item.operacao == "definir_hospedagem":
        planejada = _planejar_hospedagem(estado, item, candidato)
    else:
        planejada = _planejar_aeroporto(estado, item, candidato)
    if isinstance(planejada, PlanoDeAlteracao):
        return planejada
    operacao, avisos, ausentes = planejada
    try:
        novo = aplicar_ao_contexto(estado, operacao)
    except ExecucaoRecusada as erro:
        return _pergunta("operacao_recusada", f"{erro} Pode ajustar o pedido?")
    plano = _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=operacao.referencia,
        resumo=operacao.explicacao,
        operacoes=[operacao],
        avisos=avisos,
        informacoes_ausentes=ausentes,
        impactos=[_IMPACTO, *avisos],
    )
    return operacao, primitiva, plano, novo


def _hospedagens_do_estado(estado: ContextoDaViagem) -> list[tuple[DiaDoContexto, ParadaDoContexto]]:
    return [
        (dia, parada)
        for dia in _dias_ordenados(estado)
        for parada in sorted(dia.paradas, key=lambda p: p.ordem_no_dia)
        if parada.tipo_da_parada == "hospedagem"
    ]


def _cidades_do_dia(dia: DiaDoContexto) -> list[str]:
    return [p.cidade for p in dia.paradas if p.cidade and p.tipo_da_parada not in ("chegada", "livre", "deslocamento")]


def _mesma_cidade(esquerda: str | None, direita: str | None) -> bool:
    return bool(esquerda) and bool(direita) and _cidade_compativel(_normalizar_cidade(esquerda), _normalizar_cidade(direita))


def _perto(dia: DiaDoContexto, candidato: Candidato) -> bool:
    """Alguma parada localizada do dia a até o limite de vizinhança do candidato (linha reta, cálculo local)."""

    if candidato.latitude is None or candidato.longitude is None:
        return False
    return any(
        graus_em_km(float(candidato.latitude), float(candidato.longitude), lat, lon) <= LIMITE_DE_VIZINHANCA_EM_KM
        for lat, lon in pontos_localizados(dia)
    )


def _planejar_hospedagem(estado: ContextoDaViagem, item: ItemDeOperacao, candidato: Candidato | None):
    if candidato is None:
        return _pergunta("hospedagem_sem_lugar", "Qual é o hotel? Diga o nome para eu conferir no mapa.")
    dias = _dias_ordenados(estado)
    hospedagens = _hospedagens_do_estado(estado)
    dia: DiaDoContexto | None = None
    alvo: ParadaDoContexto | None = None

    def cobre(numero: int, dia_alvo: DiaDoContexto) -> tuple[DiaDoContexto, ParadaDoContexto] | None:
        """Hotel que vale no dia (D9: o último com dia ≤ ao dia), se for da cidade pedida ou da cidade do dia."""

        vigentes = [(d, p) for d, p in hospedagens if d.numero_do_dia <= numero]
        if not vigentes:
            return None
        d, p = vigentes[-1]
        da_cidade = _mesma_cidade(p.cidade, candidato.cidade) or any(_mesma_cidade(p.cidade, c) for c in _cidades_do_dia(dia_alvo))
        return (d, p) if da_cidade else None

    if item.numero_do_dia is not None:
        achado = _dia_ou_pergunta(estado, item.numero_do_dia)
        if isinstance(achado, PlanoDeAlteracao):
            return achado
        no_dia = [p for d, p in hospedagens if d.id == achado.id]
        if no_dia:
            dia, alvo = achado, no_dia[0]
        else:
            coberto = cobre(achado.numero_do_dia, achado)
            dia, alvo = coberto if coberto is not None else (achado, None)
    else:
        dias_da_cidade = [d for d in dias if any(_mesma_cidade(candidato.cidade, c) for c in _cidades_do_dia(d))]
        if dias_da_cidade:
            primeiro = dias_da_cidade[0]
            coberto = cobre(primeiro.numero_do_dia, primeiro)
            # Sem hotel que valha na cidade pedida, o novo entra no 1º dia dela (nunca troca o hotel de outra cidade).
            dia, alvo = coberto if coberto is not None else (primeiro, None)
        else:
            # N2/D11: o nome da cidade não casou com nenhum dia (município vizinho). A faixa vem da PROXIMIDADE: os dias cujas
            # paradas localizadas estão a até o limite de vizinhança do hotel pedido, a mesma regra que o validou.
            proximos = [d for d in dias if _perto(d, candidato)]
            if not proximos:
                if not hospedagens:
                    dia = dias[0]
                else:
                    opcoes = [f"Dia {d.numero_do_dia}: {p.nome_da_parada}" for d, p in hospedagens[:8]]
                    # R2: com `numero_do_dia=1` a chamada seguinte TROCA o hotel que o dia 1 já tem; o texto diz o que acontece.
                    dia1_tem_hotel = any(d.numero_do_dia == dias[0].numero_do_dia for d, _p in hospedagens)
                    ultima = (
                        f"Trocar a hospedagem do dia {dias[0].numero_do_dia}"
                        if dia1_tem_hotel
                        else f"Incluir como nova hospedagem no dia {dias[0].numero_do_dia}"
                    )
                    return _pergunta(
                        "hospedagem_ambigua",
                        f"Não sei a qual parte da viagem pertence {candidato.nome}. Qual hospedagem quer trocar?",
                        [*opcoes, ultima],
                    )
            else:
                escolhas = [cobre(x.numero_do_dia, x) or (x, None) for x in proximos]
                distintas = {(d.id, p.id if p is not None else None) for d, p in escolhas}
                if len(distintas) > 1 and any(p is not None for _d, p in escolhas):
                    opcoes = [f"Dia {d.numero_do_dia}: {p.nome_da_parada}" for d, p in hospedagens[:8]]
                    return _pergunta("hospedagem_ambigua", "Esse hotel fica perto de mais de uma parte da viagem. Qual hospedagem quer trocar?", opcoes)
                # Faixa coberta por um hotel: troca esse. Sem hotel que valha ali (outra cidade): hotel novo no 1º dia próximo.
                dia, alvo = escolhas[0]
    assert dia is not None
    cidade = candidato.cidade or (alvo.cidade if alvo else None) or next(iter(_cidades_do_dia(dia)), None)
    pais = candidato.pais or (alvo.pais if alvo else None) or next((p.pais for p in dia.paradas if p.pais), None)
    if not cidade or not pais:
        return _pergunta(
            "cidade_nao_confirmada",
            f"Não consegui confirmar pelo mapa em que cidade fica {candidato.nome}, então não posso defini-lo como hospedagem. Quer que eu procure outro hotel?",
            ["Procurar outro hotel", "Cancelar"],
        )
    nova = None if alvo is not None else uuid.uuid4()
    atual = alvo.nome_da_parada if alvo is not None else None
    explicacao = (
        f"Trocar a hospedagem {atual} por {candidato.nome} (dia {dia.numero_do_dia})."
        if atual
        else f"Definir {candidato.nome} como hospedagem (dia {dia.numero_do_dia})."
    )
    operacao = OperacaoPlanejada(
        referencia=f"definir_hospedagem:{dia.numero_do_dia}:{alvo.ordem_no_dia if alvo else 0}",
        tipo="definir_hospedagem",
        entidade="dia",
        id_do_dia=dia.id,
        id_da_parada=alvo.id if alvo else None,
        numero_do_dia=dia.numero_do_dia,
        ordem_no_dia=alvo.ordem_no_dia if alvo else None,
        nome_da_parada=atual,
        nome_novo=candidato.nome,
        cidade=cidade,
        pais=pais,
        nome_do_lugar_atual=atual,
        id_da_nova_parada=nova,
        explicacao=explicacao,
        justificativa="",
        valida=True,
        codigo=None,
    )
    avisos = [_AVISO_SEM_RESERVA]
    if alvo is not None:
        avisos.append(f"A nova hospedagem passa a valer para os dias seguintes em {cidade}.")
    else:
        avisos.append("Não havia hospedagem no roteiro: ela entra no fim do dia sem horário definido.")
    return operacao, avisos, []


def _planejar_aeroporto(estado: ContextoDaViagem, item: ItemDeOperacao, candidato: Candidato | None):
    chegada = item.operacao == "definir_aeroporto_chegada"
    dias = _dias_ordenados(estado)
    dia = dias[0] if chegada else dias[-1]
    texto_da_hora = item.hora_de_chegada if chegada else item.hora_de_saida
    hora = _ler_hora(texto_da_hora)
    antecedencia = None if chegada else item.margem_minutos
    if antecedencia is not None and not 0 <= antecedencia <= 1440:
        return _pergunta("margem_invalida", "A antecedência antes do voo deve ficar entre 0 e 24 horas. Qual você prefere?")
    rotulo = "chegada" if chegada else "saída"
    nome = candidato.nome if candidato is not None else None
    partes = [f"{'Chegar' if chegada else 'Sair'} pelo {nome}" if nome else f"Registrar o voo de {rotulo}"]
    partes.append(f"no dia {dia.numero_do_dia}")
    if hora is not None:
        partes.append(f"às {_texto_hora(_minutos(hora))}")
    explicacao = " ".join(partes) + "."
    atual = estado.viagem.aeroporto_de_chegada if chegada else estado.viagem.aeroporto_de_saida
    operacao = OperacaoPlanejada(
        referencia=f"{item.operacao}:{dia.numero_do_dia}:0",
        tipo=item.operacao,
        entidade="roteiro",
        id_do_dia=dia.id,
        numero_do_dia=dia.numero_do_dia,
        nome_novo=nome,
        cidade=candidato.cidade if candidato else None,
        pais=candidato.pais if candidato else None,
        hora_do_voo=hora,
        antecedencia_em_minutos=antecedencia,
        nome_do_lugar_atual=atual.nome_do_lugar if atual is not None else None,
        explicacao=explicacao,
        justificativa="",
        valida=True,
        codigo=None,
    )
    return operacao, [], (["hora_do_voo"] if hora is None else [])
