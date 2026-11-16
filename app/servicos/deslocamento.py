"""Mede os trajetos consecutivos de um dia. Não muda a ordem das paradas."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, Conflito, CoordenadasAusentes, RecursoNaoEncontrado
from app.esquemas.deslocamento import CalculoDoDia, PedidoDeTrecho, PedidoDoDia, TrechoCalculado
from app.mapas.deslocamento import Ponto, TrechoMedido, calcular_no_google
from app.mapas.identificacao import mensagem_de_paradas_sem_lugar
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.repositorios.destino import DestinoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.ponto_destino import PontoDestinoRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import (
    evitar_pedagio_no_carro,
    partida_do_transporte_publico,
    transporte_da_viagem,
)
from app.servicos.trajeto import _saida

_PARADAS_NO_MAXIMO = 27


class DeslocamentoServico(Servico):
    """Uma chamada ao Google por sequência contínua com coordenada.

    A gravação só acontece depois da resposta válida. Trecho sem as duas
    pontas localizadas não entra no resultado e não recebe medida inventada.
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
        self._trajetos = self.na_sessao(TrajetoRepository)

    async def calcular_trecho(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDeTrecho,
        configuracao: Configuracao,
    ) -> TrechoCalculado:
        _pedido_ignorado(pedido)
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        saida, chegada = await self._seguidas(id_do_dia, pedido.id_saida, pedido.id_chegada)
        transporte, partida, evitar_pedagios = await self._preferencia(
            id_do_solicitante,
            id_da_viagem,
            id_da_proposta,
            id_do_dia,
            [saida, chegada],
        )
        origem, destino = await self._pontos(id_da_viagem, [saida, chegada], configuracao)
        medidas = await calcular_no_google(
            configuracao,
            origem,
            destino,
            [],
            transporte,
            evitar_pedagios=evitar_pedagios,
            partida=partida,
            incluir_linha=True,
        )
        trajeto = await self._gravar_trecho(saida, chegada, medidas[0], transporte)
        await self.concluir()
        return _resposta(transporte, medidas[0], trajeto)

    async def calcular_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDoDia,
        configuracao: Configuracao,
    ) -> CalculoDoDia:
        _pedido_ignorado(pedido)
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        paradas = await self._paradas_do_dia(id_do_dia)
        if len(paradas) < 2:
            raise CalculoDeRotaRecusado("O dia precisa de pelo menos duas paradas.")
        if len(paradas) > _PARADAS_NO_MAXIMO:
            raise CalculoDeRotaRecusado("O dia excede o limite de 27 paradas do cálculo.")
        transporte, partida, evitar_pedagios = await self._preferencia(
            id_do_solicitante,
            id_da_viagem,
            id_da_proposta,
            id_do_dia,
            paradas,
        )
        locais = await self._locais(id_da_viagem, paradas, configuracao)
        cadeias = _cadeias(paradas, locais)
        if not cadeias:
            faltantes = [
                parada.nome_da_parada
                for parada, ponto in zip(paradas, locais, strict=True)
                if ponto is None
            ]
            raise CoordenadasAusentes(mensagem_de_paradas_sem_lugar(faltantes))
        pares: list[tuple[Parada, Parada, TrechoMedido]] = []
        for cadeia in cadeias:
            pontos = [ponto for _parada, ponto in cadeia]
            medidas = await calcular_no_google(
                configuracao,
                pontos[0],
                pontos[-1],
                pontos[1:-1],
                transporte,
                evitar_pedagios=evitar_pedagios,
                partida=partida,
                incluir_linha=False,
            )
            if len(medidas) != len(cadeia) - 1:
                raise CalculoDeRotaRecusado("O Google não devolveu um trecho para cada parada seguida.")
            for indice, medida in enumerate(medidas):
                pares.append((cadeia[indice][0], cadeia[indice + 1][0], medida))
        gravados = await self._substituir_dia(paradas, pares, transporte)
        await self.concluir()
        return CalculoDoDia(
            trechos=[
                _resposta(transporte, medida, trajeto)
                for (_saida, _chegada, medida), trajeto in zip(pares, gravados, strict=True)
            ]
        )

    async def _gravar_trecho(
        self,
        saida: Parada,
        chegada: Parada,
        medida: TrechoMedido,
        transporte: str,
    ) -> Trajeto:
        por_saida = await self._trajetos.listar_por_saida(saida.id)
        por_chegada = await self._trajetos.listar_por_chegada(chegada.id)
        linha = por_saida[0] if por_saida else None
        outra = por_chegada[0] if por_chegada else None
        if linha is not None and outra is not None and linha.id != outra.id:
            raise Conflito()
        if linha is None and outra is not None:
            linha = outra
        if linha is None:
            linha = Trajeto(id_saida=saida.id, id_chegada=chegada.id)
            await self._trajetos.adicionar(linha)
        linha.id_saida = saida.id
        linha.id_chegada = chegada.id
        _medir(linha, medida, transporte)
        await self._trajetos.atualizar(linha)
        return linha

    async def _substituir_dia(
        self,
        paradas: list[Parada],
        pares: list[tuple[Parada, Parada, TrechoMedido]],
        transporte: str,
    ) -> list[Trajeto]:
        atuais = await self._trajetos.listar_por_saidas([parada.id for parada in paradas])
        for trajeto in atuais:
            await self._trajetos.excluir(trajeto.id)
        gravados = []
        for saida, chegada, medida in pares:
            linha = Trajeto(id_saida=saida.id, id_chegada=chegada.id)
            _medir(linha, medida, transporte)
            await self._trajetos.adicionar(linha)
            gravados.append(linha)
        return gravados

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

    async def _seguidas(
        self,
        id_do_dia: uuid.UUID,
        id_saida: uuid.UUID,
        id_chegada: uuid.UUID,
    ) -> tuple[Parada, Parada]:
        saida = await self._paradas.buscar_do_dia(id_saida, id_do_dia)
        chegada = await self._paradas.buscar_do_dia(id_chegada, id_do_dia)
        if saida is None or chegada is None:
            raise RecursoNaoEncontrado()
        if chegada.ordem_no_dia != saida.ordem_no_dia + 1:
            raise Conflito()
        return saida, chegada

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

    async def _paradas_do_dia(self, id_do_dia: uuid.UUID) -> list[Parada]:
        paradas: list[Parada] = []
        deslocamento = 0
        limite = ParadaRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._paradas.listar(id_do_dia, limite=limite, deslocamento=deslocamento)
            paradas.extend(pagina)
            if len(pagina) < limite:
                return paradas
            deslocamento += limite

    def _identificacao(self, configuracao: Configuracao) -> IdentificacaoDeParada:
        return IdentificacaoDeParada(
            self._sessao,
            self._lugares,
            self._paradas,
            self._destinos,
            self._pontos_destino,
            configuracao,
        )

    async def _pontos(self, id_da_viagem: uuid.UUID, paradas: list[Parada], configuracao: Configuracao) -> list[Ponto]:
        return await self._identificacao(configuracao).pontos(id_da_viagem, paradas)

    async def _locais(
        self,
        id_da_viagem: uuid.UUID,
        paradas: list[Parada],
        configuracao: Configuracao,
    ) -> list[Ponto | None]:
        return await self._identificacao(configuracao).locais(id_da_viagem, paradas)


