"""Configuração lida do ambiente. Não há credencial neste arquivo."""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Configuracao(BaseSettings):
    """Parâmetros da conexão. Cada ambiente define os seus por variável."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    viagen_ambiente: str = "local"
    viagen_banco_host: str
    viagen_banco_porta: int
    viagen_banco_nome: str
    viagen_banco_usuario: str
    viagen_banco_senha: str = Field(default="", repr=False)

    @field_validator("viagen_banco_host", "viagen_banco_nome", "viagen_banco_usuario")
    @classmethod
    def texto_obrigatorio(cls, valor: str) -> str:
        texto = valor.strip()
        if not texto:
            raise ValueError("não pode ficar vazio")
        return texto

    @field_validator("viagen_banco_porta")
    @classmethod
    def porta_valida(cls, valor: int) -> int:
        if not 1 <= valor <= 65535:
            raise ValueError("precisa estar entre 1 e 65535")
        return valor


def carregar_configuracao() -> Configuracao:
    return Configuracao()
