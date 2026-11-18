"""Interpretação de uma alteração. Valida o plano e não grava o roteiro."""

import logging
import re
import unicodedata
from datetime import time

from pydantic import ValidationError

from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.contexto import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import (
    OPERACOES,
    ParadaCandidata,
    ParametrosDeAlteracao,
    SaidaDeAlteracao,
    SaidaDeGeracao,
)
from app.servicos.aplicar_alteracao import (
    ordem_apos_horario,
    ordem_cronologica,
    posicao_cronologica,
)
from app.ia.validacao import (
    CandidatoRejeitado,
    _cidades_permitidas,
    _compativel,
    _normalizar,
    lugar_da_parada,
    validar_candidato,
)

_CONFIRMACOES = frozenset(
    {
        "sim",
        "ok",
        "okay",
        "pode fazer",
        "pode ser",
        "confirmo",
        "confirma",
        "confirmado",
        "fechado",
        "isso",
        "pode aplicar",
        "aplica",
        "aplique",
    }
)
_PONTUACAO = re.compile(r"[.!?]+$")
_IMPACTO = "Nenhuma parada, dia, proposta ou trajeto foi gravado."


def confirmacao_solta(texto: str) -> bool:
    """Uma confirmação sem operação identificável não autoriza execução."""

    normal = _PONTUACAO.sub("", " ".join(texto.casefold().split()))
    return normal in _CONFIRMACOES


def plano_de_conversa(classificacao: str) -> PlanoDeAlteracao:
    """Pergunta, sugestão ou esclarecimento. Não há operação para confirmar."""

    textos = {
        "pergunta": "A mensagem foi tratada como pergunta. Nenhuma alteração foi executada.",
        "sugestao": "A mensagem foi tratada como sugestão. Nenhuma alteração foi executada.",
        "esclarecimento": "A mensagem precisa de esclarecimento. Nenhuma alteração foi executada.",
    }
    return _plano(
        classificacao=classificacao if classificacao in textos else "esclarecimento",
        resumo=textos.get(classificacao, textos["esclarecimento"]),
    )


def plano_de_confirmacao_solta() -> PlanoDeAlteracao:
    """A frase confirma, mas não diz qual operação."""

    return _plano(
        classificacao="esclarecimento",
        codigo="confirmacao_insuficiente",
        resumo="Não há nenhuma alteração aguardando confirmação. Nenhuma alteração foi executada.",
        informacoes_ausentes=["operacao_a_confirmar"],
    )


def plano_de_confirmacao_pendente() -> PlanoDeAlteracao:
    """A pessoa digitou 'sim' com uma alteração aguardando: a confirmação é o botão do cartão."""

    return _plano(
        classificacao="esclarecimento",
        codigo="confirmacao_pendente",
        resumo=(
            "Para aplicar, use o botão Confirmar alterações no cartão. "
            "Para desistir, use Cancelar."
        ),
    )


def plano_sem_proposta() -> PlanoDeAlteracao:
    """Sem proposta vigente não há parada para alterar."""

    return _plano(
        classificacao="esclarecimento",
        codigo="proposta_ausente",
        resumo="Não há proposta vigente para alterar. Nenhuma alteração foi executada.",
        informacoes_ausentes=["proposta_vigente"],
    )


def plano_de_falha_na_leitura(codigo: str) -> PlanoDeAlteracao:
    """A consulta da interpretação falhou. O roteiro permanece como estava."""

    return _plano(
        classificacao="esclarecimento",
        codigo=codigo,
        resumo="Não consegui analisar o pedido agora. Tente de novo em instantes. Nenhuma alteração foi executada.",
    )


def plano_de_resposta_invalida() -> PlanoDeAlteracao:
    """A forma da interpretação foi recusada. Não vira operação."""

    return _plano(
        classificacao="esclarecimento",
        codigo="resposta_invalida",
        resumo="Não consegui entender a alteração pedida. Diga a atividade e o novo horário. Nenhuma alteração foi executada.",
    )


_HORA = r"(?:[01]?\d|2[0-3])(?:[:h][0-5]\d|h|\s*horas?)"
# Só vale como janela o par ligado por conector de intervalo: "14:30 às 15:30", "14h a 15h",
# "14h-15h", "14 horas às 15 horas", "até". "de 12:00 para 13:00" (mover) não é janela.
_JANELA_CITADA = re.compile(
    rf"(?<![\d:])({_HORA})(?:\s+(?:às|as|até|ate|a)\s+|\s*[-–—]\s*)({_HORA})(?![\d:])",
    re.IGNORECASE,
)
# Hora cheia sem sufixo só com o "das" na frente ("das 14 às 15"): "de 10 a 12" pode ser outra coisa.
_JANELA_DE_HORA_CHEIA = re.compile(
    r"\bdas\s+(\d{1,2})\s+(?:às|as|até|ate)\s+(\d{1,2})(?![\d:/])",
    re.IGNORECASE,
)
_MOVER_HORARIO = re.compile(
    rf"\bde\s+({_HORA})\s+(?:para|pra)\s+(?:(?:as|às)\s+)?({_HORA})(?![\d:])",
    re.IGNORECASE,
)
_CAMPOS_INTERNOS = (
    "numero_do_dia", "numero_do_dia_destino", "ordem_no_dia", "ordem_no_dia_destino",
    "nome_da_parada", "nome_novo", "hora_de_inicio", "hora_de_fim", "nova_ordem",
    "informacoes_ausentes", "operacao", "parametros",
)
# Nome de operação, de consulta ou de campo do contrato: interno, nunca exibido à pessoa.
NOMES_INTERNOS = re.compile(
    r"\b(?:" + "|".join([*OPERACOES, "pesquisar_lugares", "medir_deslocamento", "propor_ordem", *_CAMPOS_INTERNOS])
    + r"|id_\w+)\b",
    re.IGNORECASE,
)
# "para as 14h", "para 14:30", "para as 14 horas". "para 2 horas" (sem às/as) é duração, não horário.
_PARA_HORA_CURTA = re.compile(
    r"\bpara\s+(?:(?:as|às)\s+)?((?:[01]?\d|2[0-3])(?:[:h][0-5]\d|h))(?![\d:])", re.IGNORECASE
)
_PARA_HORA_POR_EXTENSO = re.compile(
    r"\bpara\s+(?:as|às)\s+((?:[01]?\d|2[0-3])\s*horas?)\b", re.IGNORECASE
)
_NEGACAO = re.compile(r"\b(?:nao|nunca|jamais|sem)\b")
_DURACAO = re.compile(r"\bduracao\b|\bdurar\b|\bdure\b|\bduram\b|\bdurando\b|\bpor \d+\s*horas?\b")
_OUTRO_DIA = re.compile(
    r"\bamanha\b|\boutro dia\b|\bdia seguinte\b|\bproximo dia\b|\bontem\b"
    r"|\b(?:segunda|terca|quarta|quinta|sexta)(?:-feira)?\b|\bsabado\b|\bdomingo\b"
)
_FIM_DE_ORACAO_NORMAL = re.compile(r"[.;,!?\n]")


