"""Acesso à tabela `geracoes`. Não abre sessão e não grava a transação."""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.geracao import Geracao

_ABERTOS = ("pendente", "em_andamento")
_ORIGEM_INICIAL = "planejamento_inicial"
# T18 (C4): enquanto uma retomada roda, `codigo_erro` guarda `retomando_<código de origem>`. Se o processo cair, a janela
# vence e a tentativa VOLTA a ser a bloqueada de antes (elegível de novo), em vez de virar `falhou`.
PREFIXO_DE_RETOMADA = "retomando_"


def aplicar_planejamento_em_curso(
    geracoes: list[Geracao],
    *,
    desde: datetime,
    agora: datetime,
) -> Geracao | None:
    """Separa a tentativa inicial ainda no prazo das que ficaram sem desfecho.

    A função altera as linhas recebidas. Quem chamou grava a transação.
    """

    aberta = None
    for geracao in geracoes:
        if geracao.origem != _ORIGEM_INICIAL:
            continue
        if geracao.status_geracao not in _ABERTOS:
            continue
        inicio = geracao.data_inicio or geracao.data_pedido
        if inicio < desde:
            if (geracao.codigo_erro or "").startswith(PREFIXO_DE_RETOMADA):
                geracao.status_geracao = "bloqueada"
                geracao.codigo_erro = geracao.codigo_erro[len(PREFIXO_DE_RETOMADA):]
            else:
                geracao.status_geracao = "falhou"
                geracao.codigo_erro = "tentativa_interrompida"
            geracao.data_fim = agora
            continue
        if aberta is None or _marco(geracao) > _marco(aberta):
            aberta = geracao
    return aberta


def _marco(geracao: Geracao) -> tuple[datetime, int]:
    identificador = geracao.id.int if geracao.id is not None else 0
    return (geracao.data_pedido, identificador)


class GeracaoRepository:
    """Consultas e gravações pendentes de `Geracao`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e
    `data_pedido` na inserção e para um conflito aparecer aqui, sem ser
    escondido.

    A listagem filtra `id_da_viagem` e ordena por `data_pedido`
    decrescente e, no empate, `id`, como o índice
    `indice_geracoes_da_viagem_por_data`. Cada página pede de 1 a
    `LIMITE_MAXIMO` linhas. `id_proposta_gerada` e `id_mensagem` permanecem
    o que veio no objeto. Este repositório não grava proposta, mensagem
    nem chamada.
    """

    LIMITE_MAXIMO = 100

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Geracao | None:
        return await self._sessao.get(Geracao, identificador)

    async def buscar_da_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> Geracao | None:
        consulta = select(Geracao).where(
            Geracao.id == identificador,
            Geracao.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def outra_aberta_para_a_mensagem(self, id_da_mensagem: uuid.UUID, id_da_propria: uuid.UUID) -> bool:
        """Há outra geração (em aberto ou já respondida) apontando para esta mensagem? (fala reaproveitada pelo
        reenvio: T14-50/M4). Uma geração `concluida` fez da fala parte do histórico, então ela não pode sumir."""

        consulta = select(Geracao.id).where(
            Geracao.id_mensagem == id_da_mensagem,
            Geracao.id != id_da_propria,
            Geracao.status_geracao.in_(("pendente", "em_andamento", "concluida")),
        ).limit(1)
        return (await self._sessao.execute(consulta)).first() is not None

    async def buscar_por_proposta(self, id_proposta_gerada: uuid.UUID) -> Geracao | None:
        consulta = select(Geracao).where(Geracao.id_proposta_gerada == id_proposta_gerada)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def planejamento_em_curso(
        self,
        id_da_viagem: uuid.UUID,
        *,
        desde: datetime,
        agora: datetime,
    ) -> Geracao | None:
        """Devolve a geração inicial ainda no prazo e marca as anteriores como falha.

        A trava da viagem fica com quem chamou, na mesma transação. Este
        método não chama `commit`.
        """

        consulta = select(Geracao).where(
            Geracao.id_da_viagem == id_da_viagem,
            Geracao.origem == _ORIGEM_INICIAL,
            Geracao.status_geracao.in_(_ABERTOS),
        )
        resultado = await self._sessao.execute(consulta)
        linhas = list(resultado.scalars().all())
        aberta = aplicar_planejamento_em_curso(linhas, desde=desde, agora=agora)
        if any(geracao.codigo_erro == "tentativa_interrompida" for geracao in linhas):
            await self._sessao.flush()
        return aberta

    async def listar(
        self,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Geracao]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Geracao)
            .where(Geracao.id_da_viagem == id_da_viagem)
            .order_by(Geracao.data_pedido.desc(), Geracao.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def existe(self, identificador: uuid.UUID) -> bool:
        consulta = select(Geracao.id).where(Geracao.id == identificador)
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def pertence_a_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> bool:
        consulta = select(Geracao.id).where(
            Geracao.id == identificador,
            Geracao.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, geracao: Geracao) -> Geracao:
        self._sessao.add(geracao)
        await self._sessao.flush()
        return geracao

    async def atualizar(self, geracao: Geracao) -> Geracao:
        await self._sessao.flush()
        return geracao

    async def excluir(self, identificador: uuid.UUID) -> Geracao | None:
        geracao = await self.buscar_por_id(identificador)
        if geracao is None:
            return None
        await self._sessao.delete(geracao)
        await self._sessao.flush()
        return geracao
