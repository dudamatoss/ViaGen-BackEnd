"""Verificação manual da OpenAI. A suíte de testes não executa este módulo."""

import asyncio
import sys

from pydantic import ValidationError

from app.configuracao import carregar_configuracao, descrever_configuracao_invalida
from app.ia.cliente import verificar_comunicacao
from app.ia.erros import ErroDaOpenAI


def main() -> int:
    try:
        configuracao = carregar_configuracao()
    except ValidationError as erro:
        print("\n".join(descrever_configuracao_invalida(erro)), file=sys.stderr)
        return 1
    try:
        asyncio.run(verificar_comunicacao(configuracao))
    except ErroDaOpenAI as erro:
        print(erro)
        return 1
    print("comunicação confirmada")
    return 0


if __name__ == "__main__":
    sys.exit(main())
