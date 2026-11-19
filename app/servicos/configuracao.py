"""Regras de idioma e aparência da conta. Não abre outra sessão."""

import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.configuracao import ConfiguracaoSaida
from app.modelos.configuracao import Configuracao
from app.repositorios.configuracao import ConfiguracaoRepository
from app.repositorios.usuario import UsuarioRepository
from app.servicos.base import Servico

_IDIOMA = "pt-BR"
_APARENCIAS = frozenset({"claro", "escuro", "sistema"})


class ConfiguracaoServico(Servico):
    """Uma linha opcional por conta. Quem pede só alcança a própria.

    A sessão chega pronta. Os repositórios saem dela. Gravação chama
    `concluir` uma vez. Leitura não grava. A chave é `id_do_usuario`.
    O cadastro da conta não cria esta linha. Esta camada não grava
    preferência de viagem e não é a configuração de ambiente.
    """

    def __init__(self, sessao: AsyncSession) -> None:
        super().__init__(sessao)
        self._usuarios = self.na_sessao(UsuarioRepository)
        self._configuracoes = self.na_sessao(ConfiguracaoRepository)

    async def cadastrar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        *,
        idioma: str = _IDIOMA,
        aparencia_da_tela: str = "sistema",
        tamanho_da_fonte: str = "padrao",
    ) -> ConfiguracaoSaida:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        idioma_gravado = _idioma(idioma)
        aparencia_gravada = _aparencia(aparencia_da_tela)
        tamanho_gravado = _tamanho_da_fonte(tamanho_da_fonte)
        if await self._configuracoes.existe(id_do_usuario):
            raise Conflito()
        configuracao = Configuracao(
            id_do_usuario=id_do_usuario,
            idioma=idioma_gravado,
            aparencia_da_tela=aparencia_gravada,
            tamanho_da_fonte=tamanho_gravado,
        )
        await self._configuracoes.adicionar(configuracao)
        await self.concluir()
        return _saida(configuracao)

    async def buscar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> ConfiguracaoSaida | None:
        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        configuracao = await self._configuracoes.buscar_por_usuario(id_do_usuario)
        if configuracao is None:
            return None
        return _saida(configuracao)

    async def buscar_do_usuario(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> ConfiguracaoSaida | None:
        """A chave da linha é o id da conta. A busca é a mesma de `buscar`."""
        return await self.buscar(id_do_solicitante, id_do_usuario)

    async def atualizar(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
        *,
        idioma: str,
        aparencia_da_tela: str,
        tamanho_da_fonte: str | None = None,
    ) -> ConfiguracaoSaida:
        """Substitui idioma e aparência. `tamanho_da_fonte` ausente (None) conserva o gravado."""

        await self._exigir_a_propria_conta(id_do_solicitante, id_do_usuario)
        configuracao = await self._configuracoes.buscar_por_usuario(id_do_usuario)
        if configuracao is None:
            raise RecursoNaoEncontrado()
        configuracao.idioma = _idioma(idioma)
        configuracao.aparencia_da_tela = _aparencia(aparencia_da_tela)
        if tamanho_da_fonte is not None:
            configuracao.tamanho_da_fonte = _tamanho_da_fonte(tamanho_da_fonte)
        configuracao.data_atualizacao = datetime.now(timezone.utc)
        await self._configuracoes.atualizar(configuracao)
        await self.concluir()
        return _saida(configuracao)

    async def excluir(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        removida = await self._configuracoes.excluir(id_do_usuario)
        if removida is None:
            raise RecursoNaoEncontrado()
        await self.concluir()

    async def existe(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> bool:
        if id_do_solicitante != id_do_usuario:
            return False
        return await self._configuracoes.existe(id_do_usuario)

    async def _exigir_a_propria_conta(
        self,
        id_do_solicitante: uuid.UUID,
        id_do_usuario: uuid.UUID,
    ) -> None:
        _recusar_outra_conta(id_do_solicitante, id_do_usuario)
        if not await self._usuarios.existe(id_do_usuario):
            raise RecursoNaoEncontrado()


def _saida(configuracao: Configuracao) -> ConfiguracaoSaida:
    return ConfiguracaoSaida(
        id_do_usuario=configuracao.id_do_usuario,
        idioma=configuracao.idioma,
        aparencia_da_tela=configuracao.aparencia_da_tela,
        tamanho_da_fonte=configuracao.tamanho_da_fonte,
        data_atualizacao=configuracao.data_atualizacao,
    )


def _recusar_outra_conta(id_do_solicitante: uuid.UUID, id_do_usuario: uuid.UUID) -> None:
    if id_do_solicitante != id_do_usuario:
        raise RecursoNaoEncontrado()


def _idioma(valor: object) -> str:
    if not isinstance(valor, str) or valor.strip() != _IDIOMA:
        raise ValueError("valor não permitido")
    return _IDIOMA


_TAMANHOS_DA_FONTE = frozenset({"pequeno", "padrao", "grande", "muito_grande"})


def _tamanho_da_fonte(valor: object) -> str:
    if not isinstance(valor, str) or valor.strip() not in _TAMANHOS_DA_FONTE:
        raise ValueError("valor não permitido")
    return valor.strip()


def _aparencia(valor: object) -> str:
    if not isinstance(valor, str):
        raise ValueError("valor não permitido")
    texto = valor.strip()
    if texto not in _APARENCIAS:
        raise ValueError("valor não permitido")
    return texto
