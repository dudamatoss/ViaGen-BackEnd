"""Regras da viagem. Não abre outra sessão e não gera roteiro."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import RecursoNaoEncontrado
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida
from app.modelos.viagem import Viagem
from app.repositorios.lugar import LugarRepository
from app.servicos import recomendacoes
from app.repositorios.usuario import UsuarioRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico
from app.servicos.hospedagem_do_dia import aeroporto_para_esquema


class ViagemServico(Servico):
    """Pedidos de planejamento da própria conta.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. Esta camada não cria destino,
    proposta, geração nem conversa, e não percorre esses relacionamentos.
    A exclusão apaga a linha de `viagens`; o banco remove os filhos em cascata.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)
        self._viagens = self.na_sessao(ViagemRepository)
        self._lugares = self.na_sessao(LugarRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        dados: CadastroDeViagem,
    ) -> ViagemSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        await self._exigir_lugar(dados.id_lugar_partida)
        viagem = _nova(id_do_usuario, dados)
        await self._viagens.adicionar(viagem)
        await self.concluir()
        return await self._saida(viagem)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> ViagemSaida:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        return await self._saida(viagem)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[ViagemSaida]:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        viagens = await self._viagens.listar(
            id_do_usuario,
            limite=limite,
            deslocamento=deslocamento,
        )
        lugares = await self._aeroportos(viagens)
        return [_saida(viagem, lugares) for viagem in viagens]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        dados: AtualizacaoDeViagem,
    ) -> ViagemSaida:
        viagem = await self._viagens.buscar_do_usuario(id_da_viagem, id_do_solicitante)
        if viagem is None:
            raise RecursoNaoEncontrado()
        if dados.foi_informado("id_lugar_partida"):
            await self._exigir_lugar(dados.id_lugar_partida)
        alteracoes = dados.campos_informados()
        if not alteracoes:
            return await self._saida(viagem)
        for campo, valor in alteracoes.items():
            setattr(viagem, campo, valor)
        if (
            dados.foi_informado("faixa_de_orcamento")
            and viagem.faixa_de_orcamento != "personalizado"
            and not dados.foi_informado("orcamento_por_pessoa")
        ):
            viagem.orcamento_por_pessoa = None
        viagem.data_atualizacao = datetime.now(timezone.utc)
        await self._viagens.atualizar(viagem)
        await self.concluir()
        return await self._saida(viagem)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        removida = await self._viagens.excluir(id_da_viagem)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()
        recomendacoes.esquecer_da_viagem(id_da_viagem)

    async def pertence(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != id_do_usuario:
            return False
        return await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_usuario)

    async def _exigir_a_propria_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        if id_do_solicitante != id_do_usuario:
            raise RecursoNaoEncontrado()
        if not await self._usuarios.existe(id_do_usuario):
            raise RecursoNaoEncontrado()

    async def _aeroportos(self, viagens) -> dict:
        ids = [
            i
            for viagem in viagens
            for i in (viagem.id_lugar_aeroporto_chegada, viagem.id_lugar_aeroporto_saida)
            if i is not None
        ]
        if not ids:
            return {}
        return {lugar.id: lugar for lugar in await self._lugares.buscar_por_ids(ids)}

    async def _saida(self, viagem: Viagem) -> ViagemSaida:
        return _saida(viagem, await self._aeroportos([viagem]))

    async def _exigir_lugar(self, id_lugar: uuid.UUID | None) -> None:
        if id_lugar is None:
            return
        if not await self._lugares.existe(id_lugar):
            raise RecursoNaoEncontrado()


def _nova(id_do_usuario: uuid.UUID, dados: CadastroDeViagem) -> Viagem:
    viagem = Viagem(id_do_usuario=id_do_usuario)
    _aplicar(viagem, dados)
    return viagem


def _aplicar(viagem: Viagem, dados: CadastroDeViagem | AtualizacaoDeViagem) -> None:
    viagem.local_de_partida = dados.local_de_partida
    viagem.id_lugar_partida = dados.id_lugar_partida
    viagem.quantidade_de_dias = dados.quantidade_de_dias
    viagem.quantidade_de_viajantes = dados.quantidade_de_viajantes
    viagem.data_de_inicio = dados.data_de_inicio
    viagem.faixa_de_orcamento = dados.faixa_de_orcamento
    viagem.orcamento_por_pessoa = dados.orcamento_por_pessoa
    viagem.moeda = dados.moeda
    viagem.atracoes = dados.atracoes
    viagem.observacoes = dados.observacoes
    viagem.link_da_imagem_de_capa = dados.link_da_imagem_de_capa
    viagem.resumo_do_roteiro = dados.resumo_do_roteiro


def _saida(viagem: Viagem, lugares: dict | None = None) -> ViagemSaida:
    lugares = lugares or {}
    return ViagemSaida(
        id=viagem.id,
        id_do_usuario=viagem.id_do_usuario,
        local_de_partida=viagem.local_de_partida,
        id_lugar_partida=viagem.id_lugar_partida,
        quantidade_de_dias=viagem.quantidade_de_dias,
        quantidade_de_viajantes=viagem.quantidade_de_viajantes,
        data_de_inicio=viagem.data_de_inicio,
        faixa_de_orcamento=viagem.faixa_de_orcamento,
        orcamento_por_pessoa=viagem.orcamento_por_pessoa,
        moeda=viagem.moeda,
        atracoes=viagem.atracoes,
        observacoes=viagem.observacoes,
        link_da_imagem_de_capa=viagem.link_da_imagem_de_capa,
        resumo_do_roteiro=viagem.resumo_do_roteiro,
        data_criacao=viagem.data_criacao,
        data_atualizacao=viagem.data_atualizacao,
        aeroporto_de_chegada=aeroporto_para_esquema(
            viagem, lugares.get(viagem.id_lugar_aeroporto_chegada), saida=False
        ),
        aeroporto_de_saida=aeroporto_para_esquema(
            viagem, lugares.get(viagem.id_lugar_aeroporto_saida), saida=True
        ),
    )
