"""Dependências de cota e de limite de uso das rotas que custam dinheiro (AUD-02).

Cada uma exige o token (`obter_usuario_atual`) e usa o `Limitador` da aplicação.
Passou do limite: `LimiteExcedido`, que vira 429 `limite_excedido` com `Retry-After`.

Google (R2 do Lote D): a cota conta **chamadas reais** ao Google, não requisições à API. A
dependência guarda em `app/mapas/uso.py` uma função que o cliente de mapas chama antes de
cada requisição ao Google (pesquisa, rota, matriz, identificação de parada, consulta do
assistente, execução de confirmação), então uma otimização que faz 8 chamadas gasta 8.
`cota_google` ainda recusa de saída com 429 quando a cota já acabou; a confirmação de uma alteração usa
`cota_google_so_medindo`, que só mede (a execução trata a cota esgotada sem falhar, T14-04).
"""

from collections.abc import AsyncIterator

from fastapi import Depends, Request

from app.autenticacao import obter_usuario_atual
from app.erros import LimiteExcedido
from app.esquemas.usuario import UsuarioSaida
from app.limitador import (
    CATEGORIA_ASSISTENTE,
    CATEGORIA_BUSCA_WEB,
    CATEGORIA_GERACAO,
    CATEGORIA_GOOGLE,
    CATEGORIA_GOOGLE_GERACAO,
    Limitador,
)
from app.ia.busca_web import definir_cobranca_da_busca, restaurar_cobranca_da_busca
from app.mapas.erros import CotaDoGoogleExcedida
from app.mapas.uso import (
    definir_cobranca,
    definir_cobranca_da_geracao,
    restaurar_cobranca,
    restaurar_cobranca_da_geracao,
)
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


def _cobrar_google_da_geracao_do(pedido: Request, usuario: UsuarioSaida):
    """T18 (M3): teto DIÁRIO do tráfego do Google feito pela geração (categoria própria, padrão 1500).

    Só é usado depois que a geração define o seu orçamento por parada (`mapas/uso.py`). A cota diária de 100 da pessoa
    não é gasta por esse tráfego; `geracoes_dia` continua sendo o freio de abuso da geração em si."""

    limite = pedido.app.state.configuracao.viagen_limite_google_geracao_dia
    limitador = _limitador(pedido)
    identificador = str(usuario.id)

    def cobrar() -> None:
        try:
            limitador.consumir(identificador, CATEGORIA_GOOGLE_GERACAO, limite)
        except LimiteExcedido as erro:
            raise CotaDoGoogleExcedida(erro.espera) from None

    return cobrar


def _cobrar_busca_web_do(pedido: Request, usuario: UsuarioSaida):
    """Gasta um uso da cota diária de busca na web (só quando a busca de fato roda, nunca por turno)."""

    limite = pedido.app.state.configuracao.viagen_limite_busca_web_dia
    limitador = _limitador(pedido)
    identificador = str(usuario.id)

    def cobrar() -> None:
        limitador.consumir(identificador, CATEGORIA_BUSCA_WEB, limite)

    cobrar.ha_folga = lambda: limitador.usos(identificador, CATEGORIA_BUSCA_WEB) < limite  # type: ignore[attr-defined]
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


async def cota_google_so_medindo(
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> AsyncIterator[None]:
    """Mede as chamadas reais ao Google, **sem** recusar de saída (T14-04).

    Para a confirmação de uma alteração do assistente: a execução já trata a cota esgotada sem falhar
    (grava a alteração e deixa a identificação pendente, `_MOTIVO_COTA`), então uma mudança que nem
    precisa do Google (um horário) não pode levar 429 só porque a geração gastou a cota do dia.
    """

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
    marca_web = definir_cobranca_da_busca(_cobrar_busca_web_do(pedido, usuario))
    try:
        yield
    finally:
        _soltar(marca)
        try:
            restaurar_cobranca_da_busca(marca_web)
        except ValueError:
            pass


async def _e_retomada(pedido: Request) -> bool:
    """O corpo opcional do POST de geração traz `retomar_pendencias: true`? Leitura sem consumir o corpo."""

    try:
        corpo = await pedido.json()
    except Exception:  # noqa: BLE001 - sem corpo ou corpo inválido: é geração do zero (a rota valida o corpo depois)
        return False
    return isinstance(corpo, dict) and corpo.get("retomar_pendencias") is True


async def cota_da_geracao(
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> AsyncIterator[None]:
    """5 gerações por dia e 1 em andamento por usuário (padrões)."""

    limites = pedido.app.state.configuracao
    limitador = _limitador(pedido)
    retomada = await _e_retomada(pedido)
    with limitador.geracao_em_andamento(str(usuario.id)):
        if not retomada:
            # T18: a retomada de um rascunho bloqueado não gasta `geracoes_dia` (tem teto próprio, por rascunho).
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
        marca_da_geracao = definir_cobranca_da_geracao(_cobrar_google_da_geracao_do(pedido, usuario))
        try:
            yield
        finally:
            _soltar(marca)
            try:
                restaurar_cobranca_da_geracao(marca_da_geracao)
            except ValueError:
                pass
