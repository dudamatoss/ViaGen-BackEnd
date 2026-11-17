"""Padrão de validação dos dados recebidos pela API.

Cada contrato herda `ModeloApi`. Os papéis de cadastro, atualização e saída
estão em `app.esquemas.base`. Tipo, limite e valores permitidos ficam nos
campos de cada contrato.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic_core import PydanticCustomError


def _tem_caractere_nulo(valor: Any) -> bool:
    if isinstance(valor, str):
        return "\x00" in valor
    if isinstance(valor, dict):
        return any(_tem_caractere_nulo(chave) or _tem_caractere_nulo(item) for chave, item in valor.items())
    if isinstance(valor, (list, tuple)):
        return any(_tem_caractere_nulo(item) for item in valor)
    return False


class ModeloApi(BaseModel):
    """Rejeita campo desconhecido, remove espaços nas pontas e recusa NUL (AUD-15).

    O PostgreSQL não aceita o caractere `\\x00` em texto. Sem esta checagem ele
    chegaria ao banco e viraria erro 500.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def _recusar_caractere_nulo(cls, dados: Any) -> Any:
        if _tem_caractere_nulo(dados):
            raise PydanticCustomError("caractere_nulo", "caractere inválido")
        return dados