def _novos_inicios_citados(texto: str) -> list[time]:
    achados = [*_PARA_HORA_CURTA.findall(texto), *_PARA_HORA_POR_EXTENSO.findall(texto)]
    horas = [_hora_do_texto(item) for item in achados]
    return [hora for hora in horas if hora is not None]
_VERBO_DE_HORARIO = re.compile(
    r"\b(?:mude|mudar|altere|alterar|ajuste|ajustar|remarque|remarcar)\b"
)
_OPERACOES_COM_JANELA = frozenset({"alterar_horarios", "adicionar_parada"})


def _hora_do_texto(texto: str) -> time | None:
    achado = re.match(r"(\d{1,2})(?:[:h](\d{2}))?", texto.strip().lower())
    if achado is None:
        return None
    hora = int(achado.group(1))
    minuto = int(achado.group(2) or 0)
    return time(hora, minuto) if hora < 24 and minuto < 60 else None


# Janela dita sobre o horário de funcionamento do lugar ("ele abre das 9h às 17h") não é o pedido.
_FUNCIONAMENTO = re.compile(
    r"\b(?:abre|abrem|aberto|aberta|abertos|abertas|funciona|funcionam|funcionamento|fecha|fecham|fechado|fechada)\b"
)
_FIM_DE_ORACAO = re.compile(r"[.;,!?\n]")


def _janelas_citadas(texto: str) -> list[tuple[time, time]]:
    achados = [*_JANELA_CITADA.finditer(texto), *_JANELA_DE_HORA_CHEIA.finditer(texto)]
    janelas = []
    for achado in achados:
        oracao = _FIM_DE_ORACAO.split(texto[: achado.start()])[-1]
        if _FUNCIONAMENTO.search(_normalizar(oracao)):
            continue
        inicio, fim = _hora_do_texto(achado.group(1)), _hora_do_texto(achado.group(2))
        if inicio is not None and fim is not None:
            janelas.append((inicio, fim))
    return janelas


def _com_horarios_da_mensagem(saida: SaidaDeAlteracao, mensagem: str | None) -> SaidaDeAlteracao:
    """'Das X às Y' dito pela pessoa corrige o fim que o modelo omitiu ou errou.

    Só atua quando o modelo não deu fim, deu fim <= início (o erro visto) ou concorda com o início
    da janela. Um horário válido diferente do que a pessoa disse não é sobrescrito às cegas.
    """

    if saida.operacao not in _OPERACOES_COM_JANELA or not mensagem:
        return saida
    janelas = _janelas_citadas(mensagem)
    if len(janelas) != 1 or janelas[0][1] <= janelas[0][0]:
        return saida
    inicio_do_modelo = saida.parametros.hora_de_inicio
    fim_do_modelo = saida.parametros.hora_de_fim
    corrige = (
        fim_do_modelo is None
        or (inicio_do_modelo is not None and fim_do_modelo <= inicio_do_modelo)
        or inicio_do_modelo == janelas[0][0]
    )
    if not corrige:
        return saida
    parametros = saida.parametros.model_copy(
        update={"hora_de_inicio": janelas[0][0], "hora_de_fim": janelas[0][1]}
    )
    return saida.model_copy(update={"parametros": parametros})


