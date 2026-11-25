"""Grava o plano validado. Não executa a operação e não altera parada."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.servicos.resumo_da_alteracao import montar_resumo_estruturado
from app.esquemas.alteracao import LugarVerificado, OperacaoPlanejada, PlanoDeAlteracao
from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.servicos.recomendacoes import Candidato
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
        "definir_hospedagem",
        "definir_aeroporto_chegada",
        "definir_aeroporto_saida",
    }
)
# Operações com lugar de candidato verificado (o lugar só vai ao catálogo na execução).
TIPOS_COM_LUGAR_DE_CANDIDATO = frozenset(
    {"adicionar_parada", "substituir_lugar", "definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida"}
)
_COM_PARADA = frozenset(
    {
        "remover_atividade",
        "substituir_lugar",
        "alterar_horarios",
        "transferir_entre_dias",
    }
)


TIPOS_DE_PLANO_COMPOSTO = frozenset(
    {"plano_composto", "ajustar_chegada", "ajustar_saida", "deslocar_a_partir_de", "ajustar_ritmo"}
)
MAXIMO_DE_OPERACOES = 8


def _executavel(operacao: OperacaoPlanejada) -> bool:
    if not operacao.valida or operacao.tipo not in TIPOS_EXECUTAVEIS or operacao.id_do_dia is None:
        return False
    if operacao.tipo in _COM_PARADA and operacao.id_da_parada is None:
        return False
    if operacao.tipo == "adicionar_parada" and not (
        operacao.nome_da_parada and operacao.cidade and operacao.pais and operacao.ordem_no_dia
    ):
        return False
    if operacao.tipo == "substituir_lugar" and not (
        operacao.nome_novo and operacao.cidade and operacao.pais
    ):
        return False
    if operacao.tipo == "definir_hospedagem" and not (operacao.nome_novo and operacao.cidade and operacao.pais):
        return False
    if operacao.tipo == "reorganizar_sequencia" and not operacao.nova_ordem:
        return False
    if operacao.tipo == "transferir_entre_dias" and (
        operacao.numero_do_dia_destino is None or operacao.ordem_no_dia_destino is None
    ):
        return False
    return True


def operacoes_executaveis(plano: PlanoDeAlteracao) -> list[OperacaoPlanejada] | None:
    """As operações validadas que o backend sabe gravar, ou `None`. O restante fica só como leitura.

    Plano de uma operação sem `tipo_do_plano` é a forma de sempre. Várias operações (ou um plano montado
    por instrução, como `ajustar_chegada`) exigem `tipo_do_plano` válido e até `MAXIMO_DE_OPERACOES`.
    Basta uma operação inexecutável para o plano todo não ser executável: tudo ou nada.
    """

    if plano.situacao != "validada" or not 1 <= len(plano.operacoes) <= MAXIMO_DE_OPERACOES:
        return None
    composto = len(plano.operacoes) > 1 or plano.tipo_do_plano is not None
    if composto and plano.tipo_do_plano not in TIPOS_DE_PLANO_COMPOSTO:
        return None
    if not all(_executavel(operacao) for operacao in plano.operacoes):
        return None
    return list(plano.operacoes)


def operacao_executavel(plano: PlanoDeAlteracao) -> OperacaoPlanejada | None:
    """A operação de um plano de uma só operação (a forma antiga). Plano composto devolve `None` aqui."""

    operacoes = operacoes_executaveis(plano)
    if operacoes is None or len(operacoes) != 1 or plano.tipo_do_plano is not None:
        return None
    return operacoes[0]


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
    candidato: Candidato | None = None,
    candidatos_das_operacoes: list[Candidato | None] | None = None,
) -> PlanoDeAlteracao:
    """Persiste a confirmação pendente e devolve o plano que o cliente pode aprovar.

    `candidato` é o lugar pesquisado que a pessoa escolheu ao incluir ou trocar (resolvido no servidor por
    `ref`, nunca escolhido pelo modelo por id). **Nada vai ao catálogo `lugares` aqui**: os dados do
    candidato (incl. `place_id`) ficam no próprio plano (`confirmacoes.operacoes`) e a execução, no botão,
    cria ou reaproveita o lugar na mesma transação que aplica o plano. Plano com candidato é sempre gravado
    na forma de `operacoes` (tipo `plano_composto` quando é uma operação só).

    As pendentes anteriores da conta nesta viagem são canceladas na mesma transação:
    só existe uma alteração aguardando confirmação.
    """

    operacoes = operacoes_executaveis(plano)
    proposta = contexto.proposta
    if operacoes is None or proposta is None:
        return plano
    agora = datetime.now(timezone.utc)
    await ConfirmacaoRepository(sessao).cancelar_pendentes(id_da_viagem, id_do_usuario, agora)
    candidatos = list(candidatos_das_operacoes or [])
    if candidato is not None and not candidatos:
        candidatos = [candidato]
    leva_lugar = any(
        indice < len(candidatos)
        and candidatos[indice] is not None
        and operacao.tipo in TIPOS_COM_LUGAR_DE_CANDIDATO
        for indice, operacao in enumerate(operacoes)
    )
    if len(operacoes) > 1 or plano.tipo_do_plano is not None or leva_lugar:
        if plano.tipo_do_plano is None and len(operacoes) == 1:
            plano = plano.model_copy(update={"tipo_do_plano": "plano_composto"})
        return await _gravar_composto(
            sessao, id_do_usuario, id_da_viagem, id_da_geracao, proposta, plano, operacoes,
            candidatos, agora, validade,
        )
    operacao = operacoes[0]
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


def _verificado(candidato: Candidato) -> LugarVerificado:
    """Dados do candidato que a execução usa para criar o lugar. Sem `ref`, sem número de lista."""

    return LugarVerificado(
        id_google=candidato.id_google,
        nome_do_lugar=candidato.nome,
        endereco_completo=candidato.endereco,
        cidade=candidato.cidade,
        pais=candidato.pais,
        sigla_do_pais=candidato.sigla_do_pais,
        latitude=candidato.latitude,
        longitude=candidato.longitude,
        categoria=candidato.categoria,
    )


def operacao_para_json(operacao: OperacaoPlanejada) -> dict:
    """A operação como vai ao JSONB. `lugar_verificado` é excluído da API, mas precisa ser guardado."""

    dados = operacao.model_dump(mode="json")
    if operacao.lugar_verificado is not None:
        dados["lugar_verificado"] = operacao.lugar_verificado.model_dump(mode="json")
    return dados


async def _gravar_composto(
    sessao: AsyncSession,
    id_do_usuario: uuid.UUID,
    id_da_viagem: uuid.UUID,
    id_da_geracao: uuid.UUID | None,
    proposta,
    plano: PlanoDeAlteracao,
    operacoes: list[OperacaoPlanejada],
    candidatos: list[Candidato | None],
    agora: datetime,
    validade: timedelta | None,
) -> PlanoDeAlteracao:
    """Uma confirmação, N operações no JSONB `operacoes`. O resumo do plano fica em `explicacao`.

    Lugar de candidato escolhido vai dentro da operação (`lugar_verificado`), não ao catálogo: quem cria o
    `Lugar` é a execução.
    """

    finais = []
    for indice, operacao in enumerate(operacoes):
        candidato = candidatos[indice] if indice < len(candidatos) else None
        if candidato is not None and operacao.tipo in TIPOS_COM_LUGAR_DE_CANDIDATO:
            operacao = operacao.model_copy(update={"lugar_verificado": _verificado(candidato)})
        finais.append(operacao)
    tipo = plano.tipo_do_plano or "plano_composto"
    primeira = finais[0]
    linha = Confirmacao(
        id_do_usuario=id_do_usuario,
        id_da_viagem=id_da_viagem,
        id_proposta=proposta.id,
        id_geracao=id_da_geracao,
        situacao="pendente",
        tipo=tipo,
        entidade="dia",
        referencia=f"{tipo}:{len(finais)}:{primeira.referencia}"[:200],
        numero_do_dia=primeira.numero_do_dia,
        explicacao=plano.resumo,
        justificativa="",
        estado=estado_do_roteiro(proposta.id, proposta.dias),
        data_criacao=agora,
        operacoes=[operacao_para_json(operacao) for operacao in finais],
    )
    await ConfirmacaoRepository(sessao).adicionar(linha)
    return plano.model_copy(
        update={
            "operacoes": finais,
            "id_da_confirmacao": linha.id,
            "pode_executar": True,
            "referencia_de_confirmacao": linha.referencia,
            "expira_em": None if validade is None else agora + validade,
            "pergunta_de_confirmacao": PERGUNTA_DE_CONFIRMACAO,
        }
    )


def operacoes_da_linha(linha: Confirmacao) -> list[OperacaoPlanejada]:
    """As operações da confirmação: as do JSONB (plano composto) ou a única das colunas (forma antiga)."""

    if linha.operacoes is None:
        return [operacao_da_linha(linha)]
    return [
        OperacaoPlanejada.model_validate({**item, "valida": True}) for item in linha.operacoes
    ]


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
    operacoes = operacoes_da_linha(linha)
    composto = linha.operacoes is not None
    pendente = linha.situacao == "pendente"
    return PlanoDeAlteracao(
        classificacao="alteracao",
        situacao="validada",
        executada=executada,
        pode_executar=linha.situacao == "pendente",
        exige_confirmacao=linha.situacao == "pendente",
        referencia_de_confirmacao=linha.referencia if composto else operacoes[0].referencia,
        id_da_confirmacao=linha.id,
        resumo=linha.explicacao if composto else operacoes[0].explicacao,
        operacoes=operacoes,
        # Reconstruído das operações gravadas (o resumo estruturado não é persistido): `entendi` fica genérico.
        resumo_estruturado=montar_resumo_estruturado(operacoes) if operacoes else None,
        tipo_do_plano=linha.tipo if composto else None,
        expira_em=(
            linha.data_criacao + validade
            if pendente and validade is not None and linha.data_criacao is not None
            else None
        ),
        pergunta_de_confirmacao=PERGUNTA_DE_CONFIRMACAO if pendente else None,
    )
