"""Cliente oficial da OpenAI. Não conhece viagem, conta nem banco."""

import asyncio
import hashlib
import inspect
import json
import logging
from dataclasses import dataclass
from types import SimpleNamespace

from pydantic import ValidationError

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
    SaidaDeSubstituicao,
    SaidaDoAssistente,
    ler_resposta_de_alteracao,
    ler_resposta_de_geracao,
    ler_resposta_de_substituicao,
    ler_resposta_do_assistente,
)

_registro = logging.getLogger("viagen.ia")
_ENTRADA_DE_VERIFICACAO = "Responda apenas ok."
_LIMITE_DE_SAIDA = 16
LIMITE_DE_SAIDA_DA_GERACAO = 24576
LIMITE_DE_SAIDA_DO_ASSISTENTE = 24576
LIMITE_DE_SAIDA_DA_ALTERACAO = 24576
# Segunda tentativa de locais: poucas vagas (no máximo 8), texto curto por vaga.
LIMITE_DE_SAIDA_DA_SUBSTITUICAO = 6144
PRAZO_MINIMO_DA_SUBSTITUICAO = 60.0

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
class UsoDaSubstituicao:
    """Contagens da segunda tentativa. Os números não são o texto enviado nem a resposta."""

    modelo: str
    saida: SaidaDeSubstituicao
    texto_enviado: int | None
    texto_reusado: int | None
    texto_resposta: int | None


def prazo_da_substituicao(configuracao: Configuracao) -> float:
    """Prazo da 2ª chamada: o configurado, no mínimo 60 s. Também entra na conta do orçamento da geração."""

    return max(float(configuracao.openai_timeout), PRAZO_MINIMO_DA_SUBSTITUICAO)