def _deslocado(parada: ParadaDoContexto, novo_inicio: time) -> time | None:
    """Fim da atividade deslocada para `novo_inicio`, mantendo a duração.

    Passando da meia-noite devolve o próprio início, e a validação de fim <= início recusa.
    """

    if parada.hora_de_inicio is None or parada.hora_de_fim is None:
        return None
    duracao = (
        parada.hora_de_fim.hour * 60
        + parada.hora_de_fim.minute
        - parada.hora_de_inicio.hour * 60
        - parada.hora_de_inicio.minute
    )
    if duracao <= 0:
        return None
    fim = novo_inicio.hour * 60 + novo_inicio.minute + duracao
    if fim >= 24 * 60:
        return novo_inicio
    return time(fim // 60, fim % 60)


def _com_alvo_da_mensagem(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    mensagem: str | None,
) -> SaidaDeAlteracao:
    """Completa dia, atividade e horário quando a fala os dá sem ambiguidade.

    Preenche o que o interpretador deixou vazio: com o nome exato de uma única atividade e um
    horário inequívoco (janela ou "de A para B"), o pedido não vira esclarecimento. "De A para B"
    desloca a atividade: o início passa a ser B e a duração é mantida.
    """

    if saida.operacao != "alterar_horarios" or not mensagem or contexto.proposta is None:
        return saida
    parametros = saida.parametros
    mudancas: dict[str, object] = {}
    if parametros.nome_da_parada is None or parametros.numero_do_dia is None:
        achada = _unica_atividade_citada(contexto, mensagem)
        if achada is not None and parametros.numero_do_dia in (None, achada[0].numero_do_dia):
            dia, parada = achada
            if parametros.nome_da_parada is None:
                mudancas["nome_da_parada"] = parada.nome_da_parada
            if parametros.numero_do_dia is None:
                mudancas["numero_do_dia"] = dia.numero_do_dia
            if parametros.ordem_no_dia is None:
                # Fixa a atividade exata: "Museu" também casa com "Museu de arte" pelo nome.
                mudancas["ordem_no_dia"] = parada.ordem_no_dia
    parametros = parametros.model_copy(update=mudancas) if mudancas else parametros
    tem_janela = bool(_janelas_citadas(mensagem))
    if (
        not tem_janela
        and not _MOVER_HORARIO.search(mensagem)
        and parametros.hora_de_inicio is None
        and parametros.hora_de_fim is None
        and len(_novos_inicios_citados(mensagem)) == 1
    ):
        mudancas["hora_de_inicio"] = _novos_inicios_citados(mensagem)[0]
    movimentos = [] if tem_janela else _MOVER_HORARIO.findall(mensagem)
    if len(movimentos) == 1:
        novo_inicio = _hora_do_texto(movimentos[0][1])
        if novo_inicio is not None:
            parada = _parada_dos_parametros(contexto, saida, parametros)
            if parada is not None:
                mudancas["hora_de_inicio"] = novo_inicio
                mudancas["hora_de_fim"] = _deslocado(parada, novo_inicio)
            elif parametros.hora_de_inicio is None and parametros.hora_de_fim is None:
                mudancas["hora_de_inicio"] = novo_inicio
    if not mudancas:
        return saida
    parametros = saida.parametros.model_copy(update=mudancas)
    completa = (
        parametros.nome_da_parada is not None
        and parametros.numero_do_dia is not None
        and (parametros.hora_de_inicio is not None or parametros.hora_de_fim is not None)
    )
    return saida.model_copy(
        update={
            "parametros": parametros,
            "informacoes_ausentes": [] if completa else saida.informacoes_ausentes,
        }
    )


_VERBOS_DE_ALTERACAO = (
    "mude|muda|mudar|altere|alterar|ajuste|ajustar|remarque|remarcar|inclua|incluir|adicione|adicionar"
    "|acrescente|acrescentar|remova|remover|retire|retirar|tire|tirar|exclua|excluir|apague|apagar"
    "|troque|trocar|substitua|substituir|reordene|reordenar|reorganize|reorganizar|inverta|inverter"
    "|mova|mover|transfira|transferir|passe"
)
_PEDIDO_DE_ALTERACAO = re.compile(
    rf"\b(?P<verbo>{_VERBOS_DE_ALTERACAO})\b"
    rf"|\b(?:quero|queria|gostaria de|preciso|desejo|vou querer)\s+(?:\w+\s+){{0,2}}?(?P<infinitivo>(?:{_VERBOS_DE_ALTERACAO}))\b"
)


# Substantivo do roteiro: com ele (ou o nome de uma atividade) o verbo é mesmo pedido de alteração.
_ALVO_DO_ROTEIRO = re.compile(
    r"\b(?:atividades?|paradas?|passeios?|horarios?|roteiro|ordem|programacao|dias?\s+\d+)\b"
)


def _nomes_das_atividades(contexto: ContextoDaViagem | None) -> list[str]:
    if contexto is None or contexto.proposta is None:
        return []
    nomes = {
        _normalizar(parada.nome_da_parada)
        for dia in contexto.proposta.dias
        for parada in dia.paradas
    }
    return sorted((nome for nome in nomes if len(nome) >= 4), key=len, reverse=True)


def pedido_de_alteracao(mensagem: str, contexto: ContextoDaViagem | None = None) -> bool:
    """A fala pede para mudar, incluir, remover, reordenar ou trocar algo DO ROTEIRO.

    Usado para cancelar a pendente anterior quando o modelo não classificou o pedido como alteração.
    Exige verbo de alteração e um alvo do roteiro na fala (nome de atividade do contexto ou um
    substantivo como atividade, passeio, horário, "dia N", roteiro, ordem). Pergunta e negação antes
    do verbo, na mesma oração, não contam: "passe pelo museu" ou "ajuste o texto" não cancelam nada.
    """

    if "?" in mensagem:
        return False
    normal = _normalizar(mensagem)
    if not (_ALVO_DO_ROTEIRO.search(normal) or any(nome in normal for nome in _nomes_das_atividades(contexto))):
        return False
    for achado in _PEDIDO_DE_ALTERACAO.finditer(normal):
        antes = _FIM_DE_ORACAO_NORMAL.split(normal[: achado.start()])[-1]
        if not _NEGACAO.search(antes):
            return True
    return False


def saida_de_horario_inequivoco(contexto: ContextoDaViagem, mensagem: str) -> SaidaDeAlteracao | None:
    """Pedido claro de mudar o horário de uma atividade de nome único: dispensa a classificação do modelo.

    Exige verbo de mudança, nada de pergunta, o nome exato de UMA atividade e um horário inequívoco
    (janela, "de A para B" ou "para as X"). O resto (dia, ordem, horários) o planejador completa.
    """

    if contexto.proposta is None or "?" in mensagem:
        return None
    normal = _normalizar(mensagem)
    verbo = _VERBO_DE_HORARIO.search(normal)
    if verbo is None or _DURACAO.search(normal):
        return None
    # Negação antes do verbo, na mesma oração: "não mude o almoço para as 14h" é o oposto do pedido.
    antes_do_verbo = _FIM_DE_ORACAO_NORMAL.split(normal[: verbo.start()])[-1]
    if _NEGACAO.search(antes_do_verbo):
        return None
    achada = _unica_atividade_citada(contexto, mensagem)
    if achada is None:
        return None
    # Outro dia na fala é troca de dia (transferir): fica com o interpretador. Os nomes das
    # atividades saem antes ("Museu do Amanhã" não é "amanhã").
    sem_nomes = normal
    for nome in _nomes_das_atividades(contexto):
        sem_nomes = sem_nomes.replace(nome, " ")
    if _OUTRO_DIA.search(sem_nomes) or any(
        int(numero) != achada[0].numero_do_dia for numero in re.findall(r"\bdia\s+(\d+)", sem_nomes)
    ):
        return None
    janelas = _janelas_citadas(mensagem)
    if janelas:
        inequivoco = len(janelas) == 1 and janelas[0][1] > janelas[0][0]
    elif _MOVER_HORARIO.search(mensagem):
        inequivoco = len(_MOVER_HORARIO.findall(mensagem)) == 1
    else:
        inequivoco = len(_novos_inicios_citados(mensagem)) == 1
    if not inequivoco:
        return None
    return SaidaDeAlteracao(
        texto="Alterar o horário.",
        operacao="alterar_horarios",
        parametros=ParametrosDeAlteracao(),
    )


def _parada_dos_parametros(contexto: ContextoDaViagem, saida: SaidaDeAlteracao, parametros):
    dia = next(
        (item for item in contexto.proposta.dias if item.numero_do_dia == parametros.numero_do_dia),
        None,
    )
    if dia is None:
        return None
    parada, _erro = _achar_parada(dia, saida.model_copy(update={"parametros": parametros}))
    return parada


def _unica_atividade_citada(contexto: ContextoDaViagem, mensagem: str):
    texto = _normalizar(mensagem)
    achadas = [
        (dia, parada, _normalizar(parada.nome_da_parada))
        for dia in contexto.proposta.dias
        for parada in dia.paradas
        if len(_normalizar(parada.nome_da_parada)) >= 4 and _normalizar(parada.nome_da_parada) in texto
    ]
    # "Museu" contido em "Museu de arte" não é uma segunda atividade: vale o nome mais específico.
    achadas = [
        item for item in achadas
        if not any(item[2] != outro[2] and item[2] in outro[2] for outro in achadas)
    ]
    if len(achadas) != 1:
        return None
    return achadas[0][0], achadas[0][1]


def planejar_alteracao(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    mensagem: str | None = None,
) -> PlanoDeAlteracao:
    """Resolve a operação no contexto autorizado. Não escreve no banco."""

    saida = _com_horarios_da_mensagem(saida, mensagem)
    saida = _com_alvo_da_mensagem(contexto, saida, mensagem)
    if saida.informacoes_ausentes:
        return _plano(
            classificacao="esclarecimento",
            codigo="informacao_insuficiente",
            resumo="Falta informação para identificar a alteração. Nenhuma alteração foi executada.",
            informacoes_ausentes=[item for item in saida.informacoes_ausentes if not NOMES_INTERNOS.search(item.casefold())],
            avisos=[],
            )
    proposta = contexto.proposta
    if proposta is None:
        return plano_sem_proposta()
    if saida.operacao == "adaptar_preferencias":
        return _adaptar(contexto, saida)
    if saida.operacao == "reorganizar_sequencia":
        return _reorganizar(contexto, saida)
    if saida.operacao == "adicionar_parada":
        return _adicionar(contexto, saida)
    return _sobre_parada(contexto, saida)


def _adicionar(contexto: ContextoDaViagem, saida: SaidaDeAlteracao) -> PlanoDeAlteracao:
    dia, erro = _dia_pedido(contexto, saida.parametros.numero_do_dia)
    if erro is not None or dia is None:
        return _esclarecer(erro or "dia_inexistente", saida)
    parametros = saida.parametros
    if not _cidade_permitida(contexto, parametros.cidade or ""):
        return _interpretada(contexto, saida, dia, None, "destino_extra", "A cidade não pertence à viagem.")
    ordenadas = sorted(dia.paradas, key=lambda item: item.ordem_no_dia)
    ordem = parametros.ordem_no_dia
    if parametros.hora_de_inicio is not None or ordem is None:
        # Com horário, a posição é a cronológica e a ordem do modelo é ignorada.
        ordem = _ordem_cronologica(dia, parametros.hora_de_inicio)
    if _conflito(dia, parametros.hora_de_inicio, parametros.hora_de_fim, None):
        return _interpretada(
            contexto,
            saida,
            dia,
            None,
            "horarios_sobrepostos",
            "O horário pedido cruza outra atividade do dia.",
            ordem_no_dia=ordem,
        )
    lugar = _lugar(contexto, parametros.nome_da_parada or "", parametros.cidade or "", parametros.pais or "", parametros)
    if lugar == "ambiguo":
        return _esclarecer("lugar_ambiguo", saida)
    avisos = [] if lugar is not None else ["O lugar não está no catálogo desta viagem e não será criado agora."]
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="adicionar_parada",
            entidade="parada",
            dia=dia,
            parada=None,
            ordem_no_dia=ordem,
            nome_da_parada=_curto(parametros.nome_da_parada),
            cidade=_curto(parametros.cidade),
            pais=_curto(parametros.pais),
            hora_de_inicio=parametros.hora_de_inicio,
            hora_de_fim=parametros.hora_de_fim,
            id_do_lugar=lugar,
            explicacao=_explicacao_da_inclusao(parametros, dia),
            codigo=None,
            valida=True,
        ),
        [_IMPACTO, "Um lugar novo não é criado. O horário de visita não é marcado como verificado.", *avisos],
        avisos,
    )


