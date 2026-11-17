"""Contratos da conta.

Cadastro, atualização, login e saída são classes distintas. A senha digitada
entra no cadastro e no login. O hash não entra em contrato nenhum. Unicidade
do e-mail e posse da conta ficam no serviço.
"""

import re
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante, TextoOpcional, caminho_da_foto_seguro
from app.senhas_comuns import senha_aceita_no_cadastro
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
        max_length=120,
        min_length=1,
        description="Nome da pessoa. Não fica em branco.",
        examples=["Pessoa de exemplo"],
    )
    email: str = Field(
        max_length=254,
        description="E-mail da conta. A comparação sem maiúsculas fica no serviço.",
        examples=["pessoa@exemplo.com"],
    )
    senha: str = Field(
        min_length=8,
        max_length=128,
        description=(
            "Senha digitada, de 8 a 128 caracteres. Não pode ser uma senha comum nem igual "
            "ao e-mail ou ao nome. O serviço grava só o hash."
        ),
        examples=["uma-frase-de-exemplo"],
    )
    telefone: TextoOpcional = Field(
        max_length=32,
        default=None,
        description="Telefone, como texto.",
        examples=["11900000000"],
    )
    pais_onde_mora: TextoOpcional = Field(
        max_length=80,
        default=None,
        description="País em que a pessoa mora.",
        examples=["Brasil"],
    )
    caminho_da_foto: TextoOpcional = Field(
        max_length=500,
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

    @field_validator("senha")
    @classmethod
    def _senha_forte_o_bastante(cls, valor: str, info: ValidationInfo) -> str:
        if not senha_aceita_no_cadastro(valor, info.data.get("email"), info.data.get("nome_completo")):
            raise PydanticCustomError("senha_fraca", "senha muito comum ou previsível")
        return valor

    @field_validator("caminho_da_foto")
    @classmethod
    def _foto_segura(cls, valor: str | None) -> str | None:
        return caminho_da_foto_seguro(valor)


class AtualizacaoDeUsuario(EsquemaAtualizacao):
    """Perfil editável. Campo ausente conserva o valor; nulo só entra se a coluna aceita."""

    nome_completo: str | None = Field(
        max_length=120,
        default=None,
        min_length=1,
        description="Nome da pessoa. Nulo não substitui o nome gravado.",
        examples=["Pessoa de exemplo"],
    )
    email: str | None = Field(
        max_length=254,
        default=None,
        description="E-mail da conta. Nulo não substitui o e-mail gravado.",
        examples=["pessoa@exemplo.com"],
    )
    telefone: TextoOpcional = Field(
        max_length=32,
        default=None,
        description="Telefone. Ausente conserva; vazio ou nulo apaga.",
        examples=["11900000000"],
    )
    pais_onde_mora: TextoOpcional = Field(
        max_length=80,
        default=None,
        description="País. Ausente conserva; vazio ou nulo apaga.",
        examples=["Brasil"],
    )
    caminho_da_foto: TextoOpcional = Field(
        max_length=500,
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

    @field_validator("caminho_da_foto")
    @classmethod
    def _foto_segura(cls, valor: str | None) -> str | None:
        return caminho_da_foto_seguro(valor)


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
    # Interno: o token confere esta versão; nunca sai no JSON.
    versao_do_token: int = Field(default=0, exclude=True)


class CredenciaisDeAcesso(ModeloApi):
    """E-mail e senha para entrar. O hash não entra neste corpo."""

    email: str = Field(
        description="E-mail da conta. A comparação sem maiúsculas fica no serviço.",
        examples=["pessoa@exemplo.com"],
    )
    senha: str = Field(
        min_length=8,
        max_length=128,
        description="Senha digitada, de 8 a 128 caracteres. Não volta na resposta. Não passa pela política de senhas comuns.",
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
