"""Verificador leve do texto que a IA escreve sobre cada atividade. Não chama modelo nem grava.

O modelo não conhece preço, telefone, nota, endereço postal nem site do estabelecimento. Se ele
escrever um desses dados, o ViaGen não tem como confirmá-lo, então o trecho é omitido em vez de
ser mostrado como fato. O verificador também aplica os limites de tamanho: apara o excesso em vez de
descartar a resposta inteira por poucos caracteres.
"""

import re
from dataclasses import dataclass

from app.ia.prompts.saida import DiaCandidato, ParadaCandidata, ParadaSubstituta, SaidaDeGeracao
from app.ia.validacao import MARCADOR_DE_ESTIMATIVA

# Limites do texto gerado. Mais apertados que os da API (200/2000/8/6): protegem tokens e o prazo.
LIMITE_ATIVIDADE = 160
LIMITE_DESCRICAO = 500
LIMITE_DESTAQUES = 4
LIMITE_DESTAQUE = 110
LIMITE_DICAS = 3
LIMITE_DICA = 150

_NUMERO = r"\d[\d.,]*"
_MESES = "janeiro|fevereiro|março|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
_PADROES = {
    "valor": re.compile(
        rf"(?:r\$|us\$|u\$s|[€£$])\s*{_NUMERO}"
        rf"|{_NUMERO}\s*(?:reais|real|euros?|dólares|dolares|dólar|dolar|usd|eur|brl)\b"
        r"|\b(?:r\$|us\$)\s"
        r"|\b(?:cinquenta|vinte|trinta|quarenta|sessenta|setenta|oitenta|noventa|cem|duzentos)\s+reais\b",
        re.IGNORECASE,
    ),
    "telefone": re.compile(
        r"\+\d{1,3}[\s.\-]?\(?\d{1,4}\)?[\s.\-]?\d{3,5}[\s.\-]?\d{3,5}"
        r"|\(\d{2,3}\)\s?\d{4,5}[\s\-]?\d{4}"
        r"|\b\d{4,5}[\s\-]\d{4}\b"
        r"|\b(?:tel|telefone|whatsapp|fone)\b\.?:?\s*\d",
        re.IGNORECASE,
    ),
    "cep": re.compile(r"\b\d{5}-\d{3}\b|\bcep\b\s*:?\s*\d", re.IGNORECASE),
    "nota": re.compile(
        r"\b(?:nota|avaliaç(?:ão|ões)|avaliacao|avaliacoes|classificaç(?:ão|ões)|rating)\b[^.]{0,20}?\d"
        r"|\d(?:[.,]\d)?\s*(?:/\s*(?:5|10)\b|estrelas?\b|pontos\b)"
        r"|[★⭐]",
        re.IGNORECASE,
    ),
    "url": re.compile(
        r"https?://|\bwww\.|\b[a-z0-9\-]+\.(?:com|net|org|gov|edu|io|travel)(?:\.[a-z]{2})?\b",
        re.IGNORECASE,
    ),
    # Ano e data de calendário: fato histórico ou de agenda que o modelo não pode garantir.
    "ano": re.compile(
        r"\b(?:em|desde|de|até|no ano de|por volta de|datad[ao] de|construíd[ao]|fundad[ao]|inaugurad[ao]"
        r"|erguid[ao]|criad[ao])\s+(?:no ano de\s+)?(?:1\d{3}|20[0-4]\d)\b(?!\s*(?:m\b|metros|km|reais|pessoas|passos))"
        r"|\((?:1\d{3}|20[0-4]\d)\)"
        rf"|\b\d{{1,2}}\s+de\s+(?:{_MESES})\b",
        re.IGNORECASE,
    ),
}
# Horário e dias de funcionamento ("abre às segundas", "fecha aos domingos") e preço sem número: só
# contam como afirmação. "Os horários não foram
# verificados" é justamente o que o prompt pede e não pode ser omitido.
_PADROES_DE_AFIRMACAO = {
    "funcionamento": re.compile(
        r"\b(?:aberto|aberta|abertos|abre|fecha|fechado|fechada|funciona|atende)\b[^.]{0,40}?"
        r"(?:\d{1,2}\s?(?:h|:)\d{0,2}|24\s?(?:h|horas)|meia[- ]noite|madrugada|dia todo|todos os dias|diariamente"
        r"|segundas?|terças?|quartas?|quintas?|sextas?|sábados?|sabados?|domingos?|feriados|dias úteis"
        r"|fins? de semana)"
        r"|\b24\s?h(?:oras)?\b",
        re.IGNORECASE,
    ),
    "preco": re.compile(
        r"\b(?:gratuit[oa]s?|gratuidade|grátis|de graça|entrada franca|entrada livre|barat[oa]s?|preços?"
        r"|custo[- ]benefício|a partir de|promoç(?:ão|ões)|desconto)\b",
        re.IGNORECASE,
    ),
}
# Só fora do comentário: o comentário da geração cita o horário do PLANO ("das 9h às 11h"), que é do
# roteiro e não do estabelecimento.
_PADROES_SO_FORA_DO_COMENTARIO = {
    "horario": re.compile(
        r"\b(?:das?|às?|as|até)\s+(?:às?\s+)?\d{1,2}\s?(?:h|:)\d{0,2}|\baté\s+(?:a\s+)?meia[- ]noite\b",
        re.IGNORECASE,
    ),
}
_NEGACAO = re.compile(r"\b(?:não|nao|sem|nenhum|nenhuma|ainda não|indispon[ií]vel)\b", re.IGNORECASE)
_FRASES = re.compile(r"(?<=[.!?])\s+")


