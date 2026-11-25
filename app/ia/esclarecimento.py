"""Pergunta objetiva de esclarecimento, montada pelo backend a partir do que falta.

O texto do modelo não é usado: ele pode citar nome interno, prometer horário ou pedir confirmação. A
pergunta nasce do código de recusa e do contexto autorizado (dias, atividades, parâmetros já entendidos),
e lista as alternativas reais (atividades do dia, dias da viagem). Nada aqui grava.
"""

from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import SaidaDeAlteracao
from app.ia.validacao import _compativel, _normalizar

LIMITE_DE_OPCOES = 8

_ACAO_POR_OPERACAO = {
    "adicionar_parada": "incluir a atividade",
    "remover_atividade": "remover a atividade",
    "substituir_lugar": "trocar o lugar",
    "alterar_horarios": "mudar o horário",
    "reorganizar_sequencia": "reorganizar o dia",
    "transferir_entre_dias": "mover a atividade de dia",
    "adaptar_preferencias": "adaptar o roteiro",
}


def _hora(parada: ParadaDoContexto) -> str:
    if parada.hora_de_inicio is None:
        return ""
    return f", {parada.hora_de_inicio.strftime('%H:%M')}"


def _opcoes_de_atividades(dia: DiaDoContexto, paradas: list[ParadaDoContexto] | None = None) -> list[str]:
    lista = sorted(paradas if paradas is not None else dia.paradas, key=lambda item: item.ordem_no_dia)
    return [f"{item.nome_da_parada} (dia {dia.numero_do_dia}{_hora(item)})" for item in lista[:LIMITE_DE_OPCOES]]


def _opcoes_de_dias(contexto: ContextoDaViagem) -> list[str]:
    if contexto.proposta is None:
        return []
    return [
        f"Dia {dia.numero_do_dia} ({dia.data_dia.strftime('%d/%m')})"
        for dia in contexto.proposta.dias[:LIMITE_DE_OPCOES]
    ]


def _faixa_de_dias(contexto: ContextoDaViagem) -> str:
    if contexto.proposta is None or not contexto.proposta.dias:
        return ""
    dias = [dia.numero_do_dia for dia in contexto.proposta.dias]
    return f"A viagem tem os dias {min(dias)} a {max(dias)}."


def _candidatas(dia: DiaDoContexto | None, saida: SaidaDeAlteracao) -> list[ParadaDoContexto]:
    nome = saida.parametros.nome_da_parada
    if dia is None or not nome:
        return []
    alvo = _normalizar(nome)
    return [parada for parada in dia.paradas if _compativel(_normalizar(parada.nome_da_parada), alvo)]


def faltas_do_pedido(saida: SaidaDeAlteracao) -> list[str]:
    """O que ainda falta para a operação pedida, em linguagem de pessoa (sem nome de campo)."""

    p = saida.parametros
    tem_atividade = bool(p.nome_da_parada) or p.ordem_no_dia is not None
    faltas: list[str] = []
    operacao = saida.operacao
    if operacao != "adaptar_preferencias" and p.numero_do_dia is None:
        faltas.append("o dia")
    if operacao in {"remover_atividade", "substituir_lugar", "alterar_horarios", "transferir_entre_dias"}:
        if not tem_atividade:
            faltas.append("a atividade")
    if operacao == "adicionar_parada":
        if not p.nome_da_parada:
            faltas.append("o nome do lugar")
        if not p.cidade:
            faltas.append("a cidade")
    if operacao == "substituir_lugar":
        if not p.nome_novo:
            faltas.append("o nome do novo lugar")
        if not p.cidade:
            faltas.append("a cidade do novo lugar")
    if operacao == "alterar_horarios" and p.hora_de_inicio is None and p.hora_de_fim is None:
        faltas.append("o novo horário")
    if operacao == "transferir_entre_dias" and (
        p.numero_do_dia_destino is None or p.numero_do_dia_destino == p.numero_do_dia
    ):
        faltas.append("o dia de destino")
    if operacao == "reorganizar_sequencia" and not p.nova_ordem:
        faltas.append("a nova ordem das atividades")
    return faltas


