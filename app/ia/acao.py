"""Ação estruturada do assistente (E2): o clique vira dado do servidor, nunca uma "fala" fabricada pela tela.

`incluir_lugar` aponta para um lugar da lista que a pessoa viu (`id_da_lista` + `numero`); `escolher_opcao` aponta para uma
opção da pergunta pendente (`id_da_pergunta` + `indice` + `rotulo`). O servidor resolve as duas contra o que ELE guardou
(nenhum nome nem place_id vem do cliente). Lista ou pergunta trocada, vencida ou de outro processo → ação obsoleta: resposta
fixa, sem modelo e sem custo. O texto interno que o modelo vê quando a ação segue para ele nunca é gravado como fala.
"""

import re
import unicodedata
import uuid
from dataclasses import dataclass

from app.esquemas.assistente import AcaoEscolherOpcao, AcaoIncluirLugar
from app.servicos import recomendacoes
from app.servicos.recomendacoes import Candidato, PedidoPendente

TEXTO_DA_LISTA_OBSOLETA = "Essa lista já não está mais disponível. Quer que eu pesquise de novo?"
TEXTO_DA_PERGUNTA_OBSOLETA = "Essa pergunta já foi respondida ou expirou. Pode me dizer de novo o que prefere?"
TEXTO_DE_CANCELAMENTO = "Tudo bem, não alterei o seu roteiro."
CODIGO_OPCAO_SEM_VERBO = "opcao_sem_verbo"
OPCAO_INCLUIR = "Incluir no roteiro"
OPCAO_DETALHES = "Ver detalhes"


@dataclass(frozen=True)
class AcaoObsoleta:
    """A lista ou a pergunta não vale mais: responde com `texto`, sem modelo."""

    texto: str


@dataclass(frozen=True)
class AcaoResolvida:
    tipo: str  # "incluir_lugar" | "escolher_opcao"
    rotulo: str  # "Você escolheu: <nome>" (chip da tela, escrito aqui)
    texto_interno: str  # o que o modelo lê como mensagem do turno; não é gravado
    candidato: Candidato | None = None
    numero_do_dia: int | None = None
    pendente: PedidoPendente | None = None
    opcao: str | None = None
    indice: int | None = None


def resolver_acao(
    acao: AcaoIncluirLugar | AcaoEscolherOpcao, id_da_viagem: uuid.UUID, id_do_solicitante: uuid.UUID
) -> AcaoResolvida | AcaoObsoleta:
    if isinstance(acao, AcaoIncluirLugar):
        lista = recomendacoes.lista_por_id(id_da_viagem, id_do_solicitante, acao.id_da_lista)
        if lista is None:
            return AcaoObsoleta(TEXTO_DA_LISTA_OBSOLETA)
        candidato = next((c for c in lista if c.numero == acao.numero), None)
        if candidato is None:
            return AcaoObsoleta(TEXTO_DA_LISTA_OBSOLETA)
        dia = f" no dia {acao.numero_do_dia}" if acao.numero_do_dia else ""
        texto = (
            f"A pessoa escolheu, pelo botão, a opção {candidato.numero} (ref r{candidato.numero}) da lista que viu: "
            f"{candidato.nome}. Inclua-a no roteiro{dia}. A pessoa não escolheu horário: escolha "
            f"{'uma folga LIVRE desse dia' if acao.numero_do_dia else 'o dia que tiver folga e um horário LIVRE dentro dela (prefira o primeiro dia com folga)'}, "
            "sem cruzar outra atividade, e prepare o cartão; nunca pergunte o horário."
        )
        return AcaoResolvida(
            tipo="incluir_lugar",
            rotulo=f"Você escolheu: {candidato.nome}",
            texto_interno=texto,
            candidato=candidato,
            numero_do_dia=acao.numero_do_dia,
        )
    pendente = recomendacoes.pedido_por_id(id_da_viagem, id_do_solicitante, acao.id_da_pergunta)
    if pendente is None or acao.indice >= len(pendente.opcoes) or pendente.opcoes[acao.indice] != acao.rotulo:
        return AcaoObsoleta(TEXTO_DA_PERGUNTA_OBSOLETA)
    opcao = pendente.opcoes[acao.indice]
    candidato = pendente.candidatos[0][1] if pendente.codigo == CODIGO_OPCAO_SEM_VERBO and pendente.candidatos else None
    texto = f"A pessoa respondeu à pergunta pendente escolhendo, pelo botão: «{opcao}»."
    if candidato is not None:
        # P2: a pergunta "o que fazer com a opção N?" tem as duas saídas escritas pelo servidor; o nome vem do candidato guardado.
        if opcao == OPCAO_INCLUIR:
            texto = (
                f"A pessoa escolheu, pelo botão, a opção {candidato.numero} (ref r{candidato.numero}) da lista que viu: "
                f"{candidato.nome}. Inclua-a no roteiro. A pessoa não escolheu dia nem horário: escolha o dia que tiver folga e um "
                "horário LIVRE dentro dela, sem cruzar outra atividade, e prepare o cartão; nunca pergunte o horário."
            )
        else:
            texto = (
                f"A pessoa escolheu, pelo botão, ver os detalhes da opção {candidato.numero} (ref r{candidato.numero}): "
                f"{candidato.nome}. Use detalhes_do_lugar e responda; não altere o roteiro."
            )
    return AcaoResolvida(
        tipo="escolher_opcao",
        rotulo=f"Você escolheu: {opcao}",
        texto_interno=texto,
        candidato=candidato if opcao == OPCAO_INCLUIR else None,
        pendente=pendente,
        opcao=opcao,
        indice=acao.indice,
    )


def _normal(texto: str) -> str:
    base = unicodedata.normalize("NFKD", (texto or "").casefold())
    return " ".join("".join(c for c in base if not unicodedata.combining(c)).split())


# Opções que só DESISTEM ("Manter como está", "Cancelar"): o servidor responde sem modelo e sem mexer em nada.
_DESISTENCIA = re.compile(
    r"^(manter como esta|manter a hospedagem atual|manter o aeroporto atual|cancelar|deixar como esta|nao alterar|"
    r"nao,? manter como esta|nao,? deixar como esta)$"
)
_CODIGOS_COM_DESISTENCIA = frozenset(
    {
        "inviavel_geografico", "hospedagem_invalida", "aeroporto_invalido", "cidade_nao_confirmada", "hospedagem_ambigua",
        "hospedagem_escolha", "escopo_nao_pedido", "troca_nao_pedida", "inclusao_sem_horario", "opcao_sem_verbo",
        "ponto_obrigatorio",
    }
)


def e_desistencia(pendente: PedidoPendente | None, opcao: str | None) -> bool:
    return (
        pendente is not None
        and opcao is not None
        and pendente.codigo in _CODIGOS_COM_DESISTENCIA
        and bool(_DESISTENCIA.match(_normal(opcao)))
    )
