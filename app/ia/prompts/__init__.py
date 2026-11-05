"""Prompts e contratos de saída da IA. Não chama modelo nem grava."""

from app.ia.prompts.alteracao import montar_alteracao
from app.ia.prompts.assistente import montar_assistente
from app.ia.prompts.comum import (
    INSTRUCOES_GERAIS,
    EntradaDePromptInvalida,
    Fala,
    PedidoPreparado,
    dados_do_contexto,
)
from app.ia.prompts.roteiro import montar_geracao
from app.ia.prompts.saida import (
    OPERACOES,
    RespostaEstruturadaInvalida,
    ler_resposta_de_alteracao,
    ler_resposta_de_geracao,
    ler_resposta_do_assistente,
)

__all__ = [
    "INSTRUCOES_GERAIS",
    "OPERACOES",
    "EntradaDePromptInvalida",
    "Fala",
    "PedidoPreparado",
    "RespostaEstruturadaInvalida",
    "dados_do_contexto",
    "ler_resposta_de_alteracao",
    "ler_resposta_de_geracao",
    "ler_resposta_do_assistente",
    "montar_alteracao",
    "montar_assistente",
    "montar_geracao",
]
