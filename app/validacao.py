"""Padrão de validação dos dados recebidos pela API.

Cada contrato herda `ModeloApi`. Os papéis de cadastro, atualização e saída
estão em `app.esquemas.base`. Tipo, limite e valores permitidos ficam nos
campos de cada contrato.
"""

from pydantic import BaseModel, ConfigDict


class ModeloApi(BaseModel):
    """Rejeita campo desconhecido e remove espaços nas pontas do texto."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
