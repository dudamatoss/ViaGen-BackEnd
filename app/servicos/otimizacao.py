"""Propõe a ordem de um dia. Não grava parada, trajeto nem confirmação."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, RecursoNaoEncontrado
from app.esquemas.deslocamento import PedidoDoDia
from app.esquemas.otimizacao import ParadaNaOrdem, PropostaDeOrdem
from app.mapas.deslocamento import Ponto
from app.mapas.matriz import calcular_matriz_no_google
from app.mapas.ordem import Atividade, OrdemEscolhida, escolher_ordem, horarios_se_cruzam
from app.modelos.parada import Parada
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.preferencia import PreferenciaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import (
    evitar_pedagio_no_carro,
    partida_do_transporte_publico,
    transporte_da_viagem,
)


class OtimizacaoServico(Servico):
    """Lê um dia e devolve a comparação. A ordem e os trajetos não são gravados.

    A identificação de um lugar pode gravar coordenada e o vínculo da parada.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
        self._destinos = self.na_sessao(DestinoRepository)
        self._pontos_destino = self.na_sessao(PontoDestinoRepository)
        self._preferencias = self.na_sessao(PreferenciaRepository)

    async def propor(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDoDia,
        configuracao: Configuracao,
    ) -> PropostaDeOrdem:
        _pedido_ignorado(pedido)
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        preferencia = await self._preferencias.buscar_por_usuario(id_do_solicitante)
        paradas = await self._paradas_do_dia(id_do_dia)
        if len(paradas) < 2:
            return _resposta_curta(paradas)
        atividades = [_atividade(parada) for parada in paradas]
        if horarios_se_cruzam(atividades):
            raise CalculoDeRotaRecusado("Os horários definidos não cabem numa sequência.")
        transporte, partida, evitar_pedagios = await self._preferencia(
            id_do_solicitante,
            id_da_viagem,
            id_da_proposta,
            id_do_dia,
            paradas,
        )
        pontos = await self._pontos(id_da_viagem, paradas, configuracao)
        matriz = await calcular_matriz_no_google(
            configuracao,
            pontos,
            transporte,
            evitar_pedagios=evitar_pedagios,
            partida=partida,
        )
        escolha = escolher_ordem(atividades, matriz, preferencia)
        return _resposta(paradas, escolha)

    async def _dia_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        if not await self._propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
            raise RecursoNaoEncontrado()
        if await self._dias.buscar_da_proposta(id_do_dia, id_da_proposta) is None:
            raise RecursoNaoEncontrado()

    async def _paradas_do_dia(self, id_do_dia: uuid.UUID) -> list[Parada]:
        paradas: list[Parada] = []
        deslocamento = 0
        limite = ParadaRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._paradas.listar(id_do_dia, limite=limite, deslocamento=deslocamento)
            paradas.extend(pagina)
            if len(pagina) < limite:
                paradas.sort(key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
                return paradas
            deslocamento += limite

    async def _preferencia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        paradas: list[Parada],
    ) -> tuple[str, str | None, bool]:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        transporte = transporte_da_viagem(viagem.meio_de_locomocao)
        evitar = evitar_pedagio_no_carro(transporte, viagem.evitar_pedagios)
        if transporte != "transporte_publico":
            return transporte, None, evitar
        dia = await self._dias.buscar_da_proposta(id_do_dia, id_da_proposta)
        if dia is None:
            raise RecursoNaoEncontrado()
        hora = next(
            (parada.hora_de_inicio for parada in paradas if parada.hora_de_inicio is not None),
            None,
        )
        return transporte, partida_do_transporte_publico(dia.data_dia, hora), evitar

    async def _pontos(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto]:
        return await IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
        ).pontos(id_da_viagem, paradas)


def _pedido_ignorado(pedido: PedidoDoDia) -> None:
    """O corpo não escolhe meio, pedágio nem partida. Esses dados vêm da viagem."""

    _ = (pedido.transporte, pedido.evitar_pedagios, pedido.partida)


def _atividade(parada: Parada) -> Atividade:
    return Atividade(parada.hora_de_inicio, parada.hora_de_fim)


def _item(parada: Parada) -> ParadaNaOrdem:
    return ParadaNaOrdem(
        id=parada.id,
        ordem_no_dia=parada.ordem_no_dia,
        nome_da_parada=parada.nome_da_parada,
    )


def _resposta_curta(paradas: list[Parada]) -> PropostaDeOrdem:
    ordem = [_item(parada) for parada in paradas]
    return PropostaDeOrdem(
        adequada=True,
        ordem_atual=ordem,
        ordem_sugerida=list(ordem),
        justificativa="O dia tem menos de duas paradas. Não há percurso para comparar.",
    )


def _resposta(paradas: list[Parada], escolha: OrdemEscolhida) -> PropostaDeOrdem:
    return PropostaDeOrdem(
        adequada=escolha.adequada,
        ordem_atual=[_item(parada) for parada in paradas],
        ordem_sugerida=[_item(paradas[indice]) for indice in escolha.indices],
        distancia_atual_em_metros=escolha.distancia_atual,
        distancia_sugerida_em_metros=escolha.distancia_sugerida,
        tempo_atual_em_segundos=escolha.tempo_atual,
        tempo_sugerido_em_segundos=escolha.tempo_sugerido,
        diferenca_distancia_em_metros=escolha.distancia_atual - escolha.distancia_sugerida,
        diferenca_tempo_em_segundos=escolha.tempo_atual - escolha.tempo_sugerido,
        justificativa=escolha.justificativa,
    )
