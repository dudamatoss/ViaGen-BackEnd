"""Acesso à tabela `propostas`. Não abre sessão e não grava a transação."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modelos.proposta import Proposta


class PropostaRepository:
    """Consultas e gravações pendentes de `Proposta`.

    A sessão chega pronta. Os métodos não chamam `commit` nem `rollback`.
    Quem coordena a transação grava ou desfaz depois. `flush` só envia o
    SQL pendente dentro dessa transação, para o banco preencher `id` e
    `data_criacao` na inserção e para um conflito aparecer aqui, sem ser
    escondido.

    A listagem e a busca da viagem filtram `id_da_viagem`. As versões
    seguem `numero_da_proposta` e, no empate, `id`. Cada página pede de
    1 a `LIMITE_MAXIMO` linhas. A proposta atual da viagem é a linha com
    `atual` e `status_exibicao` em `aprovado` ou `aprovado_com_ressalvas`,
    os códigos do `CHECK propostas_atual_so_se_aprovada`. Este
    repositório não troca a versão atual nem altera o status recebido.
    """

    LIMITE_MAXIMO = 100
    _STATUS_VISIVEL = ("aprovado", "aprovado_com_ressalvas")

    def __init__(self, sessao: AsyncSession) -> None:
        self._sessao = sessao

    async def buscar_por_id(self, identificador: uuid.UUID) -> Proposta | None:
        return await self._sessao.get(Proposta, identificador)

    async def bloquear(self, identificador: uuid.UUID) -> Proposta | None:
        """Trava a linha da proposta (`SELECT ... FOR UPDATE`) até o fim da transação de quem chamou (T14-71).

        Serializa as escritas no roteiro (execução de confirmação e edições manuais) sobre a mesma proposta e
        **recarrega** a linha já carregada na sessão, para quem decide depois do lock ler o estado novo.
        Ordem de locks: conversas, confirmações, propostas. Nunca segurar durante chamada ao Google.
        """

        consulta = (
            select(Proposta)
            .where(Proposta.id == identificador)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def buscar_da_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> Proposta | None:
        consulta = select(Proposta).where(
            Proposta.id == identificador,
            Proposta.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def listar(
        self,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int,
    ) -> list[Proposta]:
        if limite < 1 or limite > self.LIMITE_MAXIMO or deslocamento < 0:
            raise ValueError("paginação fora do limite")
        consulta = (
            select(Proposta)
            .where(Proposta.id_da_viagem == id_da_viagem)
            .order_by(Proposta.numero_da_proposta, Proposta.id)
            .limit(limite)
            .offset(deslocamento)
        )
        resultado = await self._sessao.execute(consulta)
        return list(resultado.scalars().all())

    async def buscar_atual(self, id_da_viagem: uuid.UUID) -> Proposta | None:
        consulta = select(Proposta).where(
            Proposta.id_da_viagem == id_da_viagem,
            Proposta.atual.is_(True),
            Proposta.status_exibicao.in_(self._STATUS_VISIVEL),
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def buscar_exibida(self, id_da_viagem: uuid.UUID) -> Proposta | None:
        """Devolve a proposta que a tela mostra: a vigente ou, sem ela, a de maior número."""

        vigente = await self.buscar_atual(id_da_viagem)
        if vigente is not None:
            return vigente
        consulta = (
            select(Proposta)
            .where(Proposta.id_da_viagem == id_da_viagem)
            .order_by(Proposta.numero_da_proposta.desc(), Proposta.id.desc())
            .limit(1)
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none()

    async def pertence_a_viagem(
        self,
        identificador: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> bool:
        consulta = select(Proposta.id).where(
            Proposta.id == identificador,
            Proposta.id_da_viagem == id_da_viagem,
        )
        resultado = await self._sessao.execute(consulta)
        return resultado.scalar_one_or_none() is not None

    async def adicionar(self, proposta: Proposta) -> Proposta:
        self._sessao.add(proposta)
        await self._sessao.flush()
        return proposta

    async def atualizar(self, proposta: Proposta) -> Proposta:
        await self._sessao.flush()
        return proposta

    async def excluir(self, identificador: uuid.UUID) -> Proposta | None:
        proposta = await self.buscar_por_id(identificador)
        if proposta is None:
            return None
        await self._sessao.delete(proposta)
        await self._sessao.flush()
        return proposta
