"""Cliente oficial da OpenAI. Não conhece viagem, conta nem banco."""

import asyncio
import hashlib
import logging

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
)

from app.configuracao import Configuracao
from app.ia.erros import (
    ChaveDaOpenAIAusente,
    CredenciaisDaOpenAIInvalidas,
    ErroDaOpenAI,
    LimiteDaOpenAIExcedido,
    ModeloDaOpenAIAusente,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIInesperada,
)

_registro = logging.getLogger("viagen.ia")
_ENTRADA_DE_VERIFICACAO = "Responda apenas ok."
_LIMITE_DE_SAIDA = 16

_cliente: AsyncOpenAI | None = None
_marca: tuple[str, float] | None = None


def _resumo(chave: str) -> str:
    return hashlib.sha256(chave.encode()).hexdigest()


def _agendar_fechamento(cliente: AsyncOpenAI) -> None:
    fechar = getattr(cliente, "close", None)
    if not callable(fechar):
        return
    resultado = fechar()
    if not asyncio.iscoroutine(resultado):
        return
    try:
        ciclo = asyncio.get_running_loop()
    except RuntimeError:
        resultado.close()
        return
    ciclo.create_task(resultado)


def esquecer_cliente() -> None:
    """Descarta o cliente guardado. O próximo uso cria outro."""

    global _cliente, _marca
    cliente = _cliente
    _cliente = None
    _marca = None
    if cliente is not None:
        _agendar_fechamento(cliente)


def obter_cliente(configuracao: Configuracao) -> AsyncOpenAI:
    """Devolve o cliente do processo para a mesma chave e o mesmo prazo."""

    global _cliente, _marca
    chave = configuracao.openai_api_key
    if not chave:
        raise ChaveDaOpenAIAusente()
    marca = (_resumo(chave), configuracao.openai_timeout)
    if _cliente is not None and _marca == marca:
        return _cliente
    if _cliente is not None:
        _agendar_fechamento(_cliente)
    _cliente = AsyncOpenAI(
        api_key=chave,
        timeout=configuracao.openai_timeout,
        max_retries=0,
    )
    _marca = marca
    return _cliente


def _classificar(erro: Exception) -> ErroDaOpenAI:
    status = getattr(erro, "status_code", None)
    pedido = getattr(erro, "request_id", None)
    _registro.warning(
        "falha na openai tipo=%s status=%s pedido=%s",
        type(erro).__name__,
        status,
        pedido,
    )
    if isinstance(erro, APITimeoutError):
        return PrazoDaOpenAIEsgotado()
    if isinstance(erro, (AuthenticationError, PermissionDeniedError)):
        return CredenciaisDaOpenAIInvalidas()
    if isinstance(erro, RateLimitError):
        return LimiteDaOpenAIExcedido()
    if isinstance(erro, (APIConnectionError, InternalServerError)):
        return OpenAIIndisponivel()
    return RespostaDaOpenAIInesperada()


async def verificar_comunicacao(configuracao: Configuracao) -> str:
    """Pede um texto curto ao modelo configurado. Não grava viagem nem conversa."""

    if not configuracao.openai_api_key:
        raise ChaveDaOpenAIAusente()
    if not configuracao.openai_model:
        raise ModeloDaOpenAIAusente()
    cliente = obter_cliente(configuracao)
    try:
        resposta = await cliente.responses.create(
            model=configuracao.openai_model,
            input=_ENTRADA_DE_VERIFICACAO,
            store=False,
            max_output_tokens=_LIMITE_DE_SAIDA,
        )
    except ErroDaOpenAI:
        raise
    except Exception as erro:
        raise _classificar(erro) from None
    texto = getattr(resposta, "output_text", None)
    if not isinstance(texto, str) or not texto.strip():
        _registro.warning("resposta vazia da openai")
        raise RespostaDaOpenAIInesperada()
    return texto.strip()
