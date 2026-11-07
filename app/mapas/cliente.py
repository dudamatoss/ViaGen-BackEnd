"""Cliente HTTP do Google Maps Platform. Não pesquisa lugar nem calcula rota."""

import asyncio
import hashlib
import logging

import httpx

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
    """Traduz uma falha de transporte. O retorno não repete a chave nem o corpo."""

    if isinstance(erro, httpx.TimeoutException):
        falha: ErroDoGoogleMaps = PrazoDoGoogleMapsEsgotado()
    elif isinstance(erro, httpx.HTTPStatusError):
        falha = classificar_status(erro.response.status_code)
    elif isinstance(erro, httpx.HTTPError):
        falha = GoogleMapsIndisponivel()
    else:
        falha = GoogleMapsIndisponivel()
    _registro.warning("mapas codigo=%s", type(falha).__name__)
    return falha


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
