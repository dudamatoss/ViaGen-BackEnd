"""Emissão e leitura do token de acesso. Não guarda sessão e não registra o token."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt

from app.configuracao import ALGORITMO_JWT, TAMANHO_MINIMO_DO_SEGREDO_JWT, Configuracao


class TokenInvalido(Exception):
    """Assinatura, prazo ou identificador fora do contrato. A mensagem fica vazia."""


def criar_token_de_acesso(
    id_do_usuario: uuid.UUID,
    configuracao: Configuracao,
    *,
    agora: datetime | None = None,
) -> str:
    """Assina um token com o id da conta, o instante e a expiração."""

    segredo = _segredo(configuracao)
    momento = agora or datetime.now(timezone.utc)
    if momento.tzinfo is None:
        raise TokenInvalido()
    expira = momento + timedelta(minutes=configuracao.viagen_jwt_minutos)
    conteudo = {"sub": str(id_do_usuario), "iat": momento, "exp": expira}
    token = jwt.encode(conteudo, segredo, algorithm=ALGORITMO_JWT)
    if isinstance(token, bytes):
        return token.decode()
    return token


def ler_id_do_usuario(token: str, configuracao: Configuracao) -> uuid.UUID:
    """Devolve o id assinado no token. Token ausente, expirado ou adulterado falha."""

    if not token or not isinstance(token, str):
        raise TokenInvalido()
    segredo = _segredo(configuracao)
    try:
        conteudo = jwt.decode(
            token,
            segredo,
            algorithms=[ALGORITMO_JWT],
            options={"require": ["exp", "iat", "sub"]},
        )
        return uuid.UUID(str(conteudo["sub"]))
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise TokenInvalido() from None


def _segredo(configuracao: Configuracao) -> str:
    segredo = configuracao.viagen_jwt_segredo
    if (
        configuracao.viagen_jwt_algoritmo != ALGORITMO_JWT
        or segredo != segredo.strip()
        or len(segredo) < TAMANHO_MINIMO_DO_SEGREDO_JWT
    ):
        raise TokenInvalido()
    return segredo