def _explicacao_da_inclusao(parametros, dia: DiaDoContexto) -> str:
    texto = f"Incluir {_curto(parametros.nome_da_parada)} no dia {dia.numero_do_dia}"
    if parametros.hora_de_inicio is not None and parametros.hora_de_fim is not None:
        texto += f", das {_hora(parametros.hora_de_inicio)} às {_hora(parametros.hora_de_fim)}"
    return texto + "."


def _ordem_cronologica(dia: DiaDoContexto, inicio: time | None) -> int:
    """Ordem em que uma atividade com este início entra no dia sem ficar atrás de outra mais tarde."""

    ordenadas = sorted(dia.paradas, key=lambda item: item.ordem_no_dia)
    indice = posicao_cronologica([item.hora_de_inicio for item in ordenadas], inicio)
    if indice < len(ordenadas):
        return ordenadas[indice].ordem_no_dia
    return max((parada.ordem_no_dia for parada in dia.paradas), default=0) + 1


def _sobre_parada(contexto: ContextoDaViagem, saida: SaidaDeAlteracao) -> PlanoDeAlteracao:
    dia, erro = _dia_pedido(contexto, saida.parametros.numero_do_dia)
    if erro is not None or dia is None:
        return _esclarecer(erro or "dia_inexistente", saida)
    parada, codigo = _achar_parada(dia, saida)
    if parada is None:
        return _esclarecer(codigo or "parada_inexistente", saida)
    if saida.operacao == "remover_atividade":
        return _validada(
            contexto,
            saida,
            _montar(
                saida,
                tipo="remover_atividade",
                entidade="parada",
                dia=dia,
                parada=parada,
                explicacao=f"Retirar {parada.nome_da_parada} do dia {dia.numero_do_dia}.",
                codigo=None,
                valida=True,
            ),
            [_IMPACTO, "Os trajetos ligados a essa parada não são apagados nesta etapa."],
        )
    if saida.operacao == "substituir_lugar":
        return _substituir(contexto, saida, dia, parada)
    if saida.operacao == "alterar_horarios":
        return _horarios(contexto, saida, dia, parada)
    if saida.operacao == "transferir_entre_dias":
        return _transferir(contexto, saida, dia, parada)
    return _esclarecer("operacao_nao_suportada", saida)


