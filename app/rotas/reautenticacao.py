"""Conferência da senha atual nas operações sensíveis (troca de senha, de e-mail, exclusão).

Reaproveita o limitador do login: a falha de `senha_atual` conta como falha de login da conta
(e-mail + IP do cliente, e o teto por e-mail), e o atraso volta como 429 com `Retry-After`.
Consequência aceita e documentada (O2): quem só tem o token pode esgotar o teto por e-mail e
atrasar o login da dona; é o preço de não abrir um atalho de força bruta pela senha atual.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Request

from app.erros import SenhaAtualIncorreta
from app.ip_do_cliente import ip_do_cliente


@asynccontextmanager
async def conferindo_a_senha_atual(pedido: Request, email: str) -> AsyncIterator[None]:
    limitador = pedido.app.state.limitador
    ip = ip_do_cliente(pedido, pedido.app.state.configuracao)
    limitador.verificar_login(email, ip)
    try:
        yield
    except SenhaAtualIncorreta:
        limitador.registrar_falha_de_login(email, ip)
        raise
    else:
        limitador.registrar_sucesso_de_login(email, ip)
