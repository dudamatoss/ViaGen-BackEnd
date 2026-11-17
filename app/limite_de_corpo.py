"""Limite do corpo da requisição (AUD-09). Middleware ASGI próprio, sem dependência.

Recusa com 413 e o corpo de erro padrão (`codigo`, `mensagem`) quando o corpo
passa de `viagen_limite_corpo_bytes` (padrão 64 KiB). Confere o cabeçalho
`Content-Length` antes de ler e, sem ele (corpo em pedaços), conta os bytes
recebidos. O corpo aceito é guardado em memória e entregue à aplicação.
"""

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.erros import MENSAGEM_CORPO_GRANDE
from app.seguranca import registrar_evento

_METODOS_COM_CORPO = {"POST", "PUT", "PATCH", "DELETE"}


class LimiteDeCorpoMiddleware:
    def __init__(self, aplicacao: ASGIApp, limite_em_bytes: int) -> None:
        self._aplicacao = aplicacao
        self._limite = limite_em_bytes

    async def __call__(self, escopo: Scope, receber: Receive, enviar: Send) -> None:
        if escopo["type"] != "http" or escopo["method"] not in _METODOS_COM_CORPO:
            await self._aplicacao(escopo, receber, enviar)
            return
        declarado = _tamanho_declarado(escopo)
        if declarado is not None and declarado > self._limite:
            await self._recusar(enviar)
            return
        pedacos: list[bytes] = []
        total = 0
        while True:
            mensagem = await receber()
            if mensagem["type"] == "http.disconnect":
                return
            corpo = mensagem.get("body", b"")
            total += len(corpo)
            if total > self._limite:
                await self._recusar(enviar)
                return
            pedacos.append(corpo)
            if not mensagem.get("more_body", False):
                break
        entregue = False

        async def repetir() -> Message:
            nonlocal entregue
            if not entregue:
                entregue = True
                return {"type": "http.request", "body": b"".join(pedacos), "more_body": False}
            return await receber()

        await self._aplicacao(escopo, repetir, enviar)

    async def _recusar(self, enviar: Send) -> None:
        registrar_evento("corpo_grande_recusado", limite=self._limite)
        # mesmo formato das demais respostas de erro (JSONResponse do Starlette)
        conteudo = json.dumps(
            {"codigo": "corpo_grande", "mensagem": MENSAGEM_CORPO_GRANDE},
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
        ).encode("utf-8")
        await enviar(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(conteudo)).encode()),
                    (b"connection", b"close"),
                ],
            }
        )
        await enviar({"type": "http.response.body", "body": conteudo})


def _tamanho_declarado(escopo: Scope) -> int | None:
    for nome, valor in escopo["headers"]:
        if nome == b"content-length":
            try:
                return int(valor)
            except ValueError:
                return None
    return None
