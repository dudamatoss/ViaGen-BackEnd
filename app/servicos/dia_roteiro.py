"""Regras dos dias de uma proposta. Não abre outra sessão."""

import uuid
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import LimiteDeNegocio, Conflito, RecursoNaoEncontrado
from app.esquemas.dia_roteiro import (
    AtualizacaoDeDiaRoteiro,
    CadastroDeDiaRoteiro,
    DiaRoteiroSaida,
)
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.proposta import Proposta
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.acesso import bloquear_proposta
from app.servicos.base import Servico


class DiaRoteiroServico(Servico):
    """Dias do calendário da proposta, na viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A data do dia segue
    `data_inicio + numero_do_dia - 1`. Data divergente não é corrigida.
    Este serviço não cria parada e não completa a sequência que falta.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        dados: CadastroDeDiaRoteiro,
    ) -> DiaRoteiroSaida:
        proposta = await self._proposta_da_conta(
            id_do_solicitante,
            id_da_viagem,
            id_da_proposta,
        )
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        _exigir_data_coerente(proposta, dados.numero_do_dia, dados.data_dia)
        dia = DiaRoteiro(
            id_proposta=proposta.id,
            numero_do_dia=dados.numero_do_dia,
            data_dia=dados.data_dia,
            titulo_do_dia=dados.titulo_do_dia,
        )
        await self._dias.adicionar(dia)
        await self.concluir()
        return _saida(dia)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> DiaRoteiroSaida:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        dia = await self._dias.buscar_da_proposta(id_do_dia, id_da_proposta)
        if dia is None:
            raise RecursoNaoEncontrado()
        return _saida(dia)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[DiaRoteiroSaida]:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        dias = await self._dias.listar(
            id_da_proposta,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(dia) for dia in dias]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        dados: AtualizacaoDeDiaRoteiro,
    ) -> DiaRoteiroSaida:
        proposta = await self._proposta_da_conta(
            id_do_solicitante,
            id_da_viagem,
            id_da_proposta,
        )
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        dia = await self._dias.buscar_da_proposta(id_do_dia, id_da_proposta)
        if dia is None:
            raise RecursoNaoEncontrado()
        numero = dados.numero_do_dia if dados.foi_informado("numero_do_dia") else dia.numero_do_dia
        data = dados.data_dia if dados.foi_informado("data_dia") else dia.data_dia
        _exigir_data_coerente(proposta, numero, data)
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(dia)
        for campo, valor in alteracoes.items():
            setattr(dia, campo, valor)
        await self._dias.atualizar(dia)
        await self.concluir()
        return _saida(dia)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> None:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        if not await self._dias.pertence_a_proposta(id_do_dia, id_da_proposta):
            raise RecursoNaoEncontrado()
        removido = await self._dias.excluir(id_do_dia)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def pertence(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            return False
        return await self._dias.pertence_a_proposta(id_do_dia, id_da_proposta)

    async def _proposta_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> Proposta:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        proposta = await self._propostas.buscar_da_viagem(id_da_proposta, id_da_viagem)
        if proposta is None:
            raise RecursoNaoEncontrado()
        return proposta


def _exigir_data_coerente(proposta: Proposta, numero_do_dia: int, data_dia: object) -> None:
    try:
        esperada = proposta.data_inicio + timedelta(days=numero_do_dia - 1)
    except OverflowError:
        # proposta antiga com data perto de date.max: erro de domínio, não 500 (O4 do Lote D)
        raise LimiteDeNegocio("A data deste dia passa do limite permitido.") from None
    if data_dia != esperada:
        raise Conflito()


def _saida(dia: DiaRoteiro) -> DiaRoteiroSaida:
    return DiaRoteiroSaida(
        id=dia.id,
        id_proposta=dia.id_proposta,
        numero_do_dia=dia.numero_do_dia,
        data_dia=dia.data_dia,
        titulo_do_dia=dia.titulo_do_dia,
    )
