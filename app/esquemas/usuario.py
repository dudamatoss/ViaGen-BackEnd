"""Contratos da conta.

Cadastro, atualização, login e saída são classes distintas. A senha digitada
entra no cadastro e no login. O hash não entra em contrato nenhum. Unicidade
do e-mail e posse da conta ficam no serviço.
"""

import re
from typing import Literal

from pydantic import Field, ValidationInfo, field_validator, model_validator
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
    data_aceite_termos: Instante | None = Field(
        default=None,
        description=(
            "Campo antigo, aceito só na transição (B1) e **ignorado**: o servidor grava a própria hora. "
            "A presença dele vale como aceite. Sai no Lote H."
        ),
        examples=["2026-11-03T19:00:00Z"],
    )
    aceitou_termos: bool | None = Field(
        default=None,
        description=(
            "`true` quando a pessoa marcou o aceite dos termos. A hora gravada é a do servidor. "
            "Na transição, pode ser trocado por `data_aceite_termos`; `false` é recusado."
        ),
        examples=[True],
    )
    versao_dos_termos: str | None = Field(
        default=None,
        pattern=r"^[0-9A-Za-z._-]{1,40}$",
        description=(
            "Versão dos termos exibida à pessoa. Precisa ser igual à vigente; senão 422. "
            "Ausente na transição grava a vigente."
        ),
        examples=["2026-11-17.1"],
    )

    @field_validator("email", mode="before")
    @classmethod
    def _formato_do_email(cls, valor: object) -> object:
        return _email(valor)

    @model_validator(mode="after")
    def _exigir_o_aceite(self) -> "CadastroDeUsuario":
        """B1: vale `aceitou_termos: true` ou, na transição, a presença de `data_aceite_termos`.

        O erro tem tipo próprio (`aceite_obrigatorio`); `app/erros.py` o aponta para o campo
        `aceitou_termos` em vez de `corpo` (O1).
        """

        if self.aceitou_termos is False or (self.aceitou_termos is None and self.data_aceite_termos is None):
            raise PydanticCustomError("aceite_obrigatorio", "valor inválido")
        return self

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
    senha_atual: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description=(
            "Senha atual. Exigida só quando `email` difere do atual; nunca é gravada nem devolvida. "
            "Ausente nesse caso: 422; errada: 403 `senha_atual_incorreta`."
        ),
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
    versao_dos_termos: str = "legado"
    data_criacao: Instante
    data_atualizacao: Instante
    # Interno: o token confere esta versão; nunca sai no JSON.
    versao_do_token: int = Field(default=0, exclude=True)


class UsuarioAtualizado(UsuarioSaida):
    """Resposta do `PATCH` da conta: os dados da conta e, **só quando o e-mail mudou**, o token novo (T14-38).

    Trocar o e-mail derruba as outras sessões (sobe `versao_do_token`, como a troca de senha). O token que o cliente
    já tem deixa de valer; este traz o da sessão atual, que continua aberta. Sem troca de e-mail os três campos vêm nulos.
    """

    token_de_acesso: str | None = Field(
        default=None,
        description="JWT novo da sessão atual. Só vem quando o e-mail mudou; o cliente deve substituí-lo.",
    )
    tipo_do_token: Literal["Bearer"] | None = Field(default=None, description="Esquema do cabeçalho Authorization.")
    expira_em: int | None = Field(default=None, gt=0, description="Validade do token novo, em segundos.")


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


class AlteracaoDeSenha(ModeloApi):
    """Troca de senha: a atual e a nova. A nova segue a política do cadastro (conferida no serviço)."""

    senha_atual: str = Field(min_length=1, max_length=128, description="Senha atual da conta.")
    senha_nova: str = Field(
        min_length=8,
        max_length=128,
        description="Senha nova, de 8 a 128 caracteres, diferente da atual e fora da lista de senhas comuns.",
    )


class ExclusaoDeConta(ModeloApi):
    """Exclusão da própria conta: pede a senha atual."""

    senha_atual: str = Field(min_length=1, max_length=128, description="Senha atual da conta.")