def _cadeias(
    paradas: list[Parada],
    pontos: list[Ponto | None],
) -> list[list[tuple[Parada, Ponto]]]:
    """Sequências seguidas em que as duas pontas de cada trecho têm coordenada."""

    grupos: list[list[tuple[Parada, Ponto]]] = []
    atual: list[tuple[Parada, Ponto]] = []
    for parada, ponto in zip(paradas, pontos, strict=True):
        if ponto is None:
            if len(atual) >= 2:
                grupos.append(atual)
            atual = []
            continue
        atual.append((parada, ponto))
    if len(atual) >= 2:
        grupos.append(atual)
    return grupos


def _pedido_ignorado(pedido: PedidoDeTrecho | PedidoDoDia) -> None:
    """O corpo não escolhe meio, pedágio nem partida. Esses dados vêm da viagem."""

    _ = (pedido.transporte, pedido.evitar_pedagios, pedido.partida)


def _medir(linha: Trajeto, medida: TrechoMedido, transporte: str) -> None:
    linha.transporte = transporte
    linha.distancia_em_metros = medida.distancia_em_metros
    linha.tempo_em_segundos = medida.tempo_em_segundos
    linha.servico = "rotas_do_google"
    linha.data_calculo = datetime.now(timezone.utc)


def _resposta(transporte: str, medida: TrechoMedido, trajeto: Trajeto) -> TrechoCalculado:
    return TrechoCalculado(
        transporte=transporte,
        distancia_em_metros=medida.distancia_em_metros,
        tempo_em_segundos=medida.tempo_em_segundos,
        polilinha=medida.polilinha,
        trajeto=_saida(trajeto),
    )