def dado_nao_verificavel(texto: str | None, *, comentario: bool = False) -> str | None:
    """Nome do primeiro padrão encontrado ou nada.

    `comentario=True` liberta os horários do plano ("das 9h às 11h"). Horário de funcionamento e preço
    sem número só contam se a frase os AFIRMAR: frase com negação ("preços não verificados") passa.
    """

    if not texto:
        return None
    for nome, padrao in _PADROES.items():
        if padrao.search(texto):
            return nome
    for frase in _FRASES.split(texto):
        negada = bool(_NEGACAO.search(frase))
        for nome, padrao in _PADROES_DE_AFIRMACAO.items():
            if not negada and padrao.search(frase):
                return nome
        if not comentario:
            for nome, padrao in _PADROES_SO_FORA_DO_COMENTARIO.items():
                if not negada and padrao.search(frase):
                    return nome
    return None


@dataclass
class Limpeza:
    """Resultado da limpeza de um candidato. `omitidos` conta trechos retirados, não parada."""

    omitidos: int = 0
    aparados: int = 0

    @property
    def avisos(self) -> list[str]:
        if not self.omitidos and not self.aparados:
            return []
        partes = []
        if self.omitidos:
            partes.append(
                "Parte do texto das atividades foi omitida porque trazia dado que o ViaGen não consegue "
                "verificar (preço, telefone, CEP, nota ou site)."
            )
        if self.aparados:
            partes.append("Alguns textos foram encurtados.")
        return partes


def _aparar(texto: str, limite: int) -> str | None:
    """Corta no fim de frase dentro do limite. Sem fim de frase aproveitável, descarta."""

    if len(texto) <= limite:
        return texto
    recorte = texto[:limite]
    fim = max(recorte.rfind(". "), recorte.rfind("! "), recorte.rfind("? "))
    if recorte.endswith((".", "!", "?")):
        return recorte
    if fim >= limite // 2:
        return recorte[: fim + 1]
    return None


def _aparar_por_palavra(texto: str, limite: int) -> str | None:
    """Corta na última palavra inteira que cabe. Para a atividade principal, que não pode sumir."""

    if len(texto) <= limite:
        return texto
    recorte = texto[:limite].rsplit(" ", 1)[0].rstrip(" ,;:-–—")
    return recorte or None


