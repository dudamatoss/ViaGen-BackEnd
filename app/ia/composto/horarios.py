"""Períodos do dia, folgas, refeições e encaixe de horários.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import re
import uuid
from typing import Callable
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto
from app.servicos.recomendacoes import Candidato
from app.ia.composto.linguagem import _CLAUSULAS, _citada, _normal
from app.ia.composto.tipos import (
    ItemDeOperacao,
    _DURACAO_PADRAO,
    _FOLGA_ENTRE_ATIVIDADES,
    _JANELA_DO_DIA,
    _dias_ordenados,
    _ler_hora,
    _minutos,
    _texto_hora,
)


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
    ("almoço", ("almoco", "almocar"), (11 * 60, 15 * 60)),  # "almoçar tarde" também é pedido explícito (D-G1)
    ("jantar", ("jantar",), (18 * 60, 23 * 60)),
    ("café da manhã", ("cafe da manha",), (6 * 60, 10 * 60 + 30)),
)


_NAO_E_REFEICAO = re.compile(r"\b(lanch\w*|brunch|cafeteria|padaria|doceria|sorvet\w*|sobremesa|confeitaria|drinks?|pub|bar)\b|\bcafe\b(?!\s+da\s+manha)")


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
