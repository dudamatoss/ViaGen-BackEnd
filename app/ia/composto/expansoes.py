"""Expansão das instruções de alto nível (chegada, deslocar, ritmo, reordenação) em operações simples.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import uuid
from typing import Callable
from pydantic import ValidationError
from app.esquemas.alteracao import PlanoDeAlteracao
from app.ia.alteracao import ordem_pedida, _achar_parada, _esclarecer
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.servicos.recomendacoes import Candidato
from app.servicos.aplicar_alteracao import ordem_cronologica
from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES
from app.ia.composto.horarios import _REFEICOES
from app.ia.composto.linguagem import _normal
from app.ia.composto.tipos import (
    Expansao,
    ItemDeOperacao,
    Primitiva,
    _DURACAO_PADRAO,
    _FIM_DO_DIA,
    _FOLGA_ENTRE_ATIVIDADES,
    _JANELA_DO_DIA,
    _MARGEM_PADRAO,
    _MAXIMO_DE_RETIRADAS_AO_ADAPTAR,
    _MAXIMO_TRANQUILO_PADRAO,
    _MENOR_ATIVIDADE,
    _TIPOS_FIXOS,
    _TIPOS_FORA_DA_CONTA,
    _dia_ou_pergunta,
    _duracao,
    _hora,
    _ler_hora,
    _minutos,
    _ordenar_por_ordem_decrescente,
    _ordenar_por_ordem_decrescente_por_dia,
    _pergunta,
    _saida_horario,
    _saida_remover,
    _texto_hora,
)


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
