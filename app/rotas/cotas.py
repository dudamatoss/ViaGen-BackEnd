"""Dependências de cota e de limite de uso das rotas que custam dinheiro (AUD-02).

Cada uma exige o token (`obter_usuario_atual`) e usa o `Limitador` da aplicação.
Passou do limite: `LimiteExcedido`, que vira 429 `limite_excedido` com `Retry-After`.

Google (R2 do Lote D): a cota conta **chamadas reais** ao Google, não requisições à API. A
dependência guarda em `app/mapas/uso.py` uma função que o cliente de mapas chama antes de
cada requisição ao Google (pesquisa, rota, matriz, identificação de parada, consulta do
assistente, execução de confirmação), então uma otimização que faz 8 chamadas gasta 8.
A rota ainda recusa de saída com 429 quando a cota já acabou.
"""

from collections.abc import AsyncIterator

from fastapi import Depends, Request

from app.autenticacao import obter_usuario_atual
from app.erros import LimiteExcedido
from app.esquemas.usuario import UsuarioSaida
from app.limitador import (
    CATEGORIA_ASSISTENTE,
    CATEGORIA_GERACAO,
    CATEGORIA_GOOGLE,
    Limitador,
)
from app.mapas.erros import CotaDoGoogleExcedida
from app.mapas.uso import definir_cobranca, restaurar_cobranca
from app.servicos.cota import ORIGEM_DO_ASSISTENTE, ORIGEM_DO_ROTEIRO, contar_geracoes_recentes


def _limitador(pedido: Request) -> Limitador:
    return pedido.app.state.limitador


def _cobrar_google_do(pedido: Request, usuario: UsuarioSaida):
    limite = pedido.app.state.configuracao.viagen_limite_google_chamadas_dia
    limitador = _limitador(pedido)
    identificador = str(usuario.id)

    def cobrar() -> None:
        try:
            limitador.consumir(identificador, CATEGORIA_GOOGLE, limite)
        except LimiteExcedido as erro:
            raise CotaDoGoogleExcedida(erro.espera) from None

    return cobrar


def _soltar(marca) -> None:
    try:
        restaurar_cobranca(marca)
    except ValueError:  # contexto diferente: a marca some junto com o pedido
        pass


async def cota_google(
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> AsyncIterator[None]:
    """100 chamadas reais por dia (padrão) ao Google. Recusa de saída se a cota já acabou."""

    limite = pedido.app.state.configuracao.viagen_limite_google_chamadas_dia
    _limitador(pedido).exigir_folga(str(usuario.id), CATEGORIA_GOOGLE, limite)
    marca = definir_cobranca(_cobrar_google_do(pedido, usuario))
    try:
        yield
    finally:
        _soltar(marca)


async def cota_do_assistente(
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> AsyncIterator[None]:
    """30 turnos por dia (padrão). Soma o que o banco já registra nas últimas 24 h."""

    limites = pedido.app.state.configuracao
    uso = await contar_geracoes_recentes(
        pedido.app.state.fabrica_de_sessoes, usuario.id, ORIGEM_DO_ASSISTENTE
    )
    _limitador(pedido).consumir(
        str(usuario.id),
        CATEGORIA_ASSISTENTE,
        limites.viagen_limite_assistente_turnos_dia,
        ja_usado=uso.total,
        espera_do_banco=uso.espera,
    )
    marca = definir_cobranca(_cobrar_google_do(pedido, usuario))
    try:
        yield
    finally:
        _soltar(marca)


async def cota_da_geracao(
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> AsyncIterator[None]:
    """5 gerações por dia e 1 em andamento por usuário (padrões)."""

    limites = pedido.app.state.configuracao
    limitador = _limitador(pedido)
    with limitador.geracao_em_andamento(str(usuario.id)):
        uso = await contar_geracoes_recentes(
            pedido.app.state.fabrica_de_sessoes, usuario.id, ORIGEM_DO_ROTEIRO
        )
        limitador.consumir(
            str(usuario.id),
            CATEGORIA_GERACAO,
            limites.viagen_limite_geracoes_dia,
            ja_usado=uso.total,
            espera_do_banco=uso.espera,
        )
        marca = definir_cobranca(_cobrar_google_do(pedido, usuario))
        try:
            yield
        finally:
            _soltar(marca)
