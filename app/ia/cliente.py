"""Cliente oficial da OpenAI. Não conhece viagem, conta nem banco."""

import asyncio
import hashlib
import logging
from dataclasses import dataclass

from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
)

from app.configuracao import Configuracao, prazo_da_geracao
from app.ia.erros import (
    ChaveDaOpenAIAusente,
    CredenciaisDaOpenAIInvalidas,
    ErroDaOpenAI,
    LimiteDaOpenAIExcedido,
    ModeloDaOpenAIAusente,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIIncompleta,
    RespostaDaOpenAIInesperada,
)
from app.ia.prompts.saida import (
    RespostaEstruturadaInvalida,
    SaidaDeAlteracao,
    SaidaDeGeracao,
    SaidaDoAssistente,
    ler_resposta_de_alteracao,
    ler_resposta_de_geracao,
    ler_resposta_do_assistente,
)

_registro = logging.getLogger("viagen.ia")
_ENTRADA_DE_VERIFICACAO = "Responda apenas ok."
_LIMITE_DE_SAIDA = 16
LIMITE_DE_SAIDA_DA_GERACAO = 24576
LIMITE_DE_SAIDA_DO_ASSISTENTE = 2048
LIMITE_DE_SAIDA_DA_ALTERACAO = 8192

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


@dataclass(frozen=True)
class UsoDaGeracao:
    """Contagens da chamada. Os números não são o texto enviado nem a resposta."""

    modelo: str
    saida: SaidaDeGeracao
    texto_enviado: int | None
    texto_reusado: int | None
    texto_resposta: int | None


async def solicitar_geracao(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
) -> UsoDaGeracao:
    """Pede um candidato no schema da geração. Não grava e não lê o banco."""

    modelo, saida, enviado, reusado, resposta = await _pedir(
        configuracao,
        instrucoes=instrucoes,
        entrada=entrada,
        formato=SaidaDeGeracao,
        ler=ler_resposta_de_geracao,
        limite=LIMITE_DE_SAIDA_DA_GERACAO,
        prazo=prazo_da_geracao(configuracao),
    )
    return UsoDaGeracao(
        modelo=modelo,
        saida=saida,
        texto_enviado=enviado,
        texto_reusado=reusado,
        texto_resposta=resposta,
    )


@dataclass(frozen=True)
class UsoDoAssistente:
    """Contagens do turno. Os números não são o texto enviado nem a resposta."""

    modelo: str
    saida: SaidaDoAssistente
    texto_enviado: int | None
    texto_reusado: int | None
    texto_resposta: int | None


@dataclass(frozen=True)
class UsoDaAlteracao:
    """Contagens da interpretação. Os números não são o texto enviado nem a resposta."""

    modelo: str
    saida: SaidaDeAlteracao
    texto_enviado: int | None
    texto_reusado: int | None
    texto_resposta: int | None


async def solicitar_alteracao(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
) -> UsoDaAlteracao:
    """Pede a leitura de uma alteração. Não grava, não lê o banco e não executa a operação."""

    modelo, saida, enviado, reusado, resposta = await _pedir(
        configuracao,
        instrucoes=instrucoes,
        entrada=entrada,
        formato=SaidaDeAlteracao,
        ler=ler_resposta_de_alteracao,
        limite=LIMITE_DE_SAIDA_DA_ALTERACAO,
    )
    return UsoDaAlteracao(
        modelo=modelo,
        saida=saida,
        texto_enviado=enviado,
        texto_reusado=reusado,
        texto_resposta=resposta,
    )


async def solicitar_assistente(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
) -> UsoDoAssistente:
    """Pede a resposta do turno. Não grava, não lê o banco e não altera roteiro."""

    modelo, saida, enviado, reusado, resposta = await _pedir(
        configuracao,
        instrucoes=instrucoes,
        entrada=entrada,
        formato=SaidaDoAssistente,
        ler=ler_resposta_do_assistente,
        limite=LIMITE_DE_SAIDA_DO_ASSISTENTE,
    )
    return UsoDoAssistente(
        modelo=modelo,
        saida=saida,
        texto_enviado=enviado,
        texto_reusado=reusado,
        texto_resposta=resposta,
    )


async def _pedir(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
    formato: type[SaidaDeGeracao] | type[SaidaDoAssistente] | type[SaidaDeAlteracao],
    ler,
    limite: int,
    prazo: float | None = None,
):
    if not configuracao.openai_api_key:
        raise ChaveDaOpenAIAusente()
    if not configuracao.openai_model:
        raise ModeloDaOpenAIAusente()
    cliente = obter_cliente(configuracao)
    try:
        pedido: dict[str, object] = {
            "model": configuracao.openai_model,
            "instructions": instrucoes,
            "input": entrada,
            "text_format": formato,
            "store": False,
            "max_output_tokens": limite,
        }
        if prazo is not None:
            pedido["timeout"] = prazo
        resposta = await cliente.responses.parse(**pedido)
    except ErroDaOpenAI:
        raise
    except Exception as erro:
        raise _classificar(erro) from None
    uso = _uso(resposta)
    if getattr(resposta, "status", None) not in (None, "completed"):
        detalhes = getattr(getattr(resposta, "incomplete_details", None), "reason", None)
        _registro.warning(
            "resposta incompleta status=%s motivo=%s tokens_saida=%s",
            getattr(resposta, "status", None),
            detalhes,
            uso[3],
        )
        incompleta = RespostaDaOpenAIIncompleta()
        incompleta.modelo = uso[0]
        incompleta.texto_enviado = uso[1]
        incompleta.texto_reusado = uso[2]
        incompleta.texto_resposta = uso[3]
        raise incompleta
    parsed = getattr(resposta, "output_parsed", None)
    if isinstance(parsed, formato):
        saida = parsed
    else:
        try:
            saida = formato.model_validate(parsed)
        except Exception:
            _registro.warning("objeto da openai ausente")
            raise RespostaDaOpenAIInesperada() from None
    try:
        ler(saida.model_dump_json())
    except RespostaEstruturadaInvalida:
        raise
    except Exception:
        raise RespostaDaOpenAIInesperada() from None
    return uso[0] or configuracao.openai_model, saida, uso[1], uso[2], uso[3]


def _uso(resposta: object) -> tuple[str, int | None, int | None, int | None]:
    modelo = getattr(resposta, "model", None)
    nome = modelo if isinstance(modelo, str) and modelo.strip() else ""
    usage = getattr(resposta, "usage", None)
    if usage is None:
        return nome, None, None, None
    detalhes = getattr(usage, "input_tokens_details", None)
    reusado = getattr(detalhes, "cached_tokens", None) if detalhes is not None else None
    return (
        nome,
        _inteiro(getattr(usage, "input_tokens", None)),
        _inteiro(reusado),
        _inteiro(getattr(usage, "output_tokens", None)),
    )


def _inteiro(valor: object) -> int | None:
    if isinstance(valor, bool) or not isinstance(valor, int):
        return None
    if valor < 0:
        return None
    return valor
