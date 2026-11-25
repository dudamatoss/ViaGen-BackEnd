"""Resumo estruturado e curto de um plano de alteração (Tarefa 11, D3). Determinístico, sem modelo.

O cartão e a fala do assistente deixam de repetir a lista técnica de operações: o que a pessoa vê é
`entendi` (1 frase), `mudancas` (no máximo 4, operações parecidas agrupadas), `afetadas` (atividades) e,
quando há retirada ou reorganização, `motivo`. A explicação técnica de cada operação continua em
`plano.operacoes[].explicacao` (para um "ver detalhes").
"""

import re
from collections import OrderedDict
from datetime import time

from app.esquemas.alteracao import AtividadeAfetada, OperacaoPlanejada, PlanoDeAlteracao, ResumoEstruturado

MAXIMO_DE_MUDANCAS = 4
MAXIMO_DE_AFETADAS = 12
LIMITE_DO_ITEM = 140
LIMITE_DO_ENTENDI = 160
LIMITE_DO_MOTIVO = 200
LIMITE_DO_RESUMO_CURTO = 480

_ACAO = {
    "alterar_horarios": "horario",
    "remover_atividade": "removida",
    "adicionar_parada": "adicionada",
    "substituir_lugar": "trocada",
    "transferir_entre_dias": "movida",
    "reorganizar_sequencia": "reordenada",
    "definir_hospedagem": "hospedagem_definida",
}
# `motivo` só é preenchido por quem monta o plano quando há retirada ou reorganização (ver `ia/composto/`: `expansoes.py` e `hospedagem.py` montam o `motivo`).


def _corte(texto: str, limite: int) -> str:
    texto = " ".join(texto.split())
    if len(texto) <= limite:
        return texto
    return texto[: limite - 1].rstrip(" ,;:.") + "…"


def _hora(valor: time | None) -> str | None:
    return None if valor is None else f"{valor.hour:02d}:{valor.minute:02d}"


def _nomes(operacoes: list[OperacaoPlanejada], maximo: int = 2) -> str:
    nomes = [o.nome_da_parada for o in operacoes if o.nome_da_parada]
    visiveis = nomes[:maximo]
    resto = len(nomes) - len(visiveis)
    texto = ", ".join(visiveis)
    return f"{texto} e mais {resto}" if resto > 0 else texto


def _linha_unica(operacao: OperacaoPlanejada) -> str:
    nome = operacao.nome_da_parada or "A atividade"
    dia = operacao.numero_do_dia
    no_dia = f" (dia {dia})" if dia is not None else ""
    if operacao.tipo == "alterar_horarios":
        inicio, fim = _hora(operacao.hora_de_inicio), _hora(operacao.hora_de_fim)
        if inicio and fim:
            return f"{nome} passa para {inicio}–{fim}{no_dia}."
        if inicio:
            return f"{nome} passa a começar às {inicio}{no_dia}."
        return f"O horário de {nome} muda{no_dia}."
    if operacao.tipo == "remover_atividade":
        # A4: sem o nome: ele aparece em `afetadas` (acao "removida"); a linha não repete.
        return f"Uma atividade sai do roteiro{no_dia}."
    if operacao.tipo == "adicionar_parada":
        inicio = _hora(operacao.hora_de_inicio)
        quando = f" às {inicio}" if inicio else ""
        return f"{nome} entra no dia {dia}{quando}." if dia is not None else f"{nome} entra no roteiro{quando}."
    if operacao.tipo == "substituir_lugar":
        return f"{nome} é trocado por {operacao.nome_novo or 'outro lugar'}{no_dia}."
    if operacao.tipo == "transferir_entre_dias":
        return f"{nome} vai do dia {dia} para o dia {operacao.numero_do_dia_destino}."
    if operacao.tipo == "reorganizar_sequencia":
        return f"A ordem das atividades do dia {dia} muda." if dia is not None else "A ordem das atividades muda."
    if operacao.tipo == "definir_hospedagem":
        novo = operacao.nome_novo or "o novo hotel"
        antigo = operacao.nome_do_lugar_atual
        return f"Hospedagem: {antigo} → {novo}." if antigo else f"Hospedagem: {novo}."
    if operacao.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida"):
        rotulo = "Chegada" if operacao.tipo == "definir_aeroporto_chegada" else "Saída"
        hora = _hora(operacao.hora_do_voo)
        if operacao.nome_novo is None:
            return f"Voo de {rotulo.lower()} às {hora}." if hora else f"Voo de {rotulo.lower()}."
        return f"{rotulo}: {operacao.nome_novo}" + (f" às {hora}." if hora else ".")
    return "Uma mudança no roteiro."


