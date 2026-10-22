"""Verificação técnica da conexão. Uso: python -m app.verificar_banco"""

import asyncio
import sys

from pydantic import ValidationError

from app.banco import ConexaoIndisponivel, verificar_conexao
from app.configuracao import carregar_configuracao

MENSAGEM_CONFIGURACAO_INVALIDA = (
    "Configuração do banco inválida. Confira VIAGEN_BANCO_HOST, "
    "VIAGEN_BANCO_PORTA, VIAGEN_BANCO_NOME e VIAGEN_BANCO_USUARIO."
)


def main() -> int:
    try:
        configuracao = carregar_configuracao()
    except ValidationError:
        print(MENSAGEM_CONFIGURACAO_INVALIDA, file=sys.stderr)
        return 1
    try:
        asyncio.run(verificar_conexao(configuracao))
    except ConexaoIndisponivel as erro:
        print(erro, file=sys.stderr)
        return 1
    print(f"Conexão com o banco {configuracao.viagen_banco_nome} confirmada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
