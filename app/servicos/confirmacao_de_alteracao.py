"""Grava o plano validado. Não executa a operação e não altera parada."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.contexto import ContextoDaViagem
from app.modelos.confirmacao import Confirmacao
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.servicos.aplicar_alteracao import PERGUNTA_DE_CONFIRMACAO
from app.servicos.estado_do_roteiro import estado_do_roteiro

TIPOS_EXECUTAVEIS = frozenset(
    {
        "adicionar_parada",
        "remover_atividade",
        "substituir_lugar",
        "alterar_horarios",
        "reorganizar_sequencia",
        "transferir_entre_dias",
    }
)
_COM_PARADA = frozenset(
    {
        "remover_atividade",
        "substituir_lugar",
        "alterar_horarios",
        "transferir_entre_dias",
    }
)


def operacao_executavel(plano: PlanoDeAlteracao) -> OperacaoPlanejada | None:
    """Uma operação validada que o backend sabe gravar. O restante fica só como leitura."""

    if plano.situacao != "validada" or len(plano.operacoes) != 1:
        return None
    operacao = plano.operacoes[0]
    if not operacao.valida or operacao.tipo not in TIPOS_EXECUTAVEIS or operacao.id_do_dia is None:
        return None
    if operacao.tipo in _COM_PARADA and operacao.id_da_parada is None:
        return None
    if operacao.tipo == "adicionar_parada" and not (
        operacao.nome_da_parada and operacao.cidade and operacao.pais and operacao.ordem_no_dia
    ):
        return None
    if operacao.tipo == "substituir_lugar" and not (
        operacao.nome_novo and operacao.cidade and operacao.pais
    ):
        return None
    if operacao.tipo == "reorganizar_sequencia" and not operacao.nova_ordem:
        return None
    if operacao.tipo == "transferir_entre_dias" and (
        operacao.numero_do_dia_destino is None or operacao.ordem_no_dia_destino is None
    ):
        return None
    return operacao


def texto_da_ordem(valores: list[int]) -> str | None:
    if not valores:
        return None
    return ",".join(str(valor) for valor in valores)


def ordem_do_texto(texto: str | None) -> list[int]:
    if not texto:
        return []
    return [int(parte) for parte in texto.split(",")]


async def gravar_plano(
    sessao: AsyncSession,
    id_do_usuario: uuid.UUID,
    id_da_viagem: uuid.UUID,
    id_da_geracao: uuid.UUID | None,
    contexto: ContextoDaViagem,
    plano: PlanoDeAlteracao,
    validade: timedelta | None = None,
) -> PlanoDeAlteracao:
    """Persiste a confirmação pendente e devolve o plano que o cliente pode aprovar.

    As pendentes anteriores da conta nesta viagem são canceladas na mesma transação:
    só existe uma alteração aguardando confirmação.
    """

    operacao = operacao_executavel(plano)
    proposta = contexto.proposta
    if operacao is None or proposta is None:
        return plano
    agora = datetime.now(timezone.utc)
    await ConfirmacaoRepository(sessao).cancelar_pendentes(id_da_viagem, id_do_usuario, agora)
    linha = Confirmacao(
        id_do_usuario=id_do_usuario,
        id_da_viagem=id_da_viagem,
        id_proposta=proposta.id,
        id_geracao=id_da_geracao,
        situacao="pendente",
        tipo=operacao.tipo,
        entidade=operacao.entidade if operacao.entidade in {"parada", "dia"} else "parada",
        referencia=operacao.referencia,
        id_do_dia=operacao.id_do_dia,
        id_da_parada=operacao.id_da_parada,
        id_do_lugar=operacao.id_do_lugar,
        numero_do_dia=operacao.numero_do_dia,
        numero_do_dia_destino=operacao.numero_do_dia_destino,
        ordem_no_dia=operacao.ordem_no_dia,
        ordem_no_dia_destino=operacao.ordem_no_dia_destino,
        nome_da_parada=operacao.nome_da_parada,
        nome_novo=operacao.nome_novo,
        cidade=operacao.cidade,
        pais=operacao.pais,
        hora_de_inicio=operacao.hora_de_inicio,
        hora_de_fim=operacao.hora_de_fim,
        duracao_em_minutos=operacao.duracao_em_minutos,
        nova_ordem=texto_da_ordem(operacao.nova_ordem),
        explicacao=operacao.explicacao,
        justificativa=operacao.justificativa or "",
        estado=estado_do_roteiro(proposta.id, proposta.dias),
        data_criacao=agora,
    )
    await ConfirmacaoRepository(sessao).adicionar(linha)
    return plano.model_copy(
        update={
            "id_da_confirmacao": linha.id,
            "pode_executar": True,
            "expira_em": None if validade is None else agora + validade,
            "pergunta_de_confirmacao": PERGUNTA_DE_CONFIRMACAO,
        }
    )


def operacao_da_linha(linha: Confirmacao) -> OperacaoPlanejada:
    return OperacaoPlanejada(
        referencia=linha.referencia,
        tipo=linha.tipo,
        entidade=linha.entidade,
        id_do_dia=linha.id_do_dia,
        id_da_parada=linha.id_da_parada,
        id_do_lugar=linha.id_do_lugar,
        numero_do_dia=linha.numero_do_dia,
        numero_do_dia_destino=linha.numero_do_dia_destino,
        ordem_no_dia=linha.ordem_no_dia,
        ordem_no_dia_destino=linha.ordem_no_dia_destino,
        nome_da_parada=linha.nome_da_parada,
        nome_novo=linha.nome_novo,
        cidade=linha.cidade,
        pais=linha.pais,
        hora_de_inicio=linha.hora_de_inicio,
        hora_de_fim=linha.hora_de_fim,
        duracao_em_minutos=linha.duracao_em_minutos,
        nova_ordem=ordem_do_texto(linha.nova_ordem),
        explicacao=linha.explicacao,
        justificativa=linha.justificativa,
        valida=True,
    )


def plano_da_linha(
    linha: Confirmacao,
    *,
    executada: bool,
    validade: timedelta | None = None,
) -> PlanoDeAlteracao:
    operacao = operacao_da_linha(linha)
    pendente = linha.situacao == "pendente"
    return PlanoDeAlteracao(
        classificacao="alteracao",
        situacao="validada",
        executada=executada,
        pode_executar=linha.situacao == "pendente",
        exige_confirmacao=linha.situacao == "pendente",
        referencia_de_confirmacao=operacao.referencia,
        id_da_confirmacao=linha.id,
        resumo=operacao.explicacao,
        operacoes=[operacao],
        expira_em=(
            linha.data_criacao + validade
            if pendente and validade is not None and linha.data_criacao is not None
            else None
        ),
        pergunta_de_confirmacao=PERGUNTA_DE_CONFIRMACAO if pendente else None,
    )
