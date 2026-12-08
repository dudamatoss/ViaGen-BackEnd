"""Cliente oficial da OpenAI. Não conhece viagem, conta nem banco."""

import asyncio
import hashlib
import time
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
    SaidaDoTurno,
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
# O JSON da resposta é curto, mas em modelos de raciocínio os tokens de raciocínio contam no teto: valor menor
# que isto corta a resposta ("incompleta"). Era 16384; o pior caso (4 rodadas) custava demais.
LIMITE_DE_SAIDA_DO_TURNO = 6144
# Prazo total do turno (todas as rodadas). Estourado, a rodada seguinte é a final, sem ferramenta.
PRAZO_TOTAL_DO_TURNO = 90.0
# Chamadas ao modelo por turno: a primeira, até duas depois de ferramentas e a última, que não admite ferramenta.
MAXIMO_DE_RODADAS_DO_TURNO = 4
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


@dataclass(frozen=True)
class UsoDoTurno:
    """Turno com ferramentas. Os tokens são a soma de todas as rodadas; nenhum é texto enviado ou recebido."""

    modelo: str
    saida: SaidaDoTurno
    texto_enviado: int | None
    texto_reusado: int | None
    texto_resposta: int | None
    rodadas: int
    ferramentas: tuple[str, ...]


def _soma(atual: int | None, novo: int | None) -> int | None:
    if novo is None:
        return atual
    return novo + (atual or 0)


def _ferramentas_da_resposta(resposta: object) -> list[object]:
    """Pedidos de ferramenta de uma resposta: do envelope recuperado ou do objeto do SDK (testes)."""

    recuperadas = getattr(resposta, "chamadas_de_ferramenta", None)
    if isinstance(recuperadas, list):
        return recuperadas
    itens = getattr(resposta, "output", None) or []
    return [item for item in itens if getattr(item, "type", None) == "function_call"]


def _itens_para_reenviar(resposta: object, chamadas: list[object]) -> list[dict[str, object]]:
    """Itens de `output` a devolver ao modelo na rodada seguinte (documentação da Responses API, `store=false`).

    Modelo de raciocínio exige TODOS os itens de saída de volta, na ordem: o raciocínio (cifrado) e a chamada
    de ferramenta com o seu `id`, antes do `function_call_output`. No envelope cru eles já vêm como `dict`.
    Com o objeto do SDK, cada item é serializado; sem isso, cai no mínimo (a chamada, sem `id`).
    """

    recuperados = getattr(resposta, "itens_de_saida", None)
    if isinstance(recuperados, list) and recuperados:
        return [dict(item) for item in recuperados]
    itens: list[dict[str, object]] = []
    for item in getattr(resposta, "output", None) or []:
        if hasattr(item, "model_dump"):
            itens.append(item.model_dump(exclude_none=True))
    if itens:
        return itens
    return [
        {
            "type": "function_call",
            "call_id": str(getattr(chamada, "call_id", "")),
            "name": str(getattr(chamada, "name", "")),
            "arguments": getattr(chamada, "arguments", "{}") if isinstance(getattr(chamada, "arguments", "{}"), str) else "{}",
        }
        for chamada in chamadas
    ]


