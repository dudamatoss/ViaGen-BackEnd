"""Regras da conversa de uma viagem. Não abre outra sessão e não escreve mensagem."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.ia import recomendacoes
from app.esquemas.conversa import ConversaSaida
from app.modelos.conversa import Conversa
from app.repositorios.conversa import ConversaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class ConversaServico(Servico):
    """Uma conversa por viagem, só da conta de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. O cadastro não cria mensagem.
    A exclusão apaga a linha de `conversas`; as mensagens saem pelo
    `ON DELETE CASCADE` do banco. Esta camada não percorre esse
    relacionamento e não chama o assistente.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._conversas = self.na_sessao(ConversaRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> ConversaSaida:
        await self._viagem_da_conta(id_do_solicitante, id_da_viagem)
        if await self._conversas.existe_da_viagem(id_da_viagem):
            raise Conflito()
        conversa = Conversa(id_da_viagem=id_da_viagem)
        await self._conversas.adicionar(conversa)
        await self.concluir()
        return _saida(conversa)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
    ) -> ConversaSaida:
        conversa = await self._da_viagem(id_do_solicitante, id_da_viagem)
        if conversa is None or conversa.id != id_da_conversa:
            raise RecursoNaoEncontrado()
        return _saida(conversa)

    async def buscar_da_viagem(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> ConversaSaida | None:
        conversa = await self._da_viagem(id_do_solicitante, id_da_viagem)
        if conversa is None:
            return None
        return _saida(conversa)

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        return await self._conversas.existe_da_viagem(id_da_viagem)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
    ) -> None:
        conversa = await self._da_viagem(id_do_solicitante, id_da_viagem)
        if conversa is None or conversa.id != id_da_conversa:
            raise RecursoNaoEncontrado()
        removida = await self._conversas.excluir(conversa.id)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()
        # A lista de lugares recomendados vive na memória do processo: sai junto com a conversa.
        recomendacoes.esquecer_da_viagem(id_da_viagem)

    async def _viagem_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()

    async def _da_viagem(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> Conversa | None:
        await self._viagem_da_conta(id_do_solicitante, id_da_viagem)
        return await self._conversas.buscar_por_viagem(id_da_viagem)


def _saida(conversa: Conversa) -> ConversaSaida:
    return ConversaSaida(
        id=conversa.id,
        id_da_viagem=conversa.id_da_viagem,
        data_criacao=conversa.data_criacao,
        data_atualizacao=conversa.data_atualizacao,
    )