def _linha_do_grupo(tipo: str, dia: int | None, destino: int | None, operacoes: list[OperacaoPlanejada]) -> str:
    operacoes = sorted(operacoes, key=lambda o: o.ordem_no_dia or 0)
    quantidade = len(operacoes)
    if quantidade == 1:
        return _corte(_linha_unica(operacoes[0]), LIMITE_DO_ITEM)
    nomes = _nomes(operacoes)
    onde = f"do dia {dia}" if dia is not None else "do roteiro"
    if tipo == "alterar_horarios":
        base = f"{quantidade} atividades {onde} têm o horário ajustado"
    elif tipo == "remover_atividade":
        return _corte(f"{quantidade} atividades saem do roteiro {onde}.", LIMITE_DO_ITEM)
    elif tipo == "adicionar_parada":
        base = f"{quantidade} lugares entram no dia {dia}" if dia is not None else f"{quantidade} lugares entram"
    elif tipo == "substituir_lugar":
        base = f"{quantidade} lugares são trocados {onde}"
    elif tipo == "transferir_entre_dias":
        base = f"{quantidade} atividades vão do dia {dia} para o dia {destino}"
    else:
        base = f"{quantidade} mudanças {onde}"
    return _corte(f"{base}: {nomes}." if nomes else f"{base}.", LIMITE_DO_ITEM)


def entendi_das_operacoes(operacoes: list[OperacaoPlanejada]) -> str:
    """Frase genérica do pedido quando a instrução que o originou não escreveu a sua."""

    if len(operacoes) == 1:
        operacao = operacoes[0]
        nome = operacao.nome_da_parada or "a atividade"
        frase = {
            "alterar_horarios": f"Você quer mudar o horário de {nome}.",
            "remover_atividade": f"Você quer tirar {nome} do roteiro.",
            "adicionar_parada": f"Você quer incluir {nome} no roteiro.",
            "substituir_lugar": f"Você quer trocar {nome} por {operacao.nome_novo or 'outro lugar'}.",
            "transferir_entre_dias": f"Você quer passar {nome} para o dia {operacao.numero_do_dia_destino}.",
            "reorganizar_sequencia": f"Você quer reordenar as atividades do dia {operacao.numero_do_dia}.",
            "definir_hospedagem": f"Você quer trocar a hospedagem para {operacao.nome_novo or 'outro hotel'}.",
            "definir_aeroporto_chegada": f"Você chega pelo {operacao.nome_novo or 'aeroporto'}.",
            "definir_aeroporto_saida": f"Você sai pelo {operacao.nome_novo or 'aeroporto'}.",
        }.get(operacao.tipo)
        if frase:
            return _corte(frase, LIMITE_DO_ENTENDI)
    return "Você pediu algumas mudanças no roteiro."


