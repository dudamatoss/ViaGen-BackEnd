"""Regras das mensagens de uma conversa. Não abre outra sessão e não chama a IA."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.mensagem import AtualizacaoDeMensagem, CadastroDeMensagem, FonteDaMensagem, MensagemSaida
from app.modelos.conversa import Conversa
from app.modelos.geracao import Geracao
from app.modelos.mensagem import Mensagem
from app.repositorios.conversa import ConversaRepository
from app.repositorios.geracao import GeracaoRepository
from app.repositorios.mensagem import MensagemRepository
from app.repositorios.viagem import ViagemRepository
from app.repositorios.paginacao import listar_todas
from app.servicos.base import Servico


class MensagemServico(Servico):
    """Falas do chat da viagem de quem pede.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A ordem cresce na conversa.
    A geração, quando informada, já existe na mesma viagem e recebe
    `id_mensagem`. Apagar a fala esvazia essa coluna pelo banco, sem
    apagar a tentativa. Esta camada não gera resposta.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._viagens = self.na_sessao(ViagemRepository)
        self._conversas = self.na_sessao(ConversaRepository)
        self._mensagens = self.na_sessao(MensagemRepository)
        self._geracoes = self.na_sessao(GeracaoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
        dados: CadastroDeMensagem,
    ) -> MensagemSaida:
        conversa = await self._conversa_da_conta(
            id_do_solicitante,
            id_da_viagem,
            id_da_conversa,
        )
        geracao = await self._geracao_da_viagem(id_da_viagem, dados.id_da_geracao)
        if geracao is not None and geracao.id_mensagem is not None:
            raise Conflito()
        mensagem = Mensagem(
            id_da_conversa=conversa.id,
            ordem_da_mensagem=await self._proxima_ordem(conversa.id),
            quem_escreveu=dados.quem_escreveu,
            texto_da_mensagem=dados.texto_da_mensagem,
        )
        await self._mensagens.adicionar(mensagem)
        if geracao is not None:
            geracao.id_mensagem = mensagem.id
            await self._geracoes.atualizar(geracao)
        _marcar_conversa(conversa)
        await self._conversas.atualizar(conversa)
        await self.concluir()
        return _saida(mensagem)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
        id_da_mensagem: uuid.UUID,
    ) -> MensagemSaida:
        await self._conversa_da_conta(id_do_solicitante, id_da_viagem, id_da_conversa)
        mensagem = await self._mensagens.buscar_da_conversa(id_da_mensagem, id_da_conversa)
        if mensagem is None:
            raise RecursoNaoEncontrado()
        return _saida(mensagem)

    async def listar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
        *,
        limite: int,
        deslocamento: int = 0,
    ) -> list[MensagemSaida]:
        await self._conversa_da_conta(id_do_solicitante, id_da_viagem, id_da_conversa)
        mensagens = await self._mensagens.listar(
            id_da_conversa,
            limite=limite,
            deslocamento=deslocamento,
        )
        return [_saida(mensagem) for mensagem in mensagens]

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
        id_da_mensagem: uuid.UUID,
        dados: AtualizacaoDeMensagem,
    ) -> MensagemSaida:
        conversa = await self._conversa_da_conta(
            id_do_solicitante,
            id_da_viagem,
            id_da_conversa,
        )
        mensagem = await self._mensagens.buscar_da_conversa(id_da_mensagem, id_da_conversa)
        if mensagem is None:
            raise RecursoNaoEncontrado()
        mensagem.quem_escreveu = dados.quem_escreveu
        mensagem.texto_da_mensagem = dados.texto_da_mensagem
        await self._mensagens.atualizar(mensagem)
        _marcar_conversa(conversa)
        await self._conversas.atualizar(conversa)
        await self.concluir()
        return _saida(mensagem)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
        id_da_mensagem: uuid.UUID,
    ) -> None:
        conversa = await self._conversa_da_conta(
            id_do_solicitante,
            id_da_viagem,
            id_da_conversa,
        )
        if not await self._mensagens.pertence_a_conversa(id_da_mensagem, id_da_conversa):
            raise RecursoNaoEncontrado()
        removida = await self._mensagens.excluir(id_da_mensagem)
        if removida is None:
            raise RecursoNaoEncontrado()
        _marcar_conversa(conversa)
        await self._conversas.atualizar(conversa)
        await self.concluir()

    async def _conversa_da_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_da_viagem: uuid.UUID,
        id_da_conversa: uuid.UUID,
    ) -> Conversa:
        if not await self._viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
            raise RecursoNaoEncontrado()
        conversa = await self._conversas.buscar_por_viagem(id_da_viagem)
        if conversa is None or conversa.id != id_da_conversa:
            raise RecursoNaoEncontrado()
        return conversa

    async def _proxima_ordem(self, id_da_conversa: uuid.UUID) -> int:
        acumulado = await listar_todas(self._mensagens.listar, id_da_conversa, MensagemRepository.LIMITE_MAXIMO)
        return 1 + max((mensagem.ordem_da_mensagem for mensagem in acumulado), default=0)

    async def _geracao_da_viagem(
        self,
        id_da_viagem: uuid.UUID,
        id_da_geracao: uuid.UUID | None,
    ) -> Geracao | None:
        if id_da_geracao is None:
            return None
        geracao = await self._geracoes.buscar_da_viagem(id_da_geracao, id_da_viagem)
        if geracao is None:
            raise RecursoNaoEncontrado()
        return geracao


def _marcar_conversa(conversa: Conversa) -> None:
    conversa.data_atualizacao = datetime.now(timezone.utc)


def _fontes(mensagem: Mensagem) -> list[FonteDaMensagem]:
    """Fontes gravadas, revalidadas: só `https` com domínio; item inválido ou fora do formato sai sem derrubar a leitura."""

    from app.validacao import url_https_valida, url_sem_rastreio

    itens = getattr(mensagem, "fontes", None)
    if not isinstance(itens, list):
        return []
    fontes: list[FonteDaMensagem] = []
    for item in itens[:3]:
        if not isinstance(item, dict):
            continue
        url = url_https_valida(item.get("url"))
        url = url_sem_rastreio(url) if url else None  # fala gravada antes da limpeza de utm_*
        titulo = item.get("titulo")
        if url is None or not isinstance(titulo, str) or not titulo.strip():
            continue
        origem = item.get("origem") if item.get("origem") in ("google_maps", "web", "mapa_do_lugar") else "web"
        # T20: o selo gravado pelo servidor volta na releitura; só `true` literal e só em fonte da web.
        oficial = origem == "web" and item.get("oficial") is True
        fontes.append(FonteDaMensagem(titulo=titulo.strip()[:200], url=url, origem=origem, oficial=oficial))
    return fontes


def _saida(mensagem: Mensagem) -> MensagemSaida:
    fontes = _fontes(mensagem)
    return MensagemSaida(
        id=mensagem.id,
        id_da_conversa=mensagem.id_da_conversa,
        ordem_da_mensagem=mensagem.ordem_da_mensagem,
        quem_escreveu=mensagem.quem_escreveu,
        texto_da_mensagem=mensagem.texto_da_mensagem,
        data_envio=mensagem.data_envio,
        fontes=fontes,
        fontes_consultadas_em=getattr(mensagem, "fontes_consultadas_em", None) if fontes else None,
    )
