"""Regras das tentativas de geração. Não abre outra sessão e não chama a IA."""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.geracao import AtualizacaoDeGeracao, CadastroDeGeracao, GeracaoSaida
from app.modelos.geracao import Geracao
from app.repositorios.conversa import ConversaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.proposta import PropostaRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico


class GeracaoServico(Servico):
    """Tentativas de roteiro da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A tentativa nasce `pendente`.
    Mensagem e proposta, quando vêm, já existem nessa viagem. Cada
    proposta entra em no máximo uma tentativa. Apagar a tentativa apaga
    as chamadas pelo banco e conserva a mensagem e a proposta. Esta
    camada não gera roteiro nem publica a versão.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._conversas = self.na_sessao(ConversaRepository)
        self._mensagens = self.na_sessao(MensagemRepository)
        self._propostas = self.na_sessao(PropostaRepository)
        self._geracoes = self.na_sessao(GeracaoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        dados: CadastroDeGeracao,
    ) -> GeracaoSaida:
        await self._viagem_da_conta(id_do_solicitante, id_da_viagem)
        await self._exigir_mensagem_da_viagem(id_da_viagem, dados.id_mensagem)
        await self._exigir_proposta_livre(id_da_viagem, dados.id_proposta_gerada, None)
        geracao = Geracao(
            id_da_viagem=id_da_viagem,
            origem=dados.origem,
            id_mensagem=dados.id_mensagem,
            id_proposta_gerada=dados.id_proposta_gerada,
            status_geracao="pendente",
        )
        await self._geracoes.adicionar(geracao)
        await self.concluir()
        return _saida(geracao)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        *,
        janela_em_curso: float | None = None,
    ) -> GeracaoSaida:
        geracao = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        return _saida(geracao, janela_em_curso)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
        janela_em_curso: float | None = None,
    ) -> list[GeracaoSaida]:
        await self._viagem_da_conta(id_do_solicitante, id_da_viagem)
        geracoes = await self._geracoes.listar(
            id_da_viagem,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(geracao, janela_em_curso) for geracao in geracoes]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
        dados: AtualizacaoDeGeracao,
    ) -> GeracaoSaida:
        geracao = await self._da_conta(id_do_solicitante, id_da_viagem, id_da_geracao)
        await self._exigir_mensagem_da_viagem(id_da_viagem, dados.id_mensagem)
        await self._exigir_proposta_livre(
            id_da_viagem,
            dados.id_proposta_gerada,
            geracao.id,
        )
        geracao.status_geracao = dados.status_geracao
        geracao.id_mensagem = dados.id_mensagem
        geracao.id_proposta_gerada = dados.id_proposta_gerada
        geracao.codigo_erro = dados.codigo_erro
        geracao.data_inicio = dados.data_inicio
        geracao.data_fim = dados.data_fim
        await self._geracoes.atualizar(geracao)
        await self.concluir()
        return _saida(geracao)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
    ) -> None:
        if not await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao):
            raise RecursoNaoEncontrado()
        removida = await self._geracoes.excluir(id_da_geracao)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def _viagem_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
    ) -> None:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()

    async def _da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
    ) -> Geracao:
        if not await self._geracao_da_conta(id_do_solicitante, id_da_viagem, id_da_geracao):
            raise RecursoNaoEncontrado()
        geracao = await self._geracoes.buscar_da_viagem(id_da_geracao, id_da_viagem)
        if geracao is None:
            raise RecursoNaoEncontrado()
        return geracao

    async def _geracao_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID,
    ) -> bool:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            return False
        return await self._geracoes.pertence_a_viagem(id_da_geracao, id_da_viagem)

    async def _exigir_mensagem_da_viagem(
        self,
        id_da_viagem: uuid.UUID,
        id_mensagem: uuid.UUID | None,
    ) -> None:
        if id_mensagem is None:
            return
        conversa = await self._conversas.buscar_por_viagem(id_da_viagem)
        if conversa is None or not await self._mensagens.pertence_a_conversa(
            id_mensagem,
            conversa.id,
        ):
            raise RecursoNaoEncontrado()

    async def _exigir_proposta_livre(
        self,
        id_da_viagem: uuid.UUID,
        id_proposta_gerada: uuid.UUID | None,
        id_da_geracao: uuid.UUID | None,
    ) -> None:
        if id_proposta_gerada is None:
            return
        if not await self._propostas.pertence_a_viagem(id_proposta_gerada, id_da_viagem):
            raise RecursoNaoEncontrado()
        ocupante = await self._geracoes.buscar_por_proposta(id_proposta_gerada)
        if ocupante is not None and ocupante.id != id_da_geracao:
            raise Conflito()


def _saida(geracao: Geracao, janela_em_curso: float | None = None) -> GeracaoSaida:
    """Monta a saída. Com `janela_em_curso`, a leitura aplica a regra da POST (R4).

    Uma geração inicial aberta (`pendente`/`em_andamento`) mais antiga que a janela
    é apresentada como `falhou`/`tentativa_interrompida`. A leitura só apresenta: não
    grava (GET não escreve, e uma geração lenta que ainda esteja rodando não é
    sobrescrita por uma leitura). Quem grava o encerramento é a próxima POST.
    """

    if janela_em_curso is not None and _interrompida(geracao, janela_em_curso):
        return GeracaoSaida(
            id=geracao.id,
            id_da_viagem=geracao.id_da_viagem,
            origem=geracao.origem,
            id_mensagem=geracao.id_mensagem,
            status_geracao="falhou",
            id_proposta_gerada=geracao.id_proposta_gerada,
            codigo_erro="tentativa_interrompida",
            data_pedido=geracao.data_pedido,
            data_inicio=geracao.data_inicio,
            data_fim=geracao.data_fim,
        )
    return GeracaoSaida(
        id=geracao.id,
        id_da_viagem=geracao.id_da_viagem,
        origem=geracao.origem,
        id_mensagem=geracao.id_mensagem,
        status_geracao=geracao.status_geracao,
        id_proposta_gerada=geracao.id_proposta_gerada,
        codigo_erro=geracao.codigo_erro,
        data_pedido=geracao.data_pedido,
        data_inicio=geracao.data_inicio,
        data_fim=geracao.data_fim,
    )


def _interrompida(geracao: Geracao, janela_em_curso: float) -> bool:
    if geracao.origem != "planejamento_inicial":
        return False
    if geracao.status_geracao not in ("pendente", "em_andamento"):
        return False
    inicio = geracao.data_inicio or geracao.data_pedido
    return inicio < datetime.now(timezone.utc) - timedelta(seconds=janela_em_curso)
