"""Regras das preferências de viagem. Não abre outra sessão."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.preferencia import (
    AtualizacaoDePreferencia,
    CadastroDePreferencia,
    PreferenciaSaida,
)
from app.modelos.preferencia import Preferencia
from app.repositorios.preferencia import PreferenciaRepository
from app.repositorios.usuario import UsuarioRepository
from app.servicos.base import Servico


class PreferenciaServico(Servico):
    """Uma linha opcional por conta. Quem pede só alcança a própria.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. O cadastro da conta não cria
    esta linha.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)
        self._preferencias = self.na_sessao(PreferenciaRepository)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> PreferenciaSaida | None:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        preferencia = await self._preferencias.buscar_por_usuario(id_do_usuario)
        if preferencia is None:
            return None
        return _saida(preferencia)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        dados: CadastroDePreferencia,
    ) -> PreferenciaSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        if await self._preferencias.existe(id_do_usuario):
            raise Conflito()
        preferencia = Preferencia(
            id_do_usuario=id_do_usuario,
            estilo_de_viagem=dados.estilo_de_viagem,
            tipo_de_acomodacao=dados.tipo_de_acomodacao,
            interesses=dados.interesses,
            destinos_que_quer_evitar=dados.destinos_que_quer_evitar,
        )
        await self._preferencias.adicionar(preferencia)
        await self.concluir()
        return _saida(preferencia)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        dados: AtualizacaoDePreferencia,
    ) -> PreferenciaSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        preferencia = await self._preferencias.buscar_por_usuario(id_do_usuario)
        if preferencia is None:
            raise RecursoNaoEncontrado()
        preferencia.estilo_de_viagem = dados.estilo_de_viagem
        preferencia.tipo_de_acomodacao = dados.tipo_de_acomodacao
        preferencia.interesses = dados.interesses
        preferencia.destinos_que_quer_evitar = dados.destinos_que_quer_evitar
        preferencia.data_atualizacao = datetime.now(timezone.utc)
        await self._preferencias.atualizar(preferencia)
        await self.concluir()
        return _saida(preferencia)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        removida = await self._preferencias.excluir(id_do_usuario)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != id_do_usuario:
            return False
        return await self._preferencias.existe(id_do_usuario)

    async def _exigir_a_propria_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        if not await self._usuarios.existe(id_do_usuario):
            raise RecursoNaoEncontrado()


def _recusar_outra_conta(id_do_solicitante: uuid.UUID, id_do_usuario: uuid.UUID) -> None:
    if id_do_solicitante != id_do_usuario:
        raise RecursoNaoEncontrado()


def _saida(preferencia: Preferencia) -> PreferenciaSaida:
    return PreferenciaSaida(
        id_do_usuario=preferencia.id_do_usuario,
        estilo_de_viagem=preferencia.estilo_de_viagem,
        tipo_de_acomodacao=preferencia.tipo_de_acomodacao,
        interesses=preferencia.interesses,
        destinos_que_quer_evitar=preferencia.destinos_que_quer_evitar,
        data_atualizacao=preferencia.data_atualizacao,
    )
