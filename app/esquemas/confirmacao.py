"""Resposta da confirmação. O corpo não traz a operação."""

from typing import Literal

from app.esquemas.alteracao import PlanoDeAlteracao
from app.esquemas.base import EsquemaSaida


class ResultadoDaExecucao(EsquemaSaida):
    """O plano depois da confirmação ou do cancelamento, com o estado dos deslocamentos."""

    plano: PlanoDeAlteracao
    deslocamentos: Literal["preservados", "calculados", "removidos"]
    mensagem: str
