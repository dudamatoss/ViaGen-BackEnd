"""Emissão e leitura do token de acesso. Não guarda sessão e não registra o token.

Claims (Lote E, AUD-06): `sub` (id da conta), `iat`, `exp`, `ver` (versão da sessão da conta,
`usuarios.versao_do_token`), `iss`, `aud` e `jti` (identifica a emissão; não há lista de revogados,
a revogação é por versão). Token sem algum deles é recusado.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt

from app.configuracao import ALGORITMO_JWT, TAMANHO_MINIMO_DO_SEGREDO_JWT, Configuracao

_OBRIGATORIOS = ["exp", "iat", "sub", "ver", "iss", "aud", "jti"]


class TokenInvalido(Exception):
    """Assinatura, prazo ou identificador fora do contrato. A mensagem fica vazia."""


@dataclass(frozen=True)
class DadosDoToken:
    id_do_usuario: uuid.UUID
    versao: int
    identificador: str


def criar_token_de_acesso(
    id_do_usuario: uuid.UUID,
    configuracao: Configuracao,
    *,
    versao: int = 0,
    agora: datetime | None = None,
) -> str:
    """Assina um token com o id da conta, a versão da sessão, o instante e a expiração."""

    segredo = _segredo(configuracao)
    momento = agora or datetime.now(timezone.utc)
    if momento.tzinfo is None or versao < 0:
        raise TokenInvalido()
    expira = momento + timedelta(minutes=configuracao.viagen_jwt_minutos)
    conteudo = {
        "sub": str(id_do_usuario),
        "iat": momento,
        "exp": expira,
        "ver": versao,
        "iss": configuracao.viagen_jwt_emissor,
        "aud": configuracao.viagen_jwt_audiencia,
        "jti": str(uuid.uuid4()),
    }
    token = jwt.encode(conteudo, segredo, algorithm=ALGORITMO_JWT)
    if isinstance(token, bytes):
        return token.decode()
    return token


def ler_token(token: str, configuracao: Configuracao) -> DadosDoToken:
    """Valida assinatura, prazo, emissor, audiência e claims. Qualquer falha vira `TokenInvalido`."""

    if not token or not isinstance(token, str):
        raise TokenInvalido()
    segredo = _segredo(configuracao)
    try:
        conteudo = jwt.decode(
            token,
            segredo,
            algorithms=[ALGORITMO_JWT],
            issuer=configuracao.viagen_jwt_emissor,
            audience=configuracao.viagen_jwt_audiencia,
            options={"require": _OBRIGATORIOS},
        )
        versao = conteudo["ver"]
        if isinstance(versao, bool) or not isinstance(versao, int) or versao < 0:
            raise TokenInvalido()
        identificador = conteudo["jti"]
        if not isinstance(identificador, str) or not identificador:
            raise TokenInvalido()
        return DadosDoToken(uuid.UUID(str(conteudo["sub"])), versao, identificador)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise TokenInvalido() from None


def ler_id_do_usuario(token: str, configuracao: Configuracao) -> uuid.UUID:
    """Devolve o id assinado no token. Token ausente, expirado, adulterado ou sem claims falha.

    **Não confere `ver`** (a versão da sessão da conta, que só se compara com o banco). Não use em
    rota nem em código de `app/`: autentique por `obter_usuario_atual`. Existe para os testes de
    emissão; o guarda `test_codigo_da_aplicacao_so_le_claims_em_autenticacao` proíbe o uso fora
    de `tokens.py` e `autenticacao.py`.
    """

    return ler_token(token, configuracao).id_do_usuario


def _segredo(configuracao: Configuracao) -> str:
    segredo = configuracao.viagen_jwt_segredo
    if (
        configuracao.viagen_jwt_algoritmo != ALGORITMO_JWT
        or segredo != segredo.strip()
        or len(segredo) < TAMANHO_MINIMO_DO_SEGREDO_JWT
    ):
        raise TokenInvalido()
    return segredo
