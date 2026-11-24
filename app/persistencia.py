"""Infraestrutura do SQLAlchemy.

Não declara entidades e não cria tabelas. O banco `viagen` já existe.
"""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool

from app.banco import TEMPO_LIMITE_SEGUNDOS
from app.configuracao import Configuracao


class Base(DeclarativeBase):
    """Base compartilhada dos modelos futuros."""


def registrar_modelos() -> None:
    """Importa os modelos autorizados para registrá-los na `Base`.

    O import é o registro. Não cria tabela.
    """

    from app.modelos import aviso_roteiro as _aviso_roteiro
    from app.modelos import chamada_ia as _chamada_ia
    from app.modelos import configuracao as _configuracao
    from app.modelos import confirmacao as _confirmacao
    from app.modelos import conversa as _conversa
    from app.modelos import destino as _destino
    from app.modelos import dia_roteiro as _dia_roteiro
    from app.modelos import geracao as _geracao
    from app.modelos import lugar as _lugar
    from app.modelos import mensagem as _mensagem
    from app.modelos import notificacao as _notificacao
    from app.modelos import parada as _parada
    from app.modelos import ponto_destino as _ponto_destino
    from app.modelos import preferencia as _preferencia
    from app.modelos import proposta as _proposta
    from app.modelos import trajeto as _trajeto
    from app.modelos import trecho_da_hospedagem as _trecho_da_hospedagem
    from app.modelos import usuario as _usuario
    from app.modelos import viagem as _viagem

    if _usuario.Usuario.__tablename__ != "usuarios":
        raise RuntimeError("o modelo Usuario deixou de apontar para usuarios")
    if _preferencia.Preferencia.__tablename__ != "preferencias":
        raise RuntimeError("o modelo Preferencia deixou de apontar para preferencias")
    if _notificacao.Notificacao.__tablename__ != "notificacoes":
        raise RuntimeError("o modelo Notificacao deixou de apontar para notificacoes")
    if _configuracao.Configuracao.__tablename__ != "configuracoes":
        raise RuntimeError("o modelo Configuracao deixou de apontar para configuracoes")
    if _viagem.Viagem.__tablename__ != "viagens":
        raise RuntimeError("o modelo Viagem deixou de apontar para viagens")
    if _destino.Destino.__tablename__ != "destinos":
        raise RuntimeError("o modelo Destino deixou de apontar para destinos")
    if _proposta.Proposta.__tablename__ != "propostas":
        raise RuntimeError("o modelo Proposta deixou de apontar para propostas")
    if _dia_roteiro.DiaRoteiro.__tablename__ != "dias_roteiro":
        raise RuntimeError("o modelo DiaRoteiro deixou de apontar para dias_roteiro")
    if _parada.Parada.__tablename__ != "paradas":
        raise RuntimeError("o modelo Parada deixou de apontar para paradas")
    if _ponto_destino.PontoDestino.__tablename__ != "pontos_destino":
        raise RuntimeError("o modelo PontoDestino deixou de apontar para pontos_destino")
    if _lugar.Lugar.__tablename__ != "lugares":
        raise RuntimeError("o modelo Lugar deixou de apontar para lugares")
    if _trajeto.Trajeto.__tablename__ != "trajetos":
        raise RuntimeError("o modelo Trajeto deixou de apontar para trajetos")
    if _trecho_da_hospedagem.TrechoDaHospedagem.__tablename__ != "trechos_da_hospedagem":
        raise RuntimeError("o modelo TrechoDaHospedagem deixou de apontar para trechos_da_hospedagem")
    if _conversa.Conversa.__tablename__ != "conversas":
        raise RuntimeError("o modelo Conversa deixou de apontar para conversas")
    if _mensagem.Mensagem.__tablename__ != "mensagens":
        raise RuntimeError("o modelo Mensagem deixou de apontar para mensagens")
    if _geracao.Geracao.__tablename__ != "geracoes":
        raise RuntimeError("o modelo Geracao deixou de apontar para geracoes")
    if _chamada_ia.ChamadaIA.__tablename__ != "chamadas_ia":
        raise RuntimeError("o modelo ChamadaIA deixou de apontar para chamadas_ia")
    if _aviso_roteiro.AvisoRoteiro.__tablename__ != "avisos_roteiro":
        raise RuntimeError("o modelo AvisoRoteiro deixou de apontar para avisos_roteiro")
    if _confirmacao.Confirmacao.__tablename__ != "confirmacoes":
        raise RuntimeError("o modelo Confirmacao deixou de apontar para confirmacoes")


def url_do_banco(configuracao: Configuracao) -> URL:
    """Monta a URL do motor com a mesma configuração de `app.banco`."""

    return URL.create(
        drivername="postgresql+psycopg",
        username=configuracao.viagen_banco_usuario,
        password=configuracao.viagen_banco_senha or None,
        host=configuracao.viagen_banco_host,
        port=configuracao.viagen_banco_porta,
        database=configuracao.viagen_banco_nome,
    )


def criar_motor(configuracao: Configuracao) -> AsyncEngine:
    """Cria o motor assíncrono. A criação não abre conexão."""

    return create_async_engine(
        url_do_banco(configuracao),
        poolclass=NullPool,
        # Erros do SQLAlchemy não repetem os parâmetros (e-mail, hash, texto) no log (AUD-35).
        hide_parameters=True,
        connect_args={"connect_timeout": TEMPO_LIMITE_SEGUNDOS},
    )


def criar_fabrica_de_sessoes(motor: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(motor, expire_on_commit=False)


async def obter_sessao(pedido: Request) -> AsyncIterator[AsyncSession]:
    """Dependência do FastAPI. Abre uma sessão e a fecha ao fim do pedido.

    Não grava sozinha. O código de negócio futuro chama `commit` quando a
    operação estiver completa.
    """

    fabrica: async_sessionmaker[AsyncSession] = pedido.app.state.fabrica_de_sessoes
    async with fabrica() as sessao:
        yield sessao