def montar_resumo_estruturado(
    operacoes: list[OperacaoPlanejada],
    *,
    entendi: str | None = None,
    motivo: str | None = None,
) -> ResumoEstruturado:
    # Troca de faixas (reordenação) pode mexer duas vezes na mesma atividade (parada provisória): vale a última.
    ultimos: dict[tuple, int] = {}
    for indice, operacao in enumerate(operacoes):
        if operacao.tipo == "alterar_horarios":
            ultimos[(operacao.numero_do_dia, operacao.nome_da_parada)] = indice
    operacoes = [
        o for i, o in enumerate(operacoes)
        if o.tipo != "alterar_horarios" or ultimos[(o.numero_do_dia, o.nome_da_parada)] == i
    ]
    grupos: "OrderedDict[tuple, list[OperacaoPlanejada]]" = OrderedDict()
    for operacao in operacoes:
        chave = (operacao.tipo, operacao.numero_do_dia, operacao.numero_do_dia_destino)
        grupos.setdefault(chave, []).append(operacao)
    # M8: retirada e troca de dia vêm primeiro: nunca caem em "outras mudanças".
    prioridade = {"remover_atividade": 0, "transferir_entre_dias": 1}
    ordenados = sorted(grupos.items(), key=lambda par: prioridade.get(par[0][0], 2))
    linhas: list[tuple[str, int]] = [
        (_linha_do_grupo(tipo, dia, destino, itens), len(itens)) for (tipo, dia, destino), itens in ordenados
    ]
    mostradas = linhas[:MAXIMO_DE_MUDANCAS]
    mais = sum(quantidade for _linha, quantidade in linhas[MAXIMO_DE_MUDANCAS:])  # só mudanças de horário/inclusão/ordem
    afetadas: list[AtividadeAfetada] = []
    vistas: set[tuple] = set()
    for operacao in operacoes:
        acao = _ACAO.get(operacao.tipo)
        nome = operacao.nome_novo if operacao.tipo == "definir_hospedagem" else operacao.nome_da_parada
        if acao is None or acao == "reordenada" or not nome:
            continue
        chave = (operacao.numero_do_dia, nome, acao)
        if chave in vistas or len(afetadas) >= MAXIMO_DE_AFETADAS:
            continue
        vistas.add(chave)
        afetadas.append(AtividadeAfetada(numero_do_dia=operacao.numero_do_dia, nome=_corte(nome, 120), acao=acao))
    return ResumoEstruturado(
        entendi=_corte(entendi or entendi_das_operacoes(operacoes), LIMITE_DO_ENTENDI),
        mudancas=[linha for linha, _ in mostradas],
        afetadas=afetadas,
        motivo=_corte(motivo, LIMITE_DO_MOTIVO) if motivo else None,
        mais_mudancas=mais,
    )


_TECNICO = re.compile(
    r"foi gravado|aplicadas juntas|não são apagados|catálogo|horário de visita não é marcado|lugar novo não é criado",
    re.IGNORECASE,
)


def separar_impactos(plano: PlanoDeAlteracao) -> PlanoDeAlteracao:
    """Impactos técnicos e repetições de aviso saem de `impactos` e vão para `detalhes` (A4).

    `impactos` fica só com consequências que a pessoa precisa ler. Nada é perdido: o texto técnico continua em
    `detalhes` e em `operacoes[].explicacao`.
    """

    avisos = set(plano.avisos)
    ficam: list[str] = []
    detalhes = list(plano.detalhes)
    for impacto in plano.impactos:
        if impacto in avisos or _TECNICO.search(impacto):
            if impacto not in detalhes:
                detalhes.append(impacto)
        else:
            ficam.append(impacto)
    return plano.model_copy(update={"impactos": ficam, "detalhes": detalhes})


def resumo_curto(resumo: ResumoEstruturado) -> str:
    """Texto corrido do resumo: vira `plano.resumo` e a fala do assistente. Sem lista numerada."""

    partes = [resumo.entendi, *resumo.mudancas]
    if resumo.mais_mudancas:
        partes.append(f"E mais {resumo.mais_mudancas} outra(s) mudança(s).")
    if resumo.motivo:
        partes.append(resumo.motivo)
    # O texto fica no histórico que o modelo relê: nele a retirada leva o nome (o cartão a mostra em `afetadas`).
    retiradas = [a.nome for a in resumo.afetadas if a.acao == "removida"]
    if retiradas:
        partes.append("Saem: " + ", ".join(retiradas[:4]) + ("…" if len(retiradas) > 4 else "") + ".")
    return _corte(" ".join(partes), LIMITE_DO_RESUMO_CURTO)
