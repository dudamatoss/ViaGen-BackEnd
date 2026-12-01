"""Resposta da confirmação. O corpo não traz a operação."""

from typing import Literal

from pydantic import Field

from app.esquemas.alteracao import PlanoDeAlteracao
from app.esquemas.base import EsquemaSaida
from app.esquemas.tipos import Identificador


class ResultadoDaExecucao(EsquemaSaida):
    """O plano depois da confirmação ou do cancelamento, com o estado dos deslocamentos."""

    plano: PlanoDeAlteracao
    deslocamentos: Literal["preservados", "calculados", "removidos"]
    mensagem: str
    dias_recalculados: list[Identificador] = Field(
        default_factory=list, description="Dias (`dias_roteiro.id`) medidos de novo nesta execução."
    )
    dias_desatualizados: list[Identificador] = Field(
        default_factory=list, description="Dias cujo plano mudou e que NÃO foram recalculados (falha ou sem o que medir)."
    )
    dias_com_falha: list[Identificador] = Field(
        default_factory=list, description="Subconjunto de `dias_desatualizados` em que o Google falhou (`falhou` só nesta resposta)."
    )
