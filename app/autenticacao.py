"""Dependência do usuário autenticado. Nenhuma rota publicada a usa ainda."""

import uuid
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.erros import NaoAutenticado
from app.tokens import TokenInvalido, ler_id_do_usuario

esquema_bearer = HTTPBearer(auto_error=False)


def obter_id_do_solicitante(
    pedido: Request,
    credencial: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> uuid.UUID:
    """Lê o Bearer e devolve o id assinado. Não consulta o banco e não aceita o id do cliente."""

    if credencial is None or credencial.scheme.lower() != "bearer" or not credencial.credentials:
        raise NaoAutenticado()
    try:
        return ler_id_do_usuario(credencial.credentials, pedido.app.state.configuracao)
    except TokenInvalido:
        raise NaoAutenticado() from None
