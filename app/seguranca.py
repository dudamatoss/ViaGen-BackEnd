"""Registro de eventos de segurança (AUD-35). Logger `viagen.seguranca`.

Regra: nada de dado pessoal. Sem e-mail, nome, senha, token, IP, texto do
usuário nem identificador de viagem. Só o nome do evento, a categoria e
números (tentativas, segundos). Quando há conta autenticada, entra apenas o
UUID da conta, que não identifica ninguém fora do banco.
"""

import logging

_registro = logging.getLogger("viagen.seguranca")


def registrar_evento(evento: str, **campos: int | str) -> None:
    """Registra `evento` com campos simples. Só use valores que não sejam dado pessoal."""

    detalhe = " ".join(f"{nome}={valor}" for nome, valor in campos.items())
    _registro.warning("%s %s", evento, detalhe if detalhe else "-")