async def solicitar_turno(
    configuracao: Configuracao,
    *,
    instrucoes: str,
    entrada: list[dict[str, str]],
    ferramentas: list[dict[str, object]],
    executar,
    maximo_de_rodadas: int = MAXIMO_DE_RODADAS_DO_TURNO,
    prazo_total: float = PRAZO_TOTAL_DO_TURNO,
    relogio=time.monotonic,
    revisar=None,
    garantir_busca=None,
) -> UsoDoTurno:
    """Um turno do assistente: o modelo pede ferramentas, o backend as executa e devolve a observação.

    Não grava, não lê o banco e não altera roteiro. `executar(nome, argumentos)` é o executor do servidor
    (valida argumentos, aplica tetos e devolve a observação em JSON). Na última rodada a ferramenta é
    proibida (`tool_choice="none"`), então o turno sempre termina em resposta final ou em erro.
    """

    if not configuracao.openai_api_key:
        raise ChaveDaOpenAIAusente()
    if not configuracao.openai_model:
        raise ModeloDaOpenAIAusente()
    cliente = obter_cliente(configuracao)
    itens: list[dict[str, object]] = [dict(item) for item in entrada]
    total_entrada = total_reusado = total_saida = None
    usadas: list[str] = []
    inicio = relogio()
    forcar: str | None = None
    revisou = garantiu = False
    rodada, limite = 0, maximo_de_rodadas
    while rodada < limite:
        rodada += 1
        restante = prazo_total - (relogio() - inicio)
        # Prazo do turno esgotado: esta é a rodada final (sem ferramenta), com o tempo que sobrou (mínimo 10 s).
        # (Folga de 20 s: uma rodada de ferramentas pode incluir buscas no Google, que também gastam o prazo.)
        ultima = rodada == limite or (rodada > 1 and restante <= 20.0)
        pedido: dict[str, object] = {
            "model": configuracao.openai_model,
            "instructions": instrucoes,
            "input": itens,
            "text_format": SaidaDoTurno,
            "store": False,
            "max_output_tokens": LIMITE_DE_SAIDA_DO_TURNO,
            "tools": ferramentas,
            "tool_choice": "none" if ultima else ({"type": "function", "name": forcar} if forcar else "auto"),
            "parallel_tool_calls": False,
            "timeout": max(10.0, min(float(configuracao.openai_timeout) * 2, restante if restante > 0 else 10.0)),
        }
        if configuracao.openai_raciocinio_cifrado:
            pedido["include"] = ["reasoning.encrypted_content"]
        try:
            resposta = await _chamar(cliente, pedido, SaidaDoTurno)
        except ErroDaOpenAI:
            raise
        except Exception as erro:
            raise _classificar(erro) from None
        modelo, enviado, reusado, saiu = _uso(resposta)
        total_entrada, total_reusado, total_saida = (
            _soma(total_entrada, enviado),
            _soma(total_reusado, reusado),
            _soma(total_saida, saiu),
        )
        _registro.info(
            "openai tokens formato=SaidaDoTurno rodada=%s modelo=%s entrada=%s reusado=%s saida=%s",
            rodada,
            modelo or configuracao.openai_model,
            enviado,
            reusado,
            saiu,
        )
        if getattr(resposta, "status", None) not in (None, "completed"):
            incompleta = RespostaDaOpenAIIncompleta()
            incompleta.modelo = modelo
            incompleta.texto_enviado, incompleta.texto_reusado, incompleta.texto_resposta = (
                total_entrada, total_reusado, total_saida,
            )
            raise incompleta
        forcar = None
        pedidos = [] if ultima else _ferramentas_da_resposta(resposta)
        if not pedidos:
            parsed = getattr(resposta, "output_parsed", None)
            try:
                saida = parsed if isinstance(parsed, SaidaDoTurno) else SaidaDoTurno.model_validate(parsed)
            except Exception:
                _registro.warning("resposta do turno ausente ou fora do contrato")
                raise RespostaDaOpenAIInesperada() from None
            correcao = None
            if revisar is not None and not revisou and rodada <= maximo_de_rodadas - 2 and restante > 40.0:
                # Rodada extra (uma vez): a resposta afirmou algo que só a ferramenta pode fazer. O pedido de
                # correção vem do servidor; a ferramenta é forçada; depois há ainda uma rodada final.
                correcao = revisar(saida)
                revisou = correcao is not None
            if correcao is None and garantir_busca is not None and not garantiu and not ultima and restante > 40.0:
                # T20: pergunta de preço sem pesquisa. Abre espaço para a rodada da ferramenta e a resposta final.
                correcao = garantir_busca(saida)
                if correcao is not None:
                    garantiu = True
                    limite = max(limite, rodada + 2)
            if correcao is not None:
                mensagem, ferramenta = correcao
                _registro.info("rodada extra forcando a ferramenta %s", ferramenta)
                # O aviso do servidor não entra como fala da pessoa: vem como mensagem de desenvolvedor, depois
                # da resposta que o motivou (para o modelo ver o que ele mesmo disse).
                itens.append({"role": "assistant", "content": saida.texto})
                itens.append({"role": "developer", "content": mensagem})
                forcar = ferramenta
                continue
            return UsoDoTurno(
                modelo=modelo or configuracao.openai_model,
                saida=saida,
                texto_enviado=total_entrada,
                texto_reusado=total_reusado,
                texto_resposta=total_saida,
                rodadas=rodada,
                ferramentas=tuple(usadas),
            )
        saidas: list[dict[str, object]] = []
        for chamada in pedidos:
            nome = str(getattr(chamada, "name", ""))
            identificador = str(getattr(chamada, "call_id", ""))
            argumentos = getattr(chamada, "arguments", "{}")
            argumentos = argumentos if isinstance(argumentos, str) else "{}"
            usadas.append(nome)
            observacao = await executar(nome, argumentos)
            saidas.append({"type": "function_call_output", "call_id": identificador, "output": observacao})
        itens.extend(_itens_para_reenviar(resposta, pedidos))
        itens.extend(saidas)
    raise RespostaDaOpenAIInesperada()  # inalcançável: a última rodada não admite ferramenta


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
    # Tokens por chamada no log (sem texto, sem identificador). O mesmo dado vai a `chamadas_ia`
    # (texto_enviado_para_ia, texto_reusado, texto_resposta). Custo em dólar não é calculado: não há
    # tabela de preços confiável no projeto, e `custo_dolar` fica nulo.
    _registro.info(
        "openai tokens formato=%s modelo=%s entrada=%s reusado=%s saida=%s",
        formato.__name__,
        uso[0] or configuracao.openai_model,
        uso[1],
        uso[2],
        uso[3],
    )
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