def _substituir(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    dia: DiaDoContexto,
    parada: ParadaDoContexto,
) -> PlanoDeAlteracao:
    parametros = saida.parametros
    if not _cidade_permitida(contexto, parametros.cidade or ""):
        return _interpretada(contexto, saida, dia, parada, "destino_extra", "A cidade nova não pertence à viagem.")
    lugar = _lugar(contexto, parametros.nome_novo or "", parametros.cidade or "", parametros.pais or "", parametros)
    if lugar == "ambiguo":
        return _esclarecer("lugar_ambiguo", saida)
    avisos = [] if lugar is not None else ["O lugar novo não está no catálogo desta viagem e não será criado agora."]
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="substituir_lugar",
            entidade="parada",
            dia=dia,
            parada=parada,
            nome_novo=_curto(parametros.nome_novo),
            cidade=_curto(parametros.cidade),
            pais=_curto(parametros.pais),
            id_do_lugar=lugar,
            explicacao=(
                f"Trocar {parada.nome_da_parada} por {_curto(parametros.nome_novo)} "
                f"no dia {dia.numero_do_dia}."
            ),
            codigo=None,
            valida=True,
        ),
        [_IMPACTO, *avisos],
        avisos,
    )


def _horarios(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    dia: DiaDoContexto,
    parada: ParadaDoContexto,
) -> PlanoDeAlteracao:
    parametros = saida.parametros
    inicio = parametros.hora_de_inicio if parametros.hora_de_inicio is not None else parada.hora_de_inicio
    fim = parametros.hora_de_fim if parametros.hora_de_fim is not None else parada.hora_de_fim
    if parametros.hora_de_inicio is not None and parametros.hora_de_fim is None:
        # Novo início sem fim informado desloca a atividade e mantém a duração.
        deslocado = _deslocado(parada, parametros.hora_de_inicio)
        if deslocado is not None:
            fim = deslocado
    explicacao = (
        f"Mudar o horário de {parada.nome_da_parada} no dia {dia.numero_do_dia}. "
        f"Horário atual: {_hora(parada.hora_de_inicio)}–{_hora(parada.hora_de_fim)}. "
        f"Horário pedido: {_hora(inicio)}–{_hora(fim)}."
    )
    if inicio is not None and fim is not None and fim <= inicio:
        return _esclarecer("horario_invalido", saida)
    if _conflito(dia, inicio, fim, parada.id):
        return _interpretada(contexto, saida, dia, parada, "horarios_sobrepostos", explicacao)
    avisos = []
    if inicio is None or fim is None:
        avisos.append("Só um dos horários foi informado.")
    nova_ordem = (
        ordem_apos_horario(
            [(item.ordem_no_dia, item.hora_de_inicio) for item in dia.paradas],
            parada.ordem_no_dia,
            inicio,
        )
        if parametros.hora_de_inicio is not None
        else []
    )
    impactos = [_IMPACTO, *avisos]
    if nova_ordem:
        # O horário tira a atividade da ordem cronológica: a posição segue o horário.
        explicacao = f"{explicacao} {_texto_da_ordem(dia, nova_ordem)}"
        impactos.append("A ordem do dia muda pelo horário. Os deslocamentos do dia serão recalculados depois da confirmação.")
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="alterar_horarios",
            entidade="parada",
            dia=dia,
            parada=parada,
            hora_de_inicio=inicio,
            hora_de_fim=fim,
            nova_ordem=nova_ordem,
            explicacao=explicacao,
            codigo=None,
            valida=True,
        ),
        impactos,
        avisos,
    )


