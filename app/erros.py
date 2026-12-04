"""Respostas de erro da API. O corpo não devolve senha, SQL nem valor recebido."""

import logging
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from fastapi.exceptions import HTTPException as HTTPExceptionDaApi
from starlette.exceptions import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.banco import ConexaoIndisponivel
from app.ia.erros import ErroDaOpenAI
from app.seguranca import registrar_evento
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
    GoogleMapsIndisponivel,
    CotaDoGoogleExcedida,
    LimiteDoGoogleMapsExcedido,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
    RotaDoGoogleNaoEncontrada,
)

MENSAGEM_ERRO_INTERNO = "Erro interno."
MENSAGEM_DADOS_INVALIDOS = "Os dados enviados não são válidos."
MENSAGEM_NAO_ENCONTRADO = "Recurso não encontrado."
MENSAGEM_CONFLITO = "Os dados conflitam com uma regra já gravada."
MENSAGEM_DEPENDENCIA = "Um serviço necessário está indisponível."
MENSAGEM_NAO_AUTENTICADO = "Autenticação necessária."
MENSAGEM_CREDENCIAIS_INVALIDAS = "Credenciais inválidas."
MENSAGEM_LIMITE_EXCEDIDO = "Limite de uso excedido. Tente novamente mais tarde."
MENSAGEM_CORPO_GRANDE = "O corpo da requisição é grande demais."
MENSAGEM_LIMITE_DE_NEGOCIO = "O pedido passa de um limite permitido."

_registro = logging.getLogger("viagen.erros")

_MENSAGENS_DE_TIPO = {
    "missing": "campo obrigatório",
    "string_too_short": "tamanho inválido",
    "string_too_long": "tamanho inválido",
    "too_short": "tamanho inválido",
    "too_long": "tamanho inválido",
    "greater_than_equal": "valor fora do limite",
    "greater_than": "valor fora do limite",
    "less_than_equal": "valor fora do limite",
    "less_than": "valor fora do limite",
    "literal_error": "valor não permitido",
    "enum": "valor não permitido",
    "extra_forbidden": "campo não reconhecido",
    "int_parsing": "tipo inválido",
    "int_type": "tipo inválido",
    "float_parsing": "tipo inválido",
    "float_type": "tipo inválido",
    "string_type": "tipo inválido",
    "bool_parsing": "tipo inválido",
    "bool_type": "tipo inválido",
    "list_type": "tipo inválido",
    "dict_type": "tipo inválido",
    "date_parsing": "formato inválido",
    "date_from_datetime_parsing": "formato inválido",
    "date_from_datetime_inexact": "formato inválido",
    "date_type": "tipo inválido",
    "time_parsing": "formato inválido",
    "time_type": "tipo inválido",
    "datetime_parsing": "formato inválido",
    "datetime_from_date_parsing": "formato inválido",
    "datetime_type": "tipo inválido",
    "timezone_aware": "valor inválido",
    "timezone_naive": "valor inválido",
    "uuid_parsing": "formato inválido",
    "uuid_type": "tipo inválido",
    "decimal_parsing": "formato inválido",
    "decimal_type": "tipo inválido",
    "decimal_max_places": "valor fora do limite",
    "decimal_max_digits": "valor fora do limite",
    "decimal_whole_digits": "valor fora do limite",
    "value_error": "valor inválido",
    "caractere_nulo": "caractere inválido",
    "senha_fraca": "senha muito comum ou previsível",
    "aceite_obrigatorio": "valor inválido",
    "data_fora_da_faixa": "data fora da faixa permitida",
    "url_invalida": "endereço inválido",
}


class RecursoNaoEncontrado(Exception):
    """Um recurso pedido não existe. A mensagem precisa ser segura para a resposta."""

    def __init__(self, mensagem: str = MENSAGEM_NAO_ENCONTRADO) -> None:
        super().__init__(mensagem)


class CoordenadasAusentes(Exception):
    """As paradas não têm o par de coordenadas exigido pelo cálculo."""

    def __init__(self, mensagem: str = "As paradas do cálculo não têm coordenadas.") -> None:
        super().__init__(mensagem)


class CalculoDeRotaRecusado(Exception):
    """O pedido não pode ir ao Google. A mensagem é fixa e segura."""

    def __init__(self, mensagem: str) -> None:
        super().__init__(mensagem)