async def corpo_do_envelope(envelope: object) -> object:
    """JSON de um `with_raw_response`. O envelope do SDK instalado (`LegacyAPIResponse`) NÃO tem `.json()`: só `.text`."""

    if hasattr(envelope, "json"):
        corpo = envelope.json()
        return await corpo if inspect.isawaitable(corpo) else corpo
    texto = envelope.text
    if inspect.isawaitable(texto):
        texto = await texto
    return json.loads(texto)


async def _resposta_do_corpo(envelope: object, formato: type[object]) -> object:
    corpo = await corpo_do_envelope(envelope)
    if not isinstance(corpo, dict):
        raise RespostaDaOpenAIInesperada()
    chamadas = _chamadas_de_ferramenta(corpo)
    if chamadas:
        return _RespostaRecuperada(corpo, None, chamadas, _itens_de_saida(corpo))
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


def _itens_de_saida(corpo: dict[str, object]) -> list[dict[str, object]]:
    """TODOS os itens de `output`, na ordem (raciocínio, chamadas de ferramenta, mensagens)."""

    saida = corpo.get("output")
    return [item for item in saida if isinstance(item, dict)] if isinstance(saida, list) else []


def _chamadas_de_ferramenta(corpo: dict[str, object]) -> list[SimpleNamespace]:
    saida = corpo.get("output")
    if not isinstance(saida, list):
        return []
    chamadas = []
    for item in saida:
        if isinstance(item, dict) and item.get("type") == "function_call":
            nome, argumentos, identificador = item.get("name"), item.get("arguments"), item.get("call_id")
            if isinstance(nome, str) and isinstance(identificador, str):
                chamadas.append(
                    SimpleNamespace(
                        name=nome,
                        arguments=argumentos if isinstance(argumentos, str) else "{}",
                        call_id=identificador,
                    )
                )
    return chamadas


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
    def __init__(
        self,
        corpo: dict[str, object],
        parsed: object,
        chamadas_de_ferramenta: list[SimpleNamespace] | None = None,
        itens_de_saida: list[dict[str, object]] | None = None,
    ) -> None:
        self.chamadas_de_ferramenta = chamadas_de_ferramenta or []
        self.itens_de_saida = itens_de_saida or []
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
