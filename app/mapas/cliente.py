"""Cliente HTTP do Google Maps Platform. Não pesquisa lugar nem calcula rota."""

import asyncio
import hashlib
import logging

import httpx

from app.mapas.uso import cobrar_chamada_ao_google, e_consulta_interna

from app.configuracao import Configuracao
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
    GoogleMapsIndisponivel,
    LimiteDoGoogleMapsExcedido,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)

_registro = logging.getLogger("viagen.mapas")
_cliente: httpx.AsyncClient | None = None
_marca: tuple[str, float] | None = None


async def _contar_chamada(_requisicao: httpx.Request) -> None:
    """Gancho de cada requisição ao Google: gasta a cota do usuário atual (R2 do Lote D).

    Consulta interna (contexto da cidade, autocomplete da resolução de lugares), feita dentro de
    `consulta_interna()`, não gasta a cota da pessoa (U2, Tarefa 13).
    """

    if e_consulta_interna():
        return
    cobrar_chamada_ao_google()


def _resumo(chave: str) -> str:
    return hashlib.sha256(chave.encode()).hexdigest()


def obter_cliente(configuracao: Configuracao) -> httpx.AsyncClient:
    """Devolve o cliente do processo. Não abre conexão e não chama o Google."""

    global _cliente, _marca
    chave = configuracao.google_maps_api_key
    if not chave:
        raise ChaveDoGoogleMapsAusente()
    marca = (_resumo(chave), configuracao.google_maps_timeout)
    if _cliente is not None and _marca == marca:
        return _cliente
    anterior = _cliente
    _cliente = httpx.AsyncClient(
        timeout=httpx.Timeout(configuracao.google_maps_timeout),
        headers={"X-Goog-Api-Key": chave},
        event_hooks={"request": [_contar_chamada]},
    )
    _marca = marca
    if anterior is not None:
        _agendar_fechamento(anterior)
    return _cliente


async def encerrar_cliente() -> None:
    """Fecha o cliente guardado. O próximo uso cria outro."""

    global _cliente, _marca
    cliente = _cliente
    _cliente = None
    _marca = None
    if cliente is not None:
        await cliente.aclose()


def classificar_falha(erro: BaseException) -> ErroDoGoogleMaps:
    """Traduz uma falha de transporte. O retorno não repete a chave nem o corpo.

    Um `ErroDoGoogleMaps` que já nasceu aqui dentro (como `CotaDoGoogleExcedida`, levantada pelo
    gancho de contagem) volta como está: reclassificá-lo o transformaria em "Google
    indisponível" e esconderia o 429 `limite_excedido` (B1 da rodada 3).
    """

    if isinstance(erro, ErroDoGoogleMaps):
        return erro
    if isinstance(erro, httpx.TimeoutException):
        falha: ErroDoGoogleMaps = PrazoDoGoogleMapsEsgotado()
    elif isinstance(erro, httpx.HTTPStatusError):
        falha = classificar_status(erro.response.status_code)
        status_do_google, mensagem_do_google = _motivo_do_google(erro.response)
        # T14-44: o `status` do Google é uma enumeração (INVALID_ARGUMENT...); a `message` é texto livre que pode
        # repetir o que foi pedido. Ela só sai em DEBUG.
        _registro.warning("mapas http status=%s motivo=%s", erro.response.status_code, status_do_google)
        _registro.debug("mapas http mensagem=%s", mensagem_do_google)
    elif isinstance(erro, httpx.HTTPError):
        falha = GoogleMapsIndisponivel()
    else:
        falha = GoogleMapsIndisponivel()
    _registro.warning("mapas codigo=%s", type(falha).__name__)
    return falha


def _motivo_do_google(resposta: httpx.Response) -> tuple[str, str]:
    """(`status`, `message`) do corpo de erro do Google (sem a chave), curtos. Falha ao ler = vazios."""

    try:
        corpo = resposta.json().get("error", {})
        return str(corpo.get("status", ""))[:40], str(corpo.get("message", ""))[:160].replace("\n", " ")
    except Exception:  # noqa: BLE001 - só diagnóstico
        return "", ""


def classificar_status(status: int) -> ErroDoGoogleMaps:
    """Traduz o status HTTP. O número não entra na mensagem."""

    if status in (401, 403):
        return CredenciaisDoGoogleMapsRecusadas()
    if status == 429:
        return LimiteDoGoogleMapsExcedido()
    if status >= 500:
        return GoogleMapsIndisponivel()
    return RespostaDoGoogleMapsInesperada()


def _agendar_fechamento(cliente: httpx.AsyncClient) -> None:
    fechar = cliente.aclose()
    try:
        ciclo = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(fechar)
        return
    ciclo.create_task(fechar)
