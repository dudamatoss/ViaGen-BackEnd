"""Contratos de idioma e aparência da conta.

Este módulo é a linha de `configuracoes`. A classe de ambiente em
`app.configuracao` é outra coisa. A conta chega pelo serviço. A resposta
devolve o código gravado. O rótulo da aparência entra só na escrita.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante

_APARENCIAS = {
    "claro": "claro",
    "Claro": "claro",
    "escuro": "escuro",
    "Escuro": "escuro",
    "sistema": "sistema",
    "Sistema": "sistema",
}


_TAMANHOS_DA_FONTE = frozenset({"pequeno", "padrao", "grande", "muito_grande"})


def _tamanho_da_fonte(valor: object) -> str:
    if isinstance(valor, str) and valor.strip() in _TAMANHOS_DA_FONTE:
        return valor.strip()
    raise PydanticCustomError("literal_error", "valor não permitido")


def _idioma(valor: object) -> str:
    if isinstance(valor, str) and valor.strip() == "pt-BR":
        return "pt-BR"
    raise PydanticCustomError("literal_error", "valor não permitido")


def _aparencia(valor: object) -> str:
    if isinstance(valor, str):
        try:
            return _APARENCIAS[valor.strip()]
        except KeyError:
            pass
    raise PydanticCustomError("literal_error", "valor não permitido")


class CadastroDeConfiguracao(EsquemaCadastro):
    """Primeira linha da conta. Campo omitido fica com o padrão do banco."""

    idioma: str = Field(
        default="pt-BR",
        description="Código do CHECK. Ausente fica pt-BR.",
        examples=["pt-BR"],
    )
    aparencia_da_tela: str = Field(
        default="sistema",
        description="Código gravado ou rótulo do dicionário. Ausente fica sistema.",
        examples=["sistema"],
    )
    tamanho_da_fonte: str = Field(
        default="padrao",
        description="Código: pequeno, padrao, grande ou muito_grande. Ausente fica padrao.",
        examples=["padrao"],
    )

    @field_validator("idioma", mode="before")
    @classmethod
    def _idioma_informado(cls, valor: object) -> str:
        return _idioma(valor)

    @field_validator("aparencia_da_tela", mode="before")
    @classmethod
    def _aparencia_informada(cls, valor: object) -> str:
        return _aparencia(valor)

    @field_validator("tamanho_da_fonte", mode="before")
    @classmethod
    def _tamanho_informado(cls, valor: object) -> str:
        return _tamanho_da_fonte(valor)


class AtualizacaoDeConfiguracao(EsquemaAtualizacao):
    """Idioma e aparência. A conta e a data ficam de fora."""

    idioma: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["pt-BR"],
    )
    aparencia_da_tela: str | None = Field(
        default=None,
        description="Código ou rótulo. Ausente conserva; nulo é recusado.",
        examples=["Claro"],
    )
    tamanho_da_fonte: str | None = Field(
        default=None,
        description="Código: pequeno, padrao, grande ou muito_grande. Opcional: ausente conserva; nulo é recusado.",
        examples=["grande"],
    )

    @field_validator("idioma", mode="before")
    @classmethod
    def _idioma_informado(cls, valor: object) -> str:
        return _idioma(valor)

    @field_validator("aparencia_da_tela", mode="before")
    @classmethod
    def _aparencia_informada(cls, valor: object) -> str:
        return _aparencia(valor)

    @field_validator("tamanho_da_fonte", mode="before")
    @classmethod
    def _tamanho_informado(cls, valor: object) -> str:
        return _tamanho_da_fonte(valor)


class ConfiguracaoSaida(EsquemaSaida):
    """Configuração devolvida com os códigos do banco. Sem a conta aninhada."""

    id_do_usuario: Identificador = Field(description="Conta dona da linha.")
    idioma: str
    aparencia_da_tela: str
    tamanho_da_fonte: str = Field(description="Código gravado: pequeno, padrao, grande ou muito_grande.")
    data_atualizacao: Instante = Field(description="Momento da última alteração.")
