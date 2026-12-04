"""Regras das propostas de roteiro. Não abre outra sessão e não gera roteiro."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.proposta import (
    AtualizacaoDeProposta,
    CadastroDeProposta,
    DiaDeProposta,
    PropostaDetalhe,
    PropostaSaida,
)
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.proposta import Proposta
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.repositorios.paginacao import listar_todas
from app.servicos.base import Servico
from app.servicos.pendencias import exigir_geracao_completa
from app.servicos.acesso import bloquear_proposta, exigir_viagem_da_conta

_STATUS_VISIVEL = frozenset({"aprovado", "aprovado_com_ressalvas"})


class PropostaServico(Servico):
    """Versões de roteiro da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. O cadastro não apaga versão
    anterior, não aprova e não marca a proposta como a que aparece na
    lista. A troca da atual desmarca a anterior na mesma transação.
    Dias, avisos e geração não são percorridos pelos relacionamentos.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._confirmacoes = self.na_sessao(ConfirmacaoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        dados: CadastroDeProposta,
    ) -> PropostaSaida:
        await exigir_viagem_da_conta(self._viagens, id_do_solicitante, id_da_viagem)
        existentes = await self._todas(id_da_viagem)
        proxima = 1 + max((proposta.numero_da_proposta for proposta in existentes), default=0)
        proposta = Proposta(
            id_da_viagem=id_da_viagem,
            numero_da_proposta=proxima,
            status_exibicao=dados.status_exibicao,
            atual=False,
            data_inicio=dados.data_inicio,
            quantidade_de_dias=dados.quantidade_de_dias,
        )
        await self._propostas.adicionar(proposta)
        await self.concluir()
        return _saida(proposta)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> PropostaSaida:
        proposta = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        return _saida(proposta)

    async def detalhar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> PropostaDetalhe:
        proposta = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        dias = await self._dias_da_proposta(proposta.id)
        return PropostaDetalhe(
            **_saida(proposta).model_dump(),
            dias=[_dia(dia) for dia in dias],
        )

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[PropostaSaida]:
        await exigir_viagem_da_conta(self._viagens, id_do_solicitante, id_da_viagem)
        propostas = await self._propostas.listar(
            id_da_viagem,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(proposta) for proposta in propostas]

    async def buscar_atual(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> PropostaSaida | None:
        await exigir_viagem_da_conta(self._viagens, id_do_solicitante, id_da_viagem)
        proposta = await self._propostas.buscar_atual(id_da_viagem)
        if proposta is None:
            return None
        return _saida(proposta)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        dados: AtualizacaoDeProposta,
    ) -> PropostaSaida:
        proposta = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        status = (
            dados.status_exibicao
            if dados.foi_informado("status_exibicao")
            else proposta.status_exibicao
        )
        if proposta.atual and status not in _STATUS_VISIVEL:
            raise Conflito()
        if status in _STATUS_VISIVEL and status != proposta.status_exibicao:
            # T18 (M5): aprovar um rascunho de geração incompleta (pendências ou ponto obrigatório sem janela) é recusado.
            await exigir_geracao_completa(self._sessao, id_da_viagem, id_da_proposta)
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(proposta)
        for campo, valor in alteracoes.items():
            setattr(proposta, campo, valor)
        await self._propostas.atualizar(proposta)
        await self.concluir()
        return _saida(proposta)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> None:
        await exigir_viagem_da_conta(self._viagens, id_do_solicitante, id_da_viagem)
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()
        # T14-71/T14-86: o lock vem depois da posse; as confirmações (cascata do DELETE) são travadas antes da proposta.
        await bloquear_proposta(self._propostas, id_da_proposta, confirmacoes=self._confirmacoes)
        removida = await self._propostas.excluir(id_da_proposta)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def pertence(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        return await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem)

    async def definir_atual(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> PropostaSaida:
        proposta = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_proposta)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        # T18 (M5): rascunho de geração incompleta responde 409 `geracao_incompleta` (e não o `conflito` genérico de status).
        await exigir_geracao_completa(self._sessao, id_da_viagem, id_da_proposta)
        if proposta.status_exibicao not in _STATUS_VISIVEL:
            raise Conflito()
        if proposta.atual:
            return _saida(proposta)
        anterior = await self._propostas.buscar_atual(id_da_viagem)
        if anterior is not None:
            anterior.atual = False
            await self._propostas.atualizar(anterior)
        proposta.atual = True
        await self._propostas.atualizar(proposta)
        await self.concluir()
        return _saida(proposta)

    async def _da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
    ) -> Proposta:
        await exigir_viagem_da_conta(self._viagens, id_do_solicitante, id_da_viagem)
        proposta = await self._propostas.buscar_da_viagem(id_da_proposta, id_da_viagem)
        if proposta is None:
            raise RecursoNaoEncontrado()
        return proposta

    async def _todas(self, id_da_viagem: uuid.UUID) -> list[Proposta]:
        return await listar_todas(self._propostas.listar, id_da_viagem, PropostaRepository.LIMITE_MAXIMO)

    async def _dias_da_proposta(self, id_da_proposta: uuid.UUID) -> list[DiaRoteiro]:
        return await listar_todas(self._dias.listar, id_da_proposta, DiaRoteiroRepository.LIMITE_MAXIMO)


def _saida(proposta: Proposta) -> PropostaSaida:
    return PropostaSaida(
        id=proposta.id,
        id_da_viagem=proposta.id_da_viagem,
        numero_da_proposta=proposta.numero_da_proposta,
        status_exibicao=proposta.status_exibicao,
        atual=proposta.atual,
        data_inicio=proposta.data_inicio,
        quantidade_de_dias=proposta.quantidade_de_dias,
        data_criacao=proposta.data_criacao,
    )


def _dia(dia: DiaRoteiro) -> DiaDeProposta:
    return DiaDeProposta(
        id=dia.id,
        numero_do_dia=dia.numero_do_dia,
        data_dia=dia.data_dia,
        titulo_do_dia=dia.titulo_do_dia,
    )
