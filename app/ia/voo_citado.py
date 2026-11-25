"""Hora de voo dita pela pessoa sem dia explícito (Tarefa 12, D2). Determinístico: sem modelo, sem chamada paga.

"Meu voo sai às 21h" vale para o ÚLTIMO dia; "meu voo chega às 15h", para o dia 1. O modelo real não chamava
`propor_alteracao` sem "no último dia" na frase e perguntava a antecedência (que tem padrão de 3 h). A dica entra no
contexto do turno e a ferramenta força a rodada de proposta se o modelo responder sem ela.
"""

import re
import unicodedata

from app.servicos.contexto_da_viagem import ContextoDaViagem

# "21h", "21h30", "21:30", "21 horas". Hora por extenso com período ("9 da noite") é tratada à parte.
_HORA = re.compile(r"(?<![\d:])([01]?\d|2[0-3])\s*(?:h(?:oras?)?\s*([0-5]\d)?|:\s*([0-5]\d))(?![\d])")
_HORA_COM_PERIODO = re.compile(r"(?<![\d:])([01]?\d|2[0-3])(?=\s*(?:e\s+meia\s*)?(?:da|de)\s+(?:manha|tarde|noite|madrugada)\b)")
_PERIODO = re.compile(r"\s*(?:h(?:oras?)?\s*)?(e\s+meia\s*)?(?:da|de)\s+(manha|tarde|noite|madrugada)\b")
# Só palavra de VOO liga o sentido à hora: "aeroporto" sozinho não basta ("saio do hotel às 8h para o aeroporto").
_PALAVRA_DE_VOO = re.compile(r"\b(voo|voos|aviao|passagem|embarque|embarco|decola|decolo|pouso|pousa|pousamos|aterrissa|desembarco|desembarque)\b")
_SAIDA = re.compile(r"\b(sai|saio|saimos|saida|volta|volto|voltamos|embarque|embarco|decola|decolo|partida|parto|retorno)\b")
_CHEGADA = re.compile(r"\b(chega|chego|chegamos|chegada|pouso|pousa|pousamos|aterrissa|desembarco|desembarque)\b")
_IDA = re.compile(r"\bida\b")
_VOLTA = re.compile(r"\b(volta|volto|voltamos|retorno)\b")
# Hora que é duração ou atraso ("atrasou 2h", "dura 2h", "leva 3h"), não horário de voo.
_DURACAO = re.compile(r"\b(atras\w*|dura\w*|durou|leva\w*|levou|demora\w*|demorou)\b(?:\s+\w+){0,2}\s*$")
# Dia dito na frase ("no último dia", "dia 3", "no primeiro dia", "3º dia"): o pedido já traz o dia e o fluxo normal serve.
_DIA_EXPLICITO = re.compile(r"\b(dia\s+\d+|\d+\s*[ºo°]?\s*dia|primeiro\s+dia|ultimo\s+dia|segundo\s+dia|terceiro\s+dia|quarto\s+dia|quinto\s+dia|penultimo\s+dia)\b")
_CLAUSULAS = re.compile(r"[.;!?]|\b(?:mas|porem|so que)\b")


def _sem_acento(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto.casefold())
    return " ".join("".join(c for c in base if not unicodedata.combining(c)).split())


def _horas_da_clausula(clausula: str) -> set[tuple[int, int]] | None:
    """Horas (h, min) da oração, já com o período ("9 da noite" = 21:00). `None`: hora ambígua ("12 da noite")."""

    achadas: dict[int, tuple[int, int]] = {}
    for padrao in (_HORA, _HORA_COM_PERIODO):
        for m in padrao.finditer(clausula):
            if _DURACAO.search(clausula[: m.start()]):
                continue
            hora = int(m.group(1))
            minuto = int((m.group(2) or m.group(3) or 0) if padrao is _HORA else 0)
            periodo = _PERIODO.match(clausula, m.end())
            if periodo is not None:
                if periodo.group(1):
                    minuto = 30
                if periodo.group(2) in ("tarde", "noite"):
                    if hora == 12:
                        return None  # "12 da noite": meia-noite ou meio-dia? O modelo pergunta.
                    if hora < 12:
                        hora += 12
            achadas[m.start()] = (hora, minuto)
    return set(achadas.values())


def voo_citado(contexto: ContextoDaViagem, mensagem: str | None) -> dict[str, str] | None:
    """`{"sentido": "saida"|"chegada", "hora": "HH:MM"}` quando UMA oração liga uma palavra de voo a UMA hora e a um
    sentido claro, e a mensagem não traz dia; senão `None`. Na dúvida não detecta: o modelo decide (e pergunta)."""

    if contexto.proposta is None or not mensagem:
        return None
    texto = _sem_acento(mensagem)
    if _DIA_EXPLICITO.search(texto):
        return None
    validas = []
    for clausula in (c.strip() for c in _CLAUSULAS.split(texto) if c and c.strip()):
        if not _PALAVRA_DE_VOO.search(clausula):
            continue
        horas = _horas_da_clausula(clausula)
        if horas is None:
            return None
        if horas:
            validas.append((clausula, horas))
    if len(validas) != 1 or len(validas[0][1]) != 1:
        return None
    clausula, horas = validas[0]
    if _IDA.search(clausula):
        sentido = None if _VOLTA.search(clausula) else "chegada"  # "voo de ida" = chegada; "ida e volta" = sem sentido
    else:
        saida, chegada = bool(_SAIDA.search(clausula)), bool(_CHEGADA.search(clausula))
        sentido = None if saida == chegada else ("saida" if saida else "chegada")
    if sentido is None:
        return None
    hora, minuto = next(iter(horas))
    return {"sentido": sentido, "hora": f"{hora:02d}:{minuto:02d}"}


def dica_de_voo(voo: dict[str, str]) -> dict[str, object]:
    """Dica para `estado_da_conversa.dica_do_servidor`: o modelo prepara o cartão, sem perguntar a antecedência."""

    if voo["sentido"] == "saida":
        orientacao = (
            f"A pessoa informou a hora do voo de saída ({voo['hora']}), sem dizer o dia: vale para o ÚLTIMO dia. Chame "
            f"propor_alteracao agora com ajustar_saida (hora_de_saida={voo['hora']}; NÃO passe numero_do_dia, margem_minutos "
            "nem se_nao_couber). NUNCA pergunte a antecedência: o padrão de 3 h entra sozinho e o cartão a informa."
        )
    else:
        orientacao = (
            f"A pessoa informou a hora do voo de chegada ({voo['hora']}), sem dizer o dia: vale para o dia 1. Chame "
            f"propor_alteracao agora com ajustar_chegada (numero_do_dia=1, hora_de_chegada={voo['hora']}; NÃO passe "
            "se_nao_couber). Não pergunte a folga: o padrão de 60 min entra sozinho."
        )
    return {"voo_informado_pela_pessoa": voo["sentido"], "hora_do_voo": voo["hora"], "orientacao": orientacao}
