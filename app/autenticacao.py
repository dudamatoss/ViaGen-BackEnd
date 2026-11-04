"""Dependência do usuário autenticado.

`obter_usuario_atual` é a mesma função que `get_usuario_atual`. Ela reutiliza
a leitura do Bearer e pede a conta ao serviço. O id não entra no corpo, na
query nem no caminho.
"""

import uuid
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.erros import NaoAutenticado
from app.esquemas.usuario import UsuarioSaida
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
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


async def obter_usuario_atual(
    identificador: Annotated[uuid.UUID, Depends(obter_id_do_solicitante)],
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Devolve a conta pública do token. A sessão é a do pedido. Não grava."""

    return await servico.buscar_autenticado(identificador)


get_usuario_atual = obter_usuario_atual