class AcaoIndisponivel(CoordenadasAusentes, CalculoDeRotaRecusado):
    """A ação de deslocamento não é possível com a localização que o dia tem. Sai antes de qualquer chamada paga.

    É também `CoordenadasAusentes` e `CalculoDeRotaRecusado` (compatibilidade de quem já tratava esses erros).
    `motivo` é o código estável da disponibilidade; `paradas_sem_localizacao` lista o que falta confirmar.
    """

    def __init__(
        self,
        mensagem: str,
        motivo: str,
        paradas_sem_localizacao: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(mensagem)
        self.motivo = motivo
        self.paradas_sem_localizacao = paradas_sem_localizacao or []


class Conflito(Exception):
    """A operação esbarra numa regra já gravada. A mensagem não leva o valor recebido."""

    def __init__(self, mensagem: str = MENSAGEM_CONFLITO) -> None:
        super().__init__(mensagem)


class LimiteExcedido(Exception):
    """Limite de uso ou de tentativas (429). `espera` vira o `Retry-After`, em segundos."""

    def __init__(self, mensagem: str = MENSAGEM_LIMITE_EXCEDIDO, espera: int | None = None) -> None:
        super().__init__(mensagem)
        self.espera = espera


class ConflitoComCodigo(Exception):
    """409 com código próprio (T18): `geracao_incompleta`, `nada_a_retomar`, `ponto_obrigatorio`. A mensagem é fixa e segura."""

    def __init__(self, codigo: str, mensagem: str, extras: dict[str, Any] | None = None) -> None:
        super().__init__(mensagem)
        self.codigo = codigo
        self.extras = extras or {}


class RetomadasEsgotadas(LimiteExcedido):
    """429 `retomadas_esgotadas` (T18, M9): a pessoa já retomou este rascunho o máximo de vezes em 24 h."""


class LimiteDeNegocio(Exception):
    """O pedido passa de um limite de negócio (422), como o teto de destinos de uma viagem."""

    def __init__(self, mensagem: str = MENSAGEM_LIMITE_DE_NEGOCIO) -> None:
        super().__init__(mensagem)


class ExecucaoRecusada(Exception):
    """A confirmação não pode alterar o roteiro. A mensagem é fixa e segura."""

    def __init__(self, mensagem: str, motivo: str | None = None) -> None:
        super().__init__(mensagem)
        self.motivo = motivo


class NaoAutenticado(Exception):
    """O token não identifica a conta. A resposta não leva o token nem a senha."""

    def __init__(self, mensagem: str = MENSAGEM_NAO_AUTENTICADO) -> None:
        super().__init__(mensagem)


class CredenciaisInvalidas(Exception):
    """E-mail ou senha não conferem. A resposta não diz qual dos dois falhou."""

    def __init__(self, mensagem: str = MENSAGEM_CREDENCIAIS_INVALIDAS) -> None:
        super().__init__(mensagem)


class DadosInvalidos(Exception):
    """Dado recusado pelo serviço (422 `dados_invalidos`), com o campo e uma mensagem fixa e segura.

    Para regras que só se conferem com a conta na mão (senha nova fraca, senha atual ausente,
    versão dos termos desatualizada). Nunca leva o valor recebido.
    """

    def __init__(self, campo: str, mensagem: str) -> None:
        super().__init__(mensagem)
        self.campo = campo


class SenhaAtualIncorreta(Exception):
    """A senha atual enviada não confere (403 `senha_atual_incorreta`). Não é sessão inválida."""

    def __init__(self, mensagem: str = "A senha atual não confere.") -> None:
        super().__init__(mensagem)


def resposta_erro(
    status: int,
    codigo: str,
    mensagem: str,
    campos: list[dict[str, str]] | None = None,
    motivo: str | None = None,
    extras: dict[str, Any] | None = None,
) -> JSONResponse:
    corpo: dict[str, Any] = {"codigo": codigo, "mensagem": mensagem}
    if motivo:
        corpo["motivo"] = motivo
    if extras:
        corpo.update(extras)
    if campos:
        corpo["campos"] = campos
    return JSONResponse(status_code=status, content=corpo)


def _nome_do_campo(local: tuple[Any, ...]) -> str:
    partes = [str(parte) for parte in local if parte != "body"]
    return ".".join(partes) if partes else "corpo"


# Erros de validação do modelo inteiro (sem campo no `loc`) que pertencem a um campo conhecido.
_CAMPO_DO_TIPO = {"aceite_obrigatorio": "aceitou_termos"}


def _campos_invalidos(erros: list[dict[str, Any]]) -> list[dict[str, str]]:
    campos = []
    for erro in erros:
        tipo = str(erro.get("type", ""))
        nome = _nome_do_campo(tuple(erro.get("loc", ())))
        campos.append(
            {
                "campo": _CAMPO_DO_TIPO.get(tipo, nome) if nome == "corpo" else nome,
                "mensagem": _MENSAGENS_DE_TIPO.get(tipo, "valor inválido"),
            }
        )
    return campos


async def tratar_validacao(_pedido: Request, erro: Exception) -> JSONResponse:
    detalhes = erro.errors() if isinstance(erro, RequestValidationError) else []
    return resposta_erro(
        422,
        "dados_invalidos",
        MENSAGEM_DADOS_INVALIDOS,
        _campos_invalidos(detalhes),
    )


async def tratar_http(_pedido: Request, erro: Exception) -> JSONResponse:
    if not isinstance(erro, HTTPException):
        return resposta_erro(500, "erro_interno", MENSAGEM_ERRO_INTERNO)
    if erro.status_code == 404:
        return resposta_erro(404, "nao_encontrado", MENSAGEM_NAO_ENCONTRADO)
    if erro.status_code == 409:
        return resposta_erro(409, "conflito", MENSAGEM_CONFLITO)
    mensagem = erro.detail if isinstance(erro.detail, str) else MENSAGEM_ERRO_INTERNO
    codigo = "requisicao_recusada" if erro.status_code < 500 else "erro_interno"
    return resposta_erro(erro.status_code, codigo, mensagem)


async def tratar_nao_encontrado(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(404, "nao_encontrado", str(erro) or MENSAGEM_NAO_ENCONTRADO)


async def tratar_dependencia(_pedido: Request, erro: Exception) -> JSONResponse:
    if isinstance(erro, ConexaoIndisponivel):
        return resposta_erro(503, "dependencia_indisponivel", str(erro))
    return resposta_erro(503, "dependencia_indisponivel", MENSAGEM_DEPENDENCIA)


async def tratar_coordenadas_ausentes(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(422, "coordenadas_ausentes", str(erro))


async def tratar_acao_indisponivel(_pedido: Request, erro: Exception) -> JSONResponse:
    faltantes = getattr(erro, "paradas_sem_localizacao", None)
    return resposta_erro(
        422,
        "acao_indisponivel",
        str(erro),
        motivo=getattr(erro, "motivo", None),
        extras={"paradas_sem_localizacao": faltantes} if faltantes else None,
    )


async def tratar_calculo_recusado(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(422, "calculo_recusado", str(erro))


async def tratar_conflito(_pedido: Request, _erro: Exception) -> JSONResponse:
    return resposta_erro(409, "conflito", MENSAGEM_CONFLITO)


async def tratar_conflito_com_codigo(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(
        409, getattr(erro, "codigo", "conflito"), str(erro) or MENSAGEM_CONFLITO, extras=getattr(erro, "extras", None)
    )


async def tratar_retomadas_esgotadas(_pedido: Request, erro: Exception) -> JSONResponse:
    resposta = resposta_erro(429, "retomadas_esgotadas", str(erro) or MENSAGEM_LIMITE_EXCEDIDO)
    espera = getattr(erro, "espera", None)
    if espera:
        resposta.headers["Retry-After"] = str(int(espera))
    return resposta


async def tratar_execucao_recusada(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(409, "execucao_recusada", str(erro), motivo=getattr(erro, "motivo", None))


async def tratar_nao_autenticado(pedido: Request, _erro: Exception) -> JSONResponse:
    rota = pedido.scope.get("route")
    registrar_evento("nao_autenticado", rota=getattr(rota, "path", "desconhecida"))
    resposta = resposta_erro(401, "nao_autenticado", MENSAGEM_NAO_AUTENTICADO)
    resposta.headers["WWW-Authenticate"] = "Bearer"
    return resposta


async def tratar_credenciais_invalidas(_pedido: Request, _erro: Exception) -> JSONResponse:
    registrar_evento("login_recusado")
    return resposta_erro(401, "credenciais_invalidas", MENSAGEM_CREDENCIAIS_INVALIDAS)


async def tratar_dados_invalidos(_pedido: Request, erro: Exception) -> JSONResponse:
    campo = getattr(erro, "campo", "corpo")
    return resposta_erro(422, "dados_invalidos", MENSAGEM_DADOS_INVALIDOS, [{"campo": campo, "mensagem": str(erro)}])


async def tratar_senha_atual_incorreta(_pedido: Request, erro: Exception) -> JSONResponse:
    registrar_evento("senha_atual_incorreta")
    return resposta_erro(403, "senha_atual_incorreta", str(erro))


async def tratar_limite_excedido(_pedido: Request, erro: Exception) -> JSONResponse:
    resposta = resposta_erro(429, "limite_excedido", str(erro) or MENSAGEM_LIMITE_EXCEDIDO)
    espera = getattr(erro, "espera", None)
    if espera:
        resposta.headers["Retry-After"] = str(int(espera))
    return resposta


async def tratar_limite_de_negocio(_pedido: Request, erro: Exception) -> JSONResponse:
    return resposta_erro(422, "limite_de_negocio", str(erro) or MENSAGEM_LIMITE_DE_NEGOCIO)


async def tratar_dado_invalido_do_banco(_pedido: Request, erro: Exception) -> JSONResponse:
    """NUL em texto ou número fora de `integer`: o banco recusa, a API responde 422 (AUD-15)."""

    _registro.warning("dado recusado pelo banco: %s", type(erro).__name__)
    return resposta_erro(422, "dados_invalidos", MENSAGEM_DADOS_INVALIDOS)


async def tratar_integridade(_pedido: Request, erro: Exception) -> JSONResponse:
    _registro.error("falha de integridade: %s", type(erro).__name__)
    return resposta_erro(409, "conflito", MENSAGEM_CONFLITO)


async def tratar_mapas(_pedido: Request, erro: Exception) -> JSONResponse:
    _registro.warning("integracao mapas: %s", type(erro).__name__)
    if isinstance(erro, CotaDoGoogleExcedida):
        return await tratar_limite_excedido(_pedido, LimiteExcedido(str(erro), erro.espera))
    status, codigo = {
        ChaveDoGoogleMapsAusente: (503, "mapas_nao_configurado"),
        CredenciaisDoGoogleMapsRecusadas: (503, "mapas_recusado"),
        PrazoDoGoogleMapsEsgotado: (504, "mapas_prazo"),
        LimiteDoGoogleMapsExcedido: (429, "mapas_limite"),
        GoogleMapsIndisponivel: (503, "mapas_indisponivel"),
        RespostaDoGoogleMapsInesperada: (502, "mapas_resposta"),
        RotaDoGoogleNaoEncontrada: (404, "rota_nao_encontrada"),
    }.get(type(erro), (502, "mapas_resposta"))
    mensagem = str(erro) if isinstance(erro, ErroDoGoogleMaps) else MENSAGEM_DEPENDENCIA
    return resposta_erro(status, codigo, mensagem)


async def tratar_integracao_ia(_pedido: Request, erro: Exception) -> JSONResponse:
    _registro.warning("integracao ia indisponivel: %s", type(erro).__name__)
    mensagem = str(erro) if isinstance(erro, ErroDaOpenAI) else MENSAGEM_DEPENDENCIA
    return resposta_erro(503, "integracao_indisponivel", mensagem)


async def tratar_interno(_pedido: Request, erro: Exception) -> JSONResponse:
    _registro.exception("erro interno")
    return resposta_erro(500, "erro_interno", MENSAGEM_ERRO_INTERNO)


def registrar_tratadores(aplicacao: FastAPI) -> None:
    aplicacao.add_exception_handler(RequestValidationError, tratar_validacao)
    aplicacao.add_exception_handler(HTTPException, tratar_http)
    aplicacao.add_exception_handler(HTTPExceptionDaApi, tratar_http)
    aplicacao.add_exception_handler(RecursoNaoEncontrado, tratar_nao_encontrado)
    aplicacao.add_exception_handler(AcaoIndisponivel, tratar_acao_indisponivel)
    aplicacao.add_exception_handler(CoordenadasAusentes, tratar_coordenadas_ausentes)
    aplicacao.add_exception_handler(CalculoDeRotaRecusado, tratar_calculo_recusado)
    aplicacao.add_exception_handler(Conflito, tratar_conflito)
    aplicacao.add_exception_handler(ConflitoComCodigo, tratar_conflito_com_codigo)
    aplicacao.add_exception_handler(RetomadasEsgotadas, tratar_retomadas_esgotadas)
    aplicacao.add_exception_handler(DadosInvalidos, tratar_dados_invalidos)
    aplicacao.add_exception_handler(SenhaAtualIncorreta, tratar_senha_atual_incorreta)
    aplicacao.add_exception_handler(LimiteExcedido, tratar_limite_excedido)
    aplicacao.add_exception_handler(LimiteDeNegocio, tratar_limite_de_negocio)
    aplicacao.add_exception_handler(DataError, tratar_dado_invalido_do_banco)
    aplicacao.add_exception_handler(psycopg.errors.DataError, tratar_dado_invalido_do_banco)
    aplicacao.add_exception_handler(ExecucaoRecusada, tratar_execucao_recusada)
    aplicacao.add_exception_handler(NaoAutenticado, tratar_nao_autenticado)
    aplicacao.add_exception_handler(CredenciaisInvalidas, tratar_credenciais_invalidas)
    aplicacao.add_exception_handler(ConexaoIndisponivel, tratar_dependencia)
    aplicacao.add_exception_handler(psycopg.OperationalError, tratar_dependencia)
    aplicacao.add_exception_handler(OperationalError, tratar_dependencia)
    aplicacao.add_exception_handler(psycopg.errors.IntegrityError, tratar_integridade)
    aplicacao.add_exception_handler(IntegrityError, tratar_integridade)
    aplicacao.add_exception_handler(ErroDaOpenAI, tratar_integracao_ia)
    aplicacao.add_exception_handler(ErroDoGoogleMaps, tratar_mapas)
    aplicacao.add_exception_handler(Exception, tratar_interno)
