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
from app.tokens import DadosDoToken, TokenInvalido, ler_token

esquema_bearer = HTTPBearer(auto_error=False)


def _obter_dados_do_token(
    pedido: Request,
    credencial: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema_bearer)],
) -> DadosDoToken:
    """Lê o Bearer e devolve os claims validados. **Privada de propósito (R2):** não confere a versão
    da sessão, então nenhuma rota pode depender só dela; use `obter_usuario_atual`."""

    if credencial is None or credencial.scheme.lower() != "bearer" or not credencial.credentials:
        raise NaoAutenticado()
    try:
        return ler_token(credencial.credentials, pedido.app.state.configuracao)
    except TokenInvalido:
        raise NaoAutenticado() from None


async def obter_usuario_atual(
    dados: Annotated[DadosDoToken, Depends(_obter_dados_do_token)],
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Devolve a conta do token. A sessão é a do pedido. Não grava.

    A mesma consulta que lê a conta confere a versão da sessão: token com `ver` diferente de
    `usuarios.versao_do_token` (depois de sair, trocar a senha) é recusado como não autenticado.
    """

    usuario = await servico.buscar_autenticado(dados.id_do_usuario)
    if usuario.versao_do_token != dados.versao:
        raise NaoAutenticado()
    return usuario


get_usuario_atual = obter_usuario_atual