async def solicitar_substituicao(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
) -> UsoDaSubstituicao:
    """Pede outra sugestão só para as vagas sem lugar confirmado. Não grava e não lê o banco."""

    modelo, saida, enviado, reusado, resposta = await _pedir(
        configuracao,
        instrucoes=instrucoes,
        entrada=entrada,
        formato=SaidaDeSubstituicao,
        ler=ler_resposta_de_substituicao,
        limite=LIMITE_DE_SAIDA_DA_SUBSTITUICAO,
        prazo=prazo_da_substituicao(configuracao),
    )
    return UsoDaSubstituicao(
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
        prazo=prazo_da_geracao(configuracao),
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
    formato: type[SaidaDeGeracao] | type[SaidaDoAssistente] | type[SaidaDeAlteracao] | type[SaidaDeSubstituicao],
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
        resposta = await _chamar(cliente, pedido, formato)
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
    except Exception as erro:
        _registro.warning("leitura da saida falhou tipo=%s", type(erro).__name__)
        raise RespostaDaOpenAIInesperada() from None
    return uso[0] or configuracao.openai_model, saida, uso[1], uso[2], uso[3]


async def _chamar(cliente: object, pedido: dict[str, object], formato: type[object]) -> object:
    """Lê o JSON da resposta. O modelo do SDK instalado não interpreta este envelope."""

    respostas = getattr(cliente, "responses", None)
    bruto = getattr(respostas, "with_raw_response", None)
    if bruto is None or not hasattr(bruto, "create"):
        return await cliente.responses.parse(**pedido)
    # Símbolo privado do SDK: é o que gera o text.format estrito sem o parse do SDK.
    # openai está travado em requirements.txt; tests/test_ia_cliente.py falha cedo se sumir.
    from openai.lib._parsing._responses import type_to_text_format_param

    pedido_cru = dict(pedido)
    pedido_cru.pop("text_format", None)
    pedido_cru["text"] = {"format": type_to_text_format_param(formato)}
    envelope = await bruto.create(**pedido_cru)
    return await _resposta_do_corpo(envelope, formato)


async def _resposta_do_corpo(envelope: object, formato: type[object]) -> object:
    if hasattr(envelope, "json"):
        corpo = envelope.json()
        if inspect.isawaitable(corpo):
            corpo = await corpo
    else:
        texto = envelope.text
        if inspect.isawaitable(texto):
            texto = await texto
        corpo = json.loads(texto)
    if not isinstance(corpo, dict):
        raise RespostaDaOpenAIInesperada()
    texto = _json_do_texto(_texto_da_saida(corpo))
    if not texto:
        _registro.warning("forma da resposta da openai %s", _forma_da_resposta(corpo))
    parsed = None
    if texto:
        try:
            parsed = formato.model_validate_json(texto)
        except ValidationError as erro:
            _registro.warning(
                "conteudo da openai nao coube no contrato locs=%s",
                [
                    {
                        "loc": [str(parte) for parte in item.get("loc", ())],
                        "tipo": item.get("type"),
                    }
                    for item in erro.errors()[:12]
                ],
            )
            parsed = None
        except Exception as erro:
            _registro.warning(
                "conteudo da openai nao coube no contrato tipo=%s",
                type(erro).__name__,
            )
            parsed = None
    return _RespostaRecuperada(corpo, parsed)


def _json_do_texto(texto: str) -> str:
    texto = texto.strip()
    if not texto.startswith("```"):
        return texto
    linhas = texto.splitlines()
    if linhas and linhas[0].startswith("```"):
        linhas = linhas[1:]
    if linhas and linhas[-1].startswith("```"):
        linhas = linhas[:-1]
    return "\n".join(linhas).strip()


def _texto_da_saida(corpo: dict[str, object]) -> str:
    direto = corpo.get("output_text")
    if isinstance(direto, str) and direto.strip():
        return direto
    partes: list[str] = []
    saida = corpo.get("output")
    if not isinstance(saida, list):
        return ""
    for item in saida:
        if not isinstance(item, dict):
            continue
        conteudos = item.get("content")
        if not isinstance(conteudos, list):
            continue
        for conteudo in conteudos:
            if not isinstance(conteudo, dict):
                continue
            for chave in ("text", "output_text", "json"):
                valor = conteudo.get(chave)
                if isinstance(valor, str) and valor.strip():
                    partes.append(valor)
                    break
            else:
                parsed = conteudo.get("parsed")
                if isinstance(parsed, dict):
                    partes.append(json.dumps(parsed))
    return "".join(partes)


def _forma_da_resposta(corpo: dict[str, object]) -> dict[str, object]:
    itens = []
    saida = corpo.get("output")
    if isinstance(saida, list):
        for item in saida[:6]:
            if not isinstance(item, dict):
                continue
            conteudos = item.get("content")
            tipos = []
            if isinstance(conteudos, list):
                for conteudo in conteudos:
                    if isinstance(conteudo, dict):
                        valor = conteudo.get("text")
                        tipos.append(
                            {
                                "tipo": conteudo.get("type"),
                                "texto": type(valor).__name__,
                                "tamanho": len(valor.strip()) if isinstance(valor, str) else None,
                            }
                        )
            itens.append({"tipo": item.get("type"), "conteudos": tipos})
    return {
        "status": corpo.get("status"),
        "chaves": sorted(str(chave) for chave in corpo),
        "output": itens,
        "tem_output_text": isinstance(corpo.get("output_text"), str) and bool(str(corpo.get("output_text")).strip()),
        "tokens_saida": corpo.get("usage", {}).get("output_tokens") if isinstance(corpo.get("usage"), dict) else None,
    }


class _RespostaRecuperada:
    def __init__(self, corpo: dict[str, object], parsed: object) -> None:
        modelo = corpo.get("model")
        self.model = modelo if isinstance(modelo, str) else ""
        self.status = corpo.get("status")
        self.output_parsed = parsed
        detalhes = corpo.get("incomplete_details")
        self.incomplete_details = (
            SimpleNamespace(reason=detalhes.get("reason"))
            if isinstance(detalhes, dict)
            else None
        )
        uso = corpo.get("usage")
        self.usage = _UsoRecuperado(uso) if isinstance(uso, dict) else None


class _UsoRecuperado:
    def __init__(self, uso: dict[str, object]) -> None:
        self.input_tokens = uso.get("input_tokens")
        self.output_tokens = uso.get("output_tokens")
        detalhes = uso.get("input_tokens_details")
        self.input_tokens_details = (
            SimpleNamespace(cached_tokens=detalhes.get("cached_tokens"))
            if isinstance(detalhes, dict)
            else None
        )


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
