"""Contratos da mensagem.

A conversa chega pelo serviço. A ordem também: o cadastro não escolhe a
posição e a atualização não a troca. `quem_escreveu` é o código do CHECK.
A geração, quando vem no cadastro, é só o identificador. O vínculo fica
em `geracoes.id_mensagem`.
"""

from datetime import date
from typing import Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Identificador, Instante

_QUEM = frozenset({"usuario", "assistente"})


def _quem(valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in _QUEM:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


class CadastroDeMensagem(EsquemaCadastro):
    """Fala nova. A ordem e o horário de envio ficam com o serviço."""

    quem_escreveu: str = Field(
        description="Quem escreveu. Código do CHECK: usuario ou assistente.",
        examples=["usuario"],
    )
    texto_da_mensagem: str = Field(
        max_length=4000,
        min_length=1,
        description="Texto exibido no chat. Não fica em branco. Até 4000 caracteres (a coluna não tem teto).",
        examples=["Olá"],
    )
    id_da_geracao: Identificador | None = Field(
        default=None,
        description="Tentativa já gravada na mesma viagem. Ausente não liga geração.",
    )

    @field_validator("quem_escreveu", mode="before")
    @classmethod
    def _remetente(cls, valor: object) -> str:
        return _quem(valor)


class AtualizacaoDeMensagem(EsquemaAtualizacao):
    """Remetente e texto. A conversa, a ordem, o envio e a geração ficam de fora."""

    quem_escreveu: str | None = Field(
        default=None,
        description="Quem escreveu. Ausente conserva; nulo é recusado.",
        examples=["assistente"],
    )
    texto_da_mensagem: str | None = Field(
        max_length=4000,
        default=None,
        min_length=1,
        description="Texto exibido. Ausente conserva; nulo é recusado.",
        examples=["Certo"],
    )

    @field_validator("quem_escreveu", mode="before")
    @classmethod
    def _remetente(cls, valor: object) -> str:
        return _quem(valor)

    @field_validator("texto_da_mensagem", mode="before")
    @classmethod
    def _texto_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "string_type")


class FonteDaMensagem(EsquemaSaida):
    """Fonte (link https) que acompanha a fala do assistente. O servidor revalida o `https` ao ler (Tarefa 17)."""

    titulo: str
    url: str
    origem: Literal["google_maps", "web", "mapa_do_lugar"] = "web"
    oficial: bool = False  # T20: aditivo; mensagem antiga lê falso


class MensagemSaida(EsquemaSaida):
    """Mensagem devolvida. Não inclui a conversa nem a geração."""

    id: Identificador
    id_da_conversa: Identificador = Field(description="Conversa a que a mensagem pertence.")
    ordem_da_mensagem: int
    quem_escreveu: str
    texto_da_mensagem: str
    data_envio: Instante = Field(description="Momento em que a mensagem foi gravada.")
    fontes: list[FonteDaMensagem] = Field(
        default_factory=list,
        max_length=3,
        description="Links que acompanham a fala do assistente (Tarefa 17, aditivo). Vazia na fala sem fonte e na do usuário.",
    )
    fontes_consultadas_em: date | None = Field(
        default=None, description="Data (AAAA-MM-DD, do servidor) em que as fontes foram obtidas. Nula sem fontes."
    )