def _transferir(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    dia: DiaDoContexto,
    parada: ParadaDoContexto,
) -> PlanoDeAlteracao:
    destino, erro = _dia_pedido(contexto, saida.parametros.numero_do_dia_destino)
    if destino is None or erro == "dia_inexistente":
        return _esclarecer("dia_inexistente", saida)
    if erro is not None:
        return _esclarecer(erro, saida)
    if destino.numero_do_dia == dia.numero_do_dia:
        return _esclarecer("dia_destino_igual", saida)
    ordem = _ordem_cronologica(destino, parada.hora_de_inicio)
    if _conflito(destino, parada.hora_de_inicio, parada.hora_de_fim, None):
        return _interpretada(
            contexto,
            saida,
            dia,
            parada,
            "horarios_sobrepostos",
            "O horário da parada cruza uma atividade do dia de destino.",
            numero_do_dia_destino=destino.numero_do_dia,
            ordem_no_dia_destino=ordem,
        )
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="transferir_entre_dias",
            entidade="parada",
            dia=dia,
            parada=parada,
            numero_do_dia_destino=destino.numero_do_dia,
            ordem_no_dia_destino=ordem,
            explicacao=(
                f"Mover {parada.nome_da_parada} do dia {dia.numero_do_dia} "
                f"para o dia {destino.numero_do_dia}."
            ),
            codigo=None,
            valida=True,
        ),
        [
            _IMPACTO,
            "A parada entra no dia de destino na posição do horário dela (no fim, sem horário). Os deslocamentos afetados são calculados de novo depois da confirmação.",
        ],
    )


def _reorganizar(contexto: ContextoDaViagem, saida: SaidaDeAlteracao) -> PlanoDeAlteracao:
    dia, erro = _dia_pedido(contexto, saida.parametros.numero_do_dia)
    if erro is not None or dia is None:
        return _esclarecer(erro or "dia_inexistente", saida)
    atuais = [parada.ordem_no_dia for parada in sorted(dia.paradas, key=lambda item: item.ordem_no_dia)]
    pedidas = list(saida.parametros.nova_ordem or [])
    completa = _completar_ordem(atuais, pedidas)
    if completa is None and len(pedidas) == 1:
        parada, falha = _achar_parada(dia, saida)
        if falha == "referencia_ambigua":
            return _esclarecer(falha, saida)
        if parada is not None:
            completa = _mover_atividade(atuais, parada.ordem_no_dia, pedidas[0])
    if completa is None:
        if not pedidas:
            return _esclarecer("informacao_insuficiente", saida)
        logging.getLogger("viagen.ia").warning(
            "ordem incompativel atuais=%s pedidas=%s",
            atuais,
            pedidas,
        )
        return _interpretada(
            contexto,
            saida,
            dia,
            None,
            "ordem_incompativel",
            "A nova ordem não corresponde às atividades deste dia.",
        )
    if completa == atuais:
        return _interpretada(
            contexto,
            saida,
            dia,
            None,
            "ordem_incompativel",
            f"A ordem pedida já é a ordem deste dia. {_texto_da_ordem_atual(dia, atuais)}",
        )
    por_ordem = {parada.ordem_no_dia: parada for parada in dia.paradas}
    if not ordem_cronologica([por_ordem[numero].hora_de_inicio for numero in completa]):
        return _esclarecer("horarios_conflitam_com_a_ordem", saida)
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="reorganizar_sequencia",
            entidade="dia",
            dia=dia,
            parada=None,
            nova_ordem=completa,
            explicacao=_texto_da_ordem(dia, completa),
            codigo=None,
            valida=True,
        ),
        [
            _IMPACTO,
            "A ordem mudaria. Os horários das atividades continuam os mesmos.",
            "Os deslocamentos afetados são calculados de novo depois da confirmação.",
        ],
    )


def _completar_ordem(atuais: list[int], pedidas: list[int]) -> list[int] | None:
    """Sequência completa, ou a troca só das atividades citadas, sem apagar as outras."""

    if not pedidas or len(pedidas) != len(set(pedidas)):
        return None
    if any(numero not in atuais for numero in pedidas):
        return None
    if sorted(pedidas) == sorted(atuais):
        return pedidas
    if len(pedidas) < 2 or len(pedidas) >= len(atuais):
        return None
    mencionadas = set(pedidas)
    posicoes = [indice for indice, numero in enumerate(atuais) if numero in mencionadas]
    if len(posicoes) != len(pedidas):
        return None
    resultado = list(atuais)
    for indice, numero in zip(posicoes, pedidas, strict=True):
        resultado[indice] = numero
    if sorted(resultado) != sorted(atuais):
        return None
    return resultado


def _mover_atividade(atuais: list[int], origem: int, destino: int) -> list[int] | None:
    if origem not in atuais or destino < 1 or destino > len(atuais):
        return None
    sequencia = [numero for numero in atuais if numero != origem]
    sequencia.insert(destino - 1, origem)
    return sequencia


def _texto_da_ordem_atual(dia: DiaDoContexto, atuais: list[int]) -> str:
    nomes = {parada.ordem_no_dia: parada.nome_da_parada for parada in dia.paradas}
    linhas = [f"{indice}. {nomes.get(numero, str(numero))}" for indice, numero in enumerate(atuais, start=1)]
    return f"Ordem atual do dia {dia.numero_do_dia}: {'; '.join(linhas)}."


def _texto_da_ordem(dia: DiaDoContexto, completa: list[int]) -> str:
    nomes = {parada.ordem_no_dia: parada.nome_da_parada for parada in dia.paradas}
    linhas = [f"{indice}. {nomes.get(numero, str(numero))}" for indice, numero in enumerate(completa, start=1)]
    return f"A nova ordem do dia {dia.numero_do_dia} seria: {'; '.join(linhas)}."


