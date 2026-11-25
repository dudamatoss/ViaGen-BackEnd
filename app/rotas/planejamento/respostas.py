"""Respostas de erro do planejamento: ausência e conflito com regra já existente."""

from app.rotas.respostas import EXEMPLO_CONFLITO, RESPOSTAS_DE_AUSENCIA

RESPOSTAS_DE_CONFLITO = {
    **RESPOSTAS_DE_AUSENCIA,
    409: {
        "description": "A gravação viola uma regra já existente do planejamento.",
        "content": {"application/json": {"example": EXEMPLO_CONFLITO}},
    },
}