def _texto(valor: str | None, limite: int, limpeza: Limpeza, *, por_palavra: bool = False, comentario: bool = False) -> str | None:
    if valor is None:
        return None
    texto = " ".join(valor.split())
    if not texto:
        return None
    if dado_nao_verificavel(texto, comentario=comentario):
        limpeza.omitidos += 1
        return None
    cortado = _aparar_por_palavra(texto, limite) if por_palavra else _aparar(texto, limite)
    if cortado is None:
        limpeza.omitidos += 1
        return None
    if cortado != texto:
        limpeza.aparados += 1
    return cortado


def _lista(
    valores: list[str] | None,
    quantidade: int,
    limite: int,
    limpeza: Limpeza,
) -> list[str] | None:
    if not valores:
        return None
    itens: list[str] = []
    for valor in valores:
        item = _texto(valor, limite, limpeza)
        if item is not None and item not in itens:
            itens.append(item)
    if len(itens) > quantidade:
        limpeza.aparados += 1
        itens = itens[:quantidade]
    return itens or None


def limpar_parada(parada: ParadaCandidata, limpeza: Limpeza) -> ParadaCandidata:
    """Devolve a parada só com texto verificável e dentro dos limites. O comentário não é tocado."""

    atividade = _texto(parada.atividade_principal, LIMITE_ATIVIDADE, limpeza, por_palavra=True)
    if atividade is None:
        # M4: uma atividade ausente, vazia ou com dado não verificável não pode derrubar a geração paga inteira.
        # Cai para o nome da parada, que é o que a pessoa fará ali, e a limpeza fica contada no aviso.
        atividade = _aparar_por_palavra(" ".join(parada.nome_da_parada.split()), LIMITE_ATIVIDADE)
    return parada.model_copy(
        update={
            "atividade_principal": atividade,
            "descricao": _texto(parada.descricao, LIMITE_DESCRICAO, limpeza),
            "destaques": _lista(parada.destaques, LIMITE_DESTAQUES, LIMITE_DESTAQUE, limpeza),
            "dicas": _lista(parada.dicas, LIMITE_DICAS, LIMITE_DICA, limpeza),
            "comentario": _comentario(parada.comentario, limpeza),
        }
    )


def _comentario(valor: str | None, limpeza: Limpeza) -> str | None:
    """M3: o comentário também é texto da IA e o card o mostra como descrição quando a descrição some.

    Com dado não verificável ele vira só o marcador "Estimativa de planejamento", que a validação exige.
    Os horários do PLANO continuam livres (`comentario=True`)."""

    if valor is None:
        return None
    if dado_nao_verificavel(valor, comentario=True):
        limpeza.omitidos += 1
        return f"{MARCADOR_DE_ESTIMATIVA}."
    return valor


def limpar_substituta(parada: ParadaSubstituta, limpeza: Limpeza) -> ParadaSubstituta:
    """Mesma limpeza, para a sugestão da segunda tentativa."""

    return parada.model_copy(
        update={
            "atividade_principal": _texto(parada.atividade_principal, LIMITE_ATIVIDADE, limpeza, por_palavra=True) or "",
            "descricao": _texto(parada.descricao, LIMITE_DESCRICAO, limpeza),
            "destaques": _lista(parada.destaques, LIMITE_DESTAQUES, LIMITE_DESTAQUE, limpeza),
            "dicas": _lista(parada.dicas, LIMITE_DICAS, LIMITE_DICA, limpeza),
            "comentario": _comentario(parada.comentario, limpeza) or f"{MARCADOR_DE_ESTIMATIVA}.",
        }
    )


def limpar_candidato(saida: SaidaDeGeracao) -> tuple[SaidaDeGeracao, list[str]]:
    """Limpa o texto de todas as paradas. Devolve o candidato novo e os avisos para a pessoa."""

    limpeza = Limpeza()
    dias = [
        DiaCandidato(
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            titulo_do_dia=dia.titulo_do_dia,
            paradas=[limpar_parada(parada, limpeza) for parada in dia.paradas],
        )
        for dia in saida.candidato.dias
    ]
    candidato = saida.candidato.model_copy(update={"dias": dias})
    return saida.model_copy(update={"candidato": candidato}), limpeza.avisos
