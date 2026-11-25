"""Respostas de erro documentadas no OpenAPI e repetidas pelos routers (mesmo conteúdo em todos)."""

from app.erros import MENSAGEM_CONFLITO, MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO

EXEMPLO_AUSENTE = {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
EXEMPLO_CONFLITO = {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
EXEMPLO_TOKEN = {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}

RESPOSTAS_DO_TOKEN = {
    401: {
        "description": "Token ausente, inválido, expirado ou conta inexistente.",
        "headers": {
            "WWW-Authenticate": {
                "description": "Esquema exigido no cabeçalho Authorization.",
                "schema": {"type": "string", "example": "Bearer"},
            }
        },
        "content": {"application/json": {"example": EXEMPLO_TOKEN}},
    },
}
RESPOSTAS_DE_AUSENCIA = {
    **RESPOSTAS_DO_TOKEN,
    404: {
        "description": "O alvo não pertence à conta do token, ou o registro não existe.",
        "content": {"application/json": {"example": EXEMPLO_AUSENTE}},
    },
}
