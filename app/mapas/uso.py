"""Atribuição das chamadas reais ao Google a um usuário (R2 do Lote D).

A dependência da rota guarda aqui uma função que gasta um uso da cota do usuário. O cliente
HTTP de mapas (`app/mapas/cliente.py`) a chama **antes de cada requisição ao Google**, em qualquer
ponto do fluxo: pesquisa, rota, matriz, identificação de parada, consulta do assistente e
execução de confirmação. Sem função guardada (testes, rotinas internas), nada é contado.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

_cobranca: ContextVar[Callable[[], None] | None] = ContextVar("cobranca_do_google", default=None)


def definir_cobranca(funcao: Callable[[], None] | None) -> Token:
    return _cobranca.set(funcao)


def restaurar_cobranca(marca: Token) -> None:
    _cobranca.reset(marca)


def cobrar_chamada_ao_google() -> None:
    """Gasta uma chamada da cota do usuário do pedido atual. Levanta `CotaDoGoogleExcedida`."""

    funcao = _cobranca.get()
    if funcao is not None:
        funcao()


_interna: ContextVar[bool] = ContextVar("consulta_interna_ao_google", default=False)


@contextmanager
def consulta_interna() -> Iterator[None]:
    """Marca as requisições feitas dentro do bloco como consulta INTERNA do ViaGen (U2, Tarefa 13).

    Viewport da cidade e autocomplete da resolução de lugares não gastam a cota diária da pessoa: o limite
    continua valendo para o que a pessoa pede (pesquisa, autocomplete que ela digita, rota). O tráfego continua
    sujeito ao teto de tentativas por parada e às cotas do próprio Google.
    """

    marca = _interna.set(True)
    try:
        yield
    finally:
        _interna.reset(marca)


def e_consulta_interna() -> bool:
    return _interna.get()
