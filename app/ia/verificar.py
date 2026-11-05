"""Verificação manual da OpenAI. A suíte de testes não executa este módulo."""

import asyncio
import sys

from app.configuracao import carregar_configuracao
from app.ia.cliente import verificar_comunicacao
from app.ia.erros import ErroDaOpenAI


def main() -> int:
    try:
        asyncio.run(verificar_comunicacao(carregar_configuracao()))
    except ErroDaOpenAI as erro:
        print(erro)
        return 1
    print("comunicação confirmada")
    return 0


if __name__ == "__main__":
    sys.exit(main())
