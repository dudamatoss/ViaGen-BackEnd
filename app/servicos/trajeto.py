"""Regras do trajeto entre duas paradas. Não abre outra sessão e não calcula rota."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.trajeto import AtualizacaoDeTrajeto, CadastroDeTrajeto, TrajetoSaida
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.repositorios.parada import ParadaRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.trajeto import TrajetoRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.acesso import bloquear_proposta, exigir_dia_da_conta


def _e_hospedagem(parada) -> bool:
    return getattr(parada, "tipo_da_parada", None) == "hospedagem"


class TrajetoServico(Servico):
    """Deslocamento entre a parada de ordem n e a de ordem n + 1 do mesmo dia.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. As duas pontas são colunas
    diferentes. Cada parada tem no máximo um trajeto de saída e um de
    chegada. Esta camada não mede distância nem consulta mapa.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._dias = self.na_sessao(DiaRoteiroRepository)
        self._paradas = self.na_sessao(ParadaRepository)
        self._trajetos = self.na_sessao(TrajetoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        dados: CadastroDeTrajeto,
    ) -> TrajetoSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        saida, chegada = await self._pontas_seguidas(id_do_dia, dados.id_saida, dados.id_chegada)
        await self._exigir_ponta_livre(saida.id, chegada.id, None)
        trajeto = Trajeto(id_saida=saida.id, id_chegada=chegada.id)
        _aplicar(trajeto, dados)
        await self._trajetos.adicionar(trajeto)
        await self.concluir()
        return _saida(trajeto)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_do_trajeto: uuid.UUID,
    ) -> TrajetoSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        trajeto = await self._do_dia(id_do_dia, id_do_trajeto)
        return _saida(trajeto)

    async def listar_por_saida(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_saida: uuid.UUID,
    ) -> list[TrajetoSaida]:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        parada = await self._paradas.buscar_do_dia(id_saida, id_do_dia)
        if parada is None:
            raise RecursoNaoEncontrado()
        if _e_hospedagem(parada):
            return []  # P8/D2: o hotel não é parada da rota; trajeto antigo dele só somem no recálculo (nada é apagado)
        trajetos = await self._trajetos.listar_por_saida(id_saida)
        return [_saida(t) for t in trajetos if not await self._liga_hospedagem(id_do_dia, t.id_chegada)]

    async def listar_por_chegada(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_chegada: uuid.UUID,
    ) -> list[TrajetoSaida]:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        parada = await self._paradas.buscar_do_dia(id_chegada, id_do_dia)
        if parada is None:
            raise RecursoNaoEncontrado()
        if _e_hospedagem(parada):
            return []
        trajetos = await self._trajetos.listar_por_chegada(id_chegada)
        return [_saida(t) for t in trajetos if not await self._liga_hospedagem(id_do_dia, t.id_saida)]

    async def _liga_hospedagem(self, id_do_dia: uuid.UUID, id_da_outra_ponta: uuid.UUID) -> bool:
        """A outra ponta do trajeto é uma parada de hospedagem? (leitura; só filtra a exibição, não apaga)"""

        outra = await self._paradas.buscar_do_dia(id_da_outra_ponta, id_do_dia)
        return outra is not None and _e_hospedagem(outra)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_do_trajeto: uuid.UUID,
        dados: AtualizacaoDeTrajeto,
    ) -> TrajetoSaida:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        trajeto = await self._do_dia(id_do_dia, id_do_trajeto)
        id_saida = dados.id_saida if dados.foi_informado("id_saida") else trajeto.id_saida
        id_chegada = dados.id_chegada if dados.foi_informado("id_chegada") else trajeto.id_chegada
        saida, chegada = await self._pontas_seguidas(id_do_dia, id_saida, id_chegada)
        await self._exigir_ponta_livre(saida.id, chegada.id, trajeto.id)
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return _saida(trajeto)
        for campo, valor in alteracoes.items():
            setattr(trajeto, campo, valor)
        await self._trajetos.atualizar(trajeto)
        await self.concluir()
        return _saida(trajeto)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_proposta: uuid.UUID,
        id_do_dia: uuid.UUID,
        id_do_trajeto: uuid.UUID,
    ) -> None:
        await exigir_dia_da_conta(self._viagens, self._propostas, self._dias, id_do_solicitante, id_da_viagem, id_da_proposta, id_do_dia)
        await bloquear_proposta(self._propostas, id_da_proposta)  # T14-71
        trajeto = await self._do_dia(id_do_dia, id_do_trajeto)
        removido = await self._trajetos.excluir(trajeto.id)
        if removido is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def _pontas_seguidas(
        self,
        id_do_dia: uuid.UUID,
        id_saida: uuid.UUID,
        id_chegada: uuid.UUID,
    ) -> tuple[Parada, Parada]:
        saida = await self._paradas.buscar_do_dia(id_saida, id_do_dia)
        chegada = await self._paradas.buscar_do_dia(id_chegada, id_do_dia)
        if saida is None or chegada is None:
            raise RecursoNaoEncontrado()
        if saida.id == chegada.id or chegada.ordem_no_dia != saida.ordem_no_dia + 1:
            raise Conflito()
        return saida, chegada

    async def _exigir_ponta_livre(
        self,
        id_saida: uuid.UUID,
        id_chegada: uuid.UUID,
        id_do_trajeto: uuid.UUID | None,
    ) -> None:
        for trajeto in await self._trajetos.listar_por_saida(id_saida):
            if trajeto.id != id_do_trajeto:
                raise Conflito()
        for trajeto in await self._trajetos.listar_por_chegada(id_chegada):
            if trajeto.id != id_do_trajeto:
                raise Conflito()

    async def _do_dia(self, id_do_dia: uuid.UUID, id_do_trajeto: uuid.UUID) -> Trajeto:
        deslocamento = 0
        limite = ParadaRepository.LIMITE_MAXIMO
        while True:
            pagina = await self._paradas.listar(
                id_do_dia,
                limite=limite,
                deslocamento=deslocamento,
            )
            for trajeto in await self._trajetos.listar_por_saidas([parada.id for parada in pagina]):  # uma consulta por página
                if trajeto.id != id_do_trajeto:
                    continue
                chegada = await self._paradas.buscar_do_dia(trajeto.id_chegada, id_do_dia)
                if chegada is None:
                    raise RecursoNaoEncontrado()
                return trajeto
            if len(pagina) < limite:
                raise RecursoNaoEncontrado()
            deslocamento += limite


def _aplicar(trajeto: Trajeto, dados: CadastroDeTrajeto) -> None:
    trajeto.id_saida = dados.id_saida
    trajeto.id_chegada = dados.id_chegada
    trajeto.transporte = dados.transporte
    trajeto.distancia_em_metros = dados.distancia_em_metros
    trajeto.tempo_em_segundos = dados.tempo_em_segundos
    trajeto.servico = dados.servico
    trajeto.data_calculo = dados.data_calculo


def _saida(trajeto: Trajeto) -> TrajetoSaida:
    return TrajetoSaida(
        id=trajeto.id,
        id_saida=trajeto.id_saida,
        id_chegada=trajeto.id_chegada,
        transporte=trajeto.transporte,
        distancia_em_metros=trajeto.distancia_em_metros,
        tempo_em_segundos=trajeto.tempo_em_segundos,
        servico=trajeto.servico,
        data_calculo=trajeto.data_calculo,
    )