def _adaptar(contexto: ContextoDaViagem, saida: SaidaDeAlteracao) -> PlanoDeAlteracao:
    if saida.candidato is None:
        return _esclarecer("informacao_insuficiente", saida)
    embrulho = SaidaDeGeracao(
        texto=saida.texto,
        candidato=saida.candidato,
        informacoes_ausentes=[],
        avisos=list(saida.avisos),
    )
    try:
        validar_candidato(contexto, embrulho, exigir_conteudo=False)
    except CandidatoRejeitado as erro:
        return _interpretada(contexto, saida, None, None, erro.codigo, "O roteiro proposto não confere com a viagem.")
    return _validada(
        contexto,
        saida,
        _montar(
            saida,
            tipo="adaptar_preferencias",
            entidade="roteiro",
            dia=None,
            parada=None,
            explicacao="Adaptar o roteiro às preferências já gravadas.",
            codigo=None,
            valida=True,
        ),
        [_IMPACTO, "O candidato foi conferido e descartado. A proposta vigente não muda."],
    )


def _dia_pedido(
    contexto: ContextoDaViagem,
    numero: int | None,
) -> tuple[DiaDoContexto | None, str | None]:
    if numero is None or contexto.proposta is None:
        return None, "dia_inexistente"
    dia = next((item for item in contexto.proposta.dias if item.numero_do_dia == numero), None)
    if dia is None:
        return None, "dia_inexistente"
    viagem = contexto.viagem
    if dia.data_dia < viagem.data_de_inicio or dia.data_dia > viagem.data_de_termino:
        return dia, "data_fora_do_periodo"
    return dia, None


def _achar_parada(
    dia: DiaDoContexto,
    saida: SaidaDeAlteracao,
) -> tuple[ParadaDoContexto | None, str | None]:
    parametros = saida.parametros
    por_ordem = None
    if parametros.ordem_no_dia is not None:
        por_ordem = next(
            (parada for parada in dia.paradas if parada.ordem_no_dia == parametros.ordem_no_dia),
            None,
        )
    por_nome = []
    if parametros.nome_da_parada:
        alvo = _normalizar(parametros.nome_da_parada)
        por_nome = [
            parada
            for parada in dia.paradas
            if _compativel(_normalizar(parada.nome_da_parada), alvo)
        ]
    if parametros.ordem_no_dia is not None and parametros.nome_da_parada:
        if por_ordem is None and not por_nome:
            return None, "parada_inexistente"
        if por_ordem is None or por_ordem not in por_nome:
            return None, "referencia_ambigua"
        return por_ordem, None
    if parametros.ordem_no_dia is not None:
        if por_ordem is None:
            return None, "parada_inexistente"
        return por_ordem, None
    if len(por_nome) == 1:
        return por_nome[0], None
    if not por_nome:
        return None, "parada_inexistente"
    return None, "referencia_ambigua"


def _cidade_permitida(contexto: ContextoDaViagem, cidade: str) -> bool:
    alvo = _normalizar(cidade)
    return any(_compativel(alvo, permitida) for permitida in _cidades_permitidas(contexto))


def _lugar(contexto, nome: str, cidade: str, pais: str, parametros):
    try:
        parada = ParadaCandidata(
            ordem_no_dia=1,
            nome_da_parada=nome,
            cidade=cidade,
            pais=pais,
            hora_de_inicio=parametros.hora_de_inicio,
            hora_de_fim=parametros.hora_de_fim,
        )
    except (ValueError, ValidationError):
        return None
    achados = _lugares_compativeis(contexto, parada)
    if len(achados) > 1:
        return "ambiguo"
    return lugar_da_parada(contexto, parada)


def _lugares_compativeis(contexto: ContextoDaViagem, parada: ParadaCandidata) -> list[object]:
    achados = []
    for lugar in _catalogo(contexto):
        if not _compativel(_normalizar(lugar.nome_do_lugar), _normalizar(parada.nome_da_parada)):
            continue
        if lugar.cidade and not _compativel(_normalizar(lugar.cidade), _normalizar(parada.cidade)):
            continue
        if lugar.pais and not _compativel(_normalizar(lugar.pais), _normalizar(parada.pais)):
            continue
        achados.append(lugar)
    return achados


def _catalogo(contexto: ContextoDaViagem):
    vistos = []
    if contexto.viagem.lugar_de_partida is not None:
        vistos.append(contexto.viagem.lugar_de_partida)
    for destino in contexto.destinos:
        if destino.lugar is not None:
            vistos.append(destino.lugar)
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                if parada.lugar is not None:
                    vistos.append(parada.lugar)
    unicos = []
    ids = set()
    for lugar in vistos:
        if lugar.id in ids:
            continue
        ids.add(lugar.id)
        unicos.append(lugar)
    return unicos


def _conflito(
    dia: DiaDoContexto,
    inicio: time | None,
    fim: time | None,
    ignorar,
) -> bool:
    if inicio is None or fim is None:
        return False
    for parada in dia.paradas:
        if ignorar is not None and parada.id == ignorar:
            continue
        if parada.hora_de_inicio is None or parada.hora_de_fim is None:
            continue
        if inicio < parada.hora_de_fim and parada.hora_de_inicio < fim:
            return True
    return False


def _esclarecer(codigo: str, saida: SaidaDeAlteracao) -> PlanoDeAlteracao:
    textos = {
        "dia_inexistente": "O dia indicado não pertence à proposta vigente.",
        "dia_destino_igual": "O dia de destino precisa ser outro dia da mesma viagem.",
        "data_fora_do_periodo": "A data do dia está fora do período da viagem.",
        "parada_inexistente": "A parada indicada não pertence à proposta vigente.",
        "referencia_ambigua": "A referência casa com mais de uma atividade. Nada foi presumido.",
        "lugar_ambiguo": "O lugar casa com mais de um cadastro. Nada foi presumido.",
        "informacao_insuficiente": "Falta informação para identificar a alteração.",
        "horarios_conflitam_com_a_ordem": (
            "A ordem pedida contradiz os horários atuais das atividades, e reordenar não muda horários. "
            "Basta informar os novos horários: a ordem do dia se ajusta pelos horários."
        ),
        "operacao_nao_suportada": "A operação não está preparada.",
        "horario_invalido": "O horário final precisa ser depois do inicial.",
    }
    return _plano(
        classificacao="esclarecimento",
        codigo=codigo,
        resumo=f"{textos.get(codigo, 'A alteração não ficou clara.')} Nenhuma alteração foi executada.",
        informacoes_ausentes=[codigo],
        avisos=[],
    )


