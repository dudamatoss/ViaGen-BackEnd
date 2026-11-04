"""Regras dos avisos de roteiro. Não abre outra sessão e não valida o roteiro."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.aviso_roteiro import (
    AtualizacaoDeAvisoRoteiro,
    AvisoRoteiroSaida,
    CadastroDeAvisoRoteiro,
)
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository
from app.repositorios.chamada_ia import ChamadaIARepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class AvisoRoteiroServico(Servico):
    """Aviso gravado na proposta da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. Chamada e parada, quando vêm,
    já existem nessa viagem. Apagar o aviso conserva a proposta, a chamada
    e a parada. Apagar a chamada esvazia `id_chamada` pelo banco. Apagar a
    parada apaga o aviso pelo banco. Esta camada não gera o aviso, não
    muda o status da proposta e não consulta provedor.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._geracoes = self.na_sessao(GeracaoRepository)
        self._chamadas = self.na_sessao(ChamadaIARepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._avisos = self.na_sessao(AvisoRoteiroRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        dados: CadastroDeAvisoRoteiro,
    ) -> AvisoRoteiroSaida:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        await self._exigir_chamada_da_viagem(id_da_viagem, dados.id_chamada)
        await self._exigir_parada_da_proposta(id_da_proposta, dados.id_parada)
        aviso = AvisoRoteiro(
            id_proposta=id_da_proposta,
            id_chamada=dados.id_chamada,
            id_parada=dados.id_parada,
            conferencia=dados.conferencia,
            decisao=dados.decisao,
            problema=dados.problema,
            mensagem=dados.mensagem,
        )
        await self._avisos.adicionar(aviso)
        await self.concluir()
        return _saida(aviso)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_aviso: uuid.UUID,
    ) -> AvisoRoteiroSaida:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        aviso = await self._avisos.buscar_da_proposta(id_do_aviso, id_da_proposta)
        if aviso is None:
            raise RecursoNaoEncontrado()
        return _saida(aviso)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[AvisoRoteiroSaida]:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        avisos = await self._avisos.listar(
            id_da_proposta,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(aviso) for aviso in avisos]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_aviso: uuid.UUID,
        dados: AtualizacaoDeAvisoRoteiro,
    ) -> AvisoRoteiroSaida:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        aviso = await self._avisos.buscar_da_proposta(id_do_aviso, id_da_proposta)
        if aviso is None:
            raise RecursoNaoEncontrado()
        id_chamada = dados.id_chamada if dados.foi_informado("id_chamada") else aviso.id_chamada
        id_parada = dados.id_parada if dados.foi_informado("id_parada") else aviso.id_parada
        await self._exigir_chamada_da_viagem(id_da_viagem, id_chamada)
        await self._exigir_parada_da_proposta(id_da_proposta, id_parada)
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(aviso)
        for campo, valor in alteracoes.items():
            setattr(aviso, campo, valor)
        await self._avisos.atualizar(aviso)
        await self.concluir()
        return _saida(aviso)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_aviso: uuid.UUID,
    ) -> None:
        await self._proposta_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        if not await self._avisos.pertence_a_proposta(id_do_aviso, id_da_proposta):
            raise RecursoNaoEncontrado()
        removido = await self._avisos.excluir(id_do_aviso)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def _proposta_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()

    async def _exigir_chamada_da_viagem(
        self,
        id_da_viagem: uuid.UUID,
        id_chamada: uuid.UUID | None,
    ) -> None:
        if id_chamada is None:
            return
        if not await self._chamada_da_viagem(id_da_viagem, id_chamada):
            raise RecursoNaoEncontrado()

    async def _exigir_parada_da_proposta(
        self,
        id_da_proposta: uuid.UUID,
        id_parada: uuid.UUID | None,
    ) -> None:
        if id_parada is None:
            return
        if not await self._parada_da_proposta(id_da_proposta, id_parada):
            raise RecursoNaoEncontrado()

    async def _chamada_da_viagem(
        self,
        id_da_viagem: uuid.UUID,
        id_chamada: uuid.UUID,
    ) -> bool:
        deslocamento = 0
        limite = GeracaoRepository.LIMITE_MAXIMO
        while True:
            geracoes = await self._geracoes.listar(
                id_da_viagem,
                limite=limite,
                deslocamento=deslocamento,
            )
            for geracao in geracoes:
                if await self._chamadas.pertence_a_geracao(id_chamada, geracao.id):
                    return True
            if len(geracoes) < limite:
                return False
            deslocamento += limite

    async def _parada_da_proposta(
        self,
        id_da_proposta: uuid.UUID,
        id_parada: uuid.UUID,
    ) -> bool:
        deslocamento = 0
        limite = DiaRoteiroRepository.LIMITE_MAXIMO
        while True:
            dias = await self._dias.listar(
                id_da_proposta,
                limite=limite,
                deslocamento=deslocamento,
            )
            for dia in dias:
                if await self._paradas.pertence_ao_dia(id_parada, dia.id):
                    return True
            if len(dias) < limite:
                return False
            deslocamento += limite


def _saida(aviso: AvisoRoteiro) -> AvisoRoteiroSaida:
    return AvisoRoteiroSaida(
        id=aviso.id,
        id_proposta=aviso.id_proposta,
        id_chamada=aviso.id_chamada,
        id_parada=aviso.id_parada,
        conferencia=aviso.conferencia,
        decisao=aviso.decisao,
        problema=aviso.problema,
        mensagem=aviso.mensagem,
        data_criacao=aviso.data_criacao,
    )
