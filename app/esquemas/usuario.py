"""Contratos da conta.

Cadastro, atualização, login e saída são classes distintas. A senha digitada
entra no cadastro e no login. O hash não entra em contrato nenhum. Unicidade
do e-mail e posse da conta ficam no serviço.
"""

import re
from typing import Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, TextoOpcional
from app.validacao import ModeloApi

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email(valor: object) -> object:
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    if _EMAIL.fullmatch(texto) is None:
        raise PydanticCustomError("value_error", "valor inválido")
    return texto


def _recusar_nulo(valor: object) -> object:
    if valor is None:
        raise PydanticCustomError("string_type", "tipo inválido")
    return valor


class CadastroDeUsuario(EsquemaCadastro):
    """Dados para abrir a conta. A chave e as datas do banco ficam de fora."""

    nome_completo: str = Field(
        min_length=1,
        description="Nome da pessoa. Não fica em branco.",
        examples=["Pessoa de exemplo"],
    )
    email: str = Field(
        description="E-mail da conta. A comparação sem maiúsculas fica no serviço.",
        examples=["pessoa@exemplo.com"],
    )
    senha: str = Field(
        min_length=8,
        description="Senha digitada, com ao menos 8 caracteres. O serviço grava só o hash.",
        examples=["uma-frase-de-exemplo"],
    )
    telefone: TextoOpcional = Field(
        default=None,
        description="Telefone, como texto.",
        examples=["11900000000"],
    )
    pais_onde_mora: TextoOpcional = Field(
        default=None,
        description="País em que a pessoa mora.",
        examples=["Brasil"],
    )
    caminho_da_foto: TextoOpcional = Field(
        default=None,
        description="Caminho do arquivo da foto, sem o conteúdo da imagem.",
        examples=["fotos/perfil"],
    )
    data_aceite_termos: Instante = Field(
        description="Instante em que a pessoa aceitou os termos.",
        examples=["2026-11-03T19:00:00Z"],
    )

    @field_validator("email", mode="before")
    @classmethod
    def _formato_do_email(cls, valor: object) -> object:
        return _email(valor)


class AtualizacaoDeUsuario(EsquemaAtualizacao):
    """Perfil editável. Campo ausente conserva o valor; nulo só entra se a coluna aceita."""

    nome_completo: str | None = Field(
        default=None,
        min_length=1,
        description="Nome da pessoa. Nulo não substitui o nome gravado.",
        examples=["Pessoa de exemplo"],
    )
    email: str | None = Field(
        default=None,
        description="E-mail da conta. Nulo não substitui o e-mail gravado.",
        examples=["pessoa@exemplo.com"],
    )
    telefone: TextoOpcional = Field(
        default=None,
        description="Telefone. Ausente conserva; vazio ou nulo apaga.",
        examples=["11900000000"],
    )
    pais_onde_mora: TextoOpcional = Field(
        default=None,
        description="País. Ausente conserva; vazio ou nulo apaga.",
        examples=["Brasil"],
    )
    caminho_da_foto: TextoOpcional = Field(
        default=None,
        description="Caminho da foto. Ausente conserva; vazio ou nulo apaga.",
        examples=["fotos/perfil"],
    )

    @field_validator("nome_completo", mode="before")
    @classmethod
    def _nome_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor)

    @field_validator("email", mode="before")
    @classmethod
    def _email_informado(cls, valor: object) -> object:
        return _email(_recusar_nulo(valor))


class UsuarioSaida(EsquemaSaida):
    """Conta devolvida. Sem senha, sem hash e sem relacionamento."""

    id: Identificador = Field(description="Identificador da conta.")
    nome_completo: str
    email: str
    telefone: str | None
    pais_onde_mora: str | None
    caminho_da_foto: str | None
    data_aceite_termos: Instante
    data_criacao: Instante
    data_atualizacao: Instante


class CredenciaisDeAcesso(ModeloApi):
    """E-mail e senha para entrar. O hash não entra neste corpo."""

    email: str = Field(
        description="E-mail da conta. A comparação sem maiúsculas fica no serviço.",
        examples=["pessoa@exemplo.com"],
    )
    senha: str = Field(
        min_length=8,
        description="Senha digitada, com ao menos 8 caracteres. Não volta na resposta.",
        examples=["uma-frase-de-exemplo"],
    )

    @field_validator("email", mode="before")
    @classmethod
    def _formato_do_email(cls, valor: object) -> object:
        return _email(valor)


class AcessoSaida(EsquemaSaida):
    """Token de acesso e os dados públicos da conta. Sem senha e sem hash."""

    token_de_acesso: str = Field(
        min_length=1,
        description="JWT de acesso. O cliente o envia no esquema Bearer.",
    )
    tipo_do_token: Literal["Bearer"] = Field(
        default="Bearer",
        description="Esquema do cabeçalho Authorization.",
    )
    expira_em: int = Field(
        gt=0,
        description="Segundos até o token expirar.",
        examples=[1800],
    )
    usuario: UsuarioSaida
