"""Mede os trajetos consecutivos de um dia. Não muda a ordem das paradas."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, Conflito, CoordenadasAusentes, RecursoNaoEncontrado
from app.esquemas.deslocamento import CalculoDoDia, PedidoDeTrecho, PedidoDoDia, TrechoCalculado
from app.mapas.deslocamento import Ponto, TrechoMedido, calcular_no_google, ponto_de
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.lugar import LugarRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.trajeto import _saida

_PARADAS_NO_MAXIMO = 27


class DeslocamentoServico(Servico):
    """Uma chamada ao Google por operação. A gravação só acontece depois da resposta válida."""

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._lugares = self.na_sessao(LugarRepository)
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
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        saida, chegada = await self._seguidas(id_do_dia, pedido.id_saida, pedido.id_chegada)
        origem, destino = await self._pontos([saida, chegada])
        medidas = await calcular_no_google(
            configuracao,
            origem,
            destino,
            [],
            pedido.transporte,
            evitar_pedagios=pedido.evitar_pedagios,
            partida=pedido.partida.isoformat() if pedido.partida else None,
            incluir_linha=True,
        )
        trajeto = await self._gravar_trecho(saida, chegada, medidas[0], pedido.transporte)
        await self.concluir()
        return _resposta(pedido.transporte, medidas[0], trajeto)

    async def calcular_dia(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        pedido: PedidoDoDia,
        configuracao: Configuracao,
    ) -> CalculoDoDia:
        await self._dia_da_conta(id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        paradas = await self._paradas_do_dia(id_do_dia)
        if len(paradas) < 2:
            raise CalculoDeRotaRecusado("O dia precisa de pelo menos duas paradas.")
        if len(paradas) > _PARADAS_NO_MAXIMO:
            raise CalculoDeRotaRecusado("O dia excede o limite de 27 paradas do cálculo.")
        pontos = await self._pontos(paradas)
        medidas = await calcular_no_google(
            configuracao,
            pontos[0],
            pontos[-1],
            pontos[1:-1],
            pedido.transporte,
            evitar_pedagios=pedido.evitar_pedagios,
            partida=pedido.partida.isoformat() if pedido.partida else None,
            incluir_linha=False,
        )
        if len(medidas) != len(paradas) - 1:
            raise CalculoDeRotaRecusado("O Google não devolveu um trecho para cada parada seguida.")
        gravados = await self._substituir_dia(paradas, medidas, pedido.transporte)
        await self.concluir()
        return CalculoDoDia(
            trechos=[
                _resposta(pedido.transporte, medida, trajeto)
                for medida, trajeto in zip(medidas, gravados, strict=True)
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
        medidas: list[TrechoMedido],
        transporte: str,
    ) -> list[Trajeto]:
        atuais = await self._trajetos.listar_por_saidas([parada.id for parada in paradas])
        for trajeto in atuais:
            await self._trajetos.excluir(trajeto.id)
        gravados = []
        for saida, chegada, medida in zip(paradas[:-1], paradas[1:], medidas, strict=True):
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

    async def _pontos(self, paradas: list[Parada]) -> list[Ponto]:
        identificadores = [parada.id_lugar for parada in paradas if parada.id_lugar is not None]
        if len(identificadores) != len(paradas):
            raise CoordenadasAusentes()
        lugares = {
            lugar.id: lugar
            for lugar in await self._lugares.buscar_por_ids(list(dict.fromkeys(identificadores)))
        }
        pontos = []
        for parada in paradas:
            lugar = lugares.get(parada.id_lugar) if parada.id_lugar is not None else None
            if lugar is None:
                raise CoordenadasAusentes()
            pontos.append(ponto_de(lugar.latitude, lugar.longitude))
        return pontos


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