def _juntar(itens: list[str]) -> str:
    if len(itens) <= 1:
        return "".join(itens)
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def _lista(opcoes: list[str]) -> str:
    return "; ".join(f"{indice}. {item}" for indice, item in enumerate(opcoes, start=1))


def pergunta_de_esclarecimento(
    codigo: str,
    saida: SaidaDeAlteracao,
    contexto: ContextoDaViagem | None = None,
    dia: DiaDoContexto | None = None,
) -> tuple[str, list[str]]:
    """Devolve a pergunta e as alternativas. Sempre uma pergunta, nunca só uma recusa."""

    acao = _ACAO_POR_OPERACAO.get(saida.operacao, "fazer essa alteração")
    dias = [] if contexto is None else _opcoes_de_dias(contexto)

    if codigo in {"dia_inexistente", "data_fora_do_periodo"}:
        faixa = "" if contexto is None else _faixa_de_dias(contexto)
        abertura = (
            "Esse dia está fora do período da viagem."
            if codigo == "data_fora_do_periodo"
            else "Não encontrei esse dia no roteiro."
        )
        return f"{abertura} {faixa} De qual dia você quer falar?".replace("  ", " "), dias

    if codigo == "parada_inexistente":
        if dia is not None and dia.paradas:
            opcoes = _opcoes_de_atividades(dia)
            return (
                f"Não encontrei essa atividade no dia {dia.numero_do_dia}. "
                f"Qual destas você quer dizer? {_lista(opcoes)}.",
                opcoes,
            )
        return "Não encontrei essa atividade no roteiro. Qual é o nome dela e de que dia?", dias

    if codigo == "referencia_ambigua":
        candidatas = _candidatas(dia, saida)
        if len(candidatas) > 1 and dia is not None:
            opcoes = _opcoes_de_atividades(dia, candidatas)
            return (
                f"Mais de uma atividade combina com “{saida.parametros.nome_da_parada}”. "
                f"Qual delas? {_lista(opcoes)}.",
                opcoes,
            )
        if dia is not None and dia.paradas:
            opcoes = _opcoes_de_atividades(dia)
            return f"Qual atividade você quer dizer? {_lista(opcoes)}.", opcoes
        return "Qual atividade você quer dizer? Informe o nome e o dia.", dias

    if codigo == "lugar_ambiguo":
        nome = saida.parametros.nome_novo or saida.parametros.nome_da_parada or "esse lugar"
        return (
            f"“{nome}” combina com mais de um lugar da viagem. Qual é o correto? "
            "Diga a cidade ou o endereço.",
            [],
        )

    if codigo == "inclusao_sem_horario":
        nome = saida.parametros.nome_da_parada or "esse lugar"
        return f"Que horário você quer para “{nome}”? Diga a hora de início (e, se quiser, a de fim).", []

    if codigo in {"horario_invalido", "atividade_cruza_meia_noite"}:
        return (
            "O horário final precisa ser depois do inicial, no mesmo dia. "
            "Atividade que passa da meia-noite ainda não é suportada: "
            "posso terminar até 23:59 ou você pode dividir em duas atividades. Qual horário você prefere?",
            [],
        )

    if codigo == "horarios_conflitam_com_a_ordem":
        return (
            "Essa ordem contradiz os horários atuais, e reordenar não muda horários. "
            "Quer informar os novos horários das atividades? A ordem do dia se ajusta pelos horários.",
            [],
        )

    if codigo == "dia_destino_igual":
        return "Para qual outro dia você quer mover essa atividade?", dias

    if codigo == "operacao_nao_suportada":
        return "Não consegui montar essa alteração. Pode dizer, em uma frase, o que você quer mudar no roteiro?", []

    # informacao_insuficiente e demais códigos: pergunta a partir do que falta.
    faltas = faltas_do_pedido(saida)
    if faltas:
        opcoes: list[str] = []
        if "o dia" in faltas:
            opcoes = dias
        elif "a atividade" in faltas and dia is not None:
            opcoes = _opcoes_de_atividades(dia)
        return f"Para {acao}, preciso saber {_juntar(faltas)}. Pode me dizer?", opcoes
    return f"Quase lá. Para {acao}, falta um detalhe: pode dizer o dia e a atividade que você quer mudar?", dias