def _interpretada(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    dia: DiaDoContexto | None,
    parada: ParadaDoContexto | None,
    codigo: str,
    explicacao: str,
    **campos,
) -> PlanoDeAlteracao:
    if saida.parametros.numero_do_dia is not None and dia is not None and _dia_pedido(contexto, dia.numero_do_dia)[1]:
        return _esclarecer("data_fora_do_periodo", saida)
    if parada is None and saida.parametros.nome_da_parada and "nome_da_parada" not in campos:
        campos["nome_da_parada"] = _curto(saida.parametros.nome_da_parada)
    entidade = "roteiro" if saida.operacao == "adaptar_preferencias" else "dia" if saida.operacao == "reorganizar_sequencia" else "parada"
    operacao = _montar(
        saida,
            tipo=saida.operacao,
            entidade=entidade,
        dia=dia,
        parada=parada,
        explicacao=explicacao,
        codigo=codigo,
        valida=False,
        **campos,
    )
    return _plano(
        classificacao="alteracao",
        situacao="interpretada",
        codigo=codigo,
        resumo=f"{explicacao} A alteração não foi validada e não foi executada.",
        operacoes=[operacao],
        avisos=[explicacao],
        impactos=[_IMPACTO],
    )


def _validada(
    contexto: ContextoDaViagem,
    saida: SaidaDeAlteracao,
    operacao: OperacaoPlanejada,
    impactos: list[str],
    avisos: list[str] | None = None,
) -> PlanoDeAlteracao:
    del contexto
    return _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=operacao.referencia,
        resumo=operacao.explicacao,
        operacoes=[operacao],
        avisos=[*(avisos or [])],
        impactos=impactos,
    )


def _montar(saida: SaidaDeAlteracao, **campos) -> OperacaoPlanejada:
    hora_inicio = campos.get("hora_de_inicio", saida.parametros.hora_de_inicio)
    hora_fim = campos.get("hora_de_fim", saida.parametros.hora_de_fim)
    dia = campos.pop("dia", None)
    parada = campos.pop("parada", None)
    tipo = campos.pop("tipo")
    numero = campos.pop("numero_do_dia", None if dia is None else dia.numero_do_dia)
    ordem = campos.pop("ordem_no_dia", None if parada is None else parada.ordem_no_dia)
    destino = campos.pop("numero_do_dia_destino", saida.parametros.numero_do_dia_destino)
    operacao = OperacaoPlanejada(
        referencia="pendente",
        tipo=tipo,
        entidade=campos.pop("entidade"),
        id_do_dia=None if dia is None else dia.id,
        id_da_parada=None if parada is None else parada.id,
        id_do_lugar=campos.pop("id_do_lugar", None),
        numero_do_dia=numero,
        numero_do_dia_destino=destino,
        ordem_no_dia=ordem,
        ordem_no_dia_destino=campos.pop("ordem_no_dia_destino", None),
        nome_da_parada=campos.pop("nome_da_parada", None if parada is None else parada.nome_da_parada),
        nome_novo=campos.pop("nome_novo", None),
        cidade=campos.pop("cidade", None if parada is None else parada.cidade),
        pais=campos.pop("pais", None if parada is None else parada.pais),
        hora_de_inicio=hora_inicio,
        hora_de_fim=hora_fim,
        duracao_em_minutos=_minutos(hora_inicio, hora_fim),
        nova_ordem=list(campos.pop("nova_ordem", [])),
        explicacao=campos.pop("explicacao"),
        justificativa="",
        valida=campos.pop("valida"),
        codigo=campos.pop("codigo"),
    )
    referencia = f"{operacao.tipo}:{operacao.numero_do_dia or 0}:{operacao.ordem_no_dia or 0}"
    if operacao.numero_do_dia_destino is not None:
        referencia = f"{referencia}:{operacao.numero_do_dia_destino}"
    return operacao.model_copy(update={"referencia": referencia})


def _plano(**campos) -> PlanoDeAlteracao:
    justificativa = campos.pop("justificativa", "")
    if isinstance(justificativa, str):
        justificativa = _curto(justificativa, 240)
    else:
        justificativa = ""
    base = {
        "classificacao": "esclarecimento",
        "situacao": "ausente",
        "executada": False,
        "pode_executar": False,
        "exige_confirmacao": False,
        "referencia_de_confirmacao": None,
        "resumo": "Nenhuma alteração foi executada.",
        "codigo": None,
        "operacoes": [],
        "informacoes_ausentes": [],
        "avisos": [],
        "impactos": [_IMPACTO],
    }
    base.update(campos)
    plano = PlanoDeAlteracao(**base)
    if justificativa and plano.operacoes:
        plano = plano.model_copy(
            update={
                "operacoes": [
                    operacao.model_copy(update={"justificativa": justificativa})
                    for operacao in plano.operacoes
                ]
            }
        )
    return plano


def _curto(texto: str | None, limite: int = 120) -> str:
    if not texto:
        return ""
    limpo = " ".join(unicodedata.normalize("NFKC", texto).split())
    return limpo[:limite]


def _hora(valor: time | None) -> str:
    if valor is None:
        return "não informado"
    return valor.strftime("%H:%M")


def _minutos(inicio: time | None, fim: time | None) -> int | None:
    if inicio is None or fim is None or fim < inicio:
        return None
    return ((fim.hour * 60 + fim.minute) - (inicio.hour * 60 + inicio.minute))
