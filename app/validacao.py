"""Padrão de validação dos dados recebidos pela API.

Os contratos de cadastro, viagem e roteiro ainda não ficam aqui.
Cada contrato futuro herda `ModeloApi` e declara tipo, limite e valores permitidos
nos próprios campos.
"""

from pydantic import BaseModel, ConfigDict


class ModeloApi(BaseModel):
    """Rejeita campo desconhecido e remove espaços nas pontas do texto."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
