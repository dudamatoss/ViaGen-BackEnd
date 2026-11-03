"""Contratos da viagem.

O banco grava o código da faixa. O rótulo listado no dicionário entra
neste contrato e sai como esse código. O dono chega pelo serviço.
Destino, proposta, conversa e geração ficam fora daqui.
"""

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Dia, Identificador, Instante, InteiroPositivo, TextoOpcional

_FAIXAS = {
    "nao_definido": "nao_definido",
    "Ainda não defini": "nao_definido",
    "ate_3000": "ate_3000",
    "até 3.000": "ate_3000",
    "de_3000_a_5000": "de_3000_a_5000",
    "3.000 a 5.000": "de_3000_a_5000",
    "de_5000_a_8000": "de_5000_a_8000",
    "5.000 a 8.000": "de_5000_a_8000",
    "de_8000_a_12000": "de_8000_a_12000",
    "8.000 a 12.000": "de_8000_a_12000",
    "acima_12000": "acima_12000",
    "acima de 12.000": "acima_12000",
}


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


def _faixa(valor: object) -> object:
    valor = _recusar_nulo(valor, "literal_error")
    if not isinstance(valor, str):
        raise PydanticCustomError("literal_error", "valor não permitido")
    try:
        return _FAIXAS[valor.strip()]
    except KeyError:
        raise PydanticCustomError("literal_error", "valor não permitido") from None


def _moeda(valor: object) -> object:
    valor = _recusar_nulo(valor, "literal_error")
    if isinstance(valor, str):
        valor = valor.strip()
    if valor == "BRL":
        return "BRL"
    raise PydanticCustomError("literal_error", "valor não permitido")


class CadastroDeViagem(EsquemaCadastro):
    """Viagem que a pessoa abre. O dono vem do serviço, não deste corpo."""

    local_de_partida: str = Field(
        min_length=1,
        description="Texto da partida. Não fica em branco.",
        examples=["São Paulo"],
    )
    id_lugar_partida: Identificador | None = Field(
        default=None,
        description="Lugar já reconhecido. A existência fica no serviço.",
    )
    quantidade_de_dias: InteiroPositivo = Field(
        description="Duração em dias, maior que zero.",
        examples=[4],
    )
    quantidade_de_viajantes: InteiroPositivo = Field(
        description="Quantidade de pessoas, maior que zero.",
        examples=[2],
    )
    data_de_inicio: Dia = Field(description="Dia de início, sem hora.")
    faixa_de_orcamento: str = Field(
        description="Faixa gravada. Aceita o código do CHECK ou o rótulo do dicionário.",
        examples=["ate_3000"],
    )
    moeda: str = Field(
        default="BRL",
        min_length=3,
        max_length=3,
        description="Código de três letras. Neste contrato, BRL.",
        examples=["BRL"],
    )
    atracoes: TextoOpcional = Field(
        default=None,
        description="Atrações pedidas. Vazio fica nulo.",
        examples=["museus"],
    )
    observacoes: TextoOpcional = Field(
        default=None,
        description="Observações livres. Vazio fica nulo.",
        examples=["sem escada"],
    )
    link_da_imagem_de_capa: TextoOpcional = Field(
        default=None,
        description="Endereço da imagem do cartão. Vazio fica nulo.",
        examples=["https://exemplo.test/capa"],
    )
    resumo_do_roteiro: TextoOpcional = Field(
        default=None,
        description="Texto curto do cartão. Vazio fica nulo.",
        examples=["Quatro dias na cidade"],
    )

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _normalizar_faixa(cls, valor: object) -> object:
        return _faixa(valor)

    @field_validator("moeda", mode="before")
    @classmethod
    def _restringir_moeda(cls, valor: object) -> object:
        return _moeda(valor)


class AtualizacaoDeViagem(EsquemaAtualizacao):
    """Pedido editável. Campo ausente conserva; nulo só entra se a coluna aceita."""

    local_de_partida: str | None = Field(
        default=None,
        min_length=1,
        description="Texto da partida. Nulo não substitui o gravado.",
        examples=["São Paulo"],
    )
    id_lugar_partida: Identificador | None = Field(
        default=None,
        description="Lugar da partida. Ausente conserva; nulo apaga.",
    )
    quantidade_de_dias: InteiroPositivo | None = Field(
        default=None,
        description="Duração em dias. Nulo não substitui o gravado.",
        examples=[4],
    )
    quantidade_de_viajantes: InteiroPositivo | None = Field(
        default=None,
        description="Quantidade de pessoas. Nulo não substitui o gravado.",
        examples=[2],
    )
    data_de_inicio: Dia | None = Field(
        default=None,
        description="Dia de início. Nulo não substitui o gravado.",
    )
    faixa_de_orcamento: str | None = Field(
        default=None,
        description="Faixa gravada. Nulo não substitui a gravada.",
        examples=["ate_3000"],
    )
    moeda: str = Field(
        default="BRL",
        min_length=3,
        max_length=3,
        description="Código de três letras. Ausente permanece BRL neste contrato.",
        examples=["BRL"],
    )
    atracoes: TextoOpcional = Field(
        default=None,
        description="Atrações. Ausente conserva; vazio ou nulo apaga.",
        examples=["museus"],
    )
    observacoes: TextoOpcional = Field(
        default=None,
        description="Observações. Ausente conserva; vazio ou nulo apaga.",
        examples=["sem escada"],
    )
    link_da_imagem_de_capa: TextoOpcional = Field(
        default=None,
        description="Imagem do cartão. Ausente conserva; vazio ou nulo apaga.",
    )
    resumo_do_roteiro: TextoOpcional = Field(
        default=None,
        description="Resumo do cartão. Ausente conserva; vazio ou nulo apaga.",
    )

    @field_validator("local_de_partida", mode="before")
    @classmethod
    def _local_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "string_type")

    @field_validator("quantidade_de_dias", "quantidade_de_viajantes", mode="before")
    @classmethod
    def _quantidade_informada(cls, valor: object) -> object:
        return _recusar_nulo(valor, "int_type")

    @field_validator("data_de_inicio", mode="before")
    @classmethod
    def _dia_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "date_type")

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _faixa_informada(cls, valor: object) -> object:
        return _faixa(valor)

    @field_validator("moeda", mode="before")
    @classmethod
    def _moeda_informada(cls, valor: object) -> object:
        return _moeda(valor)


class ViagemSaida(EsquemaSaida):
    """Pedido devolvido. Sem destino, proposta, conversa nem geração."""

    id: Identificador
    id_do_usuario: Identificador = Field(description="Conta dona da viagem.")
    local_de_partida: str
    id_lugar_partida: Identificador | None
    quantidade_de_dias: int
    quantidade_de_viajantes: int
    data_de_inicio: Dia
    faixa_de_orcamento: str
    moeda: str
    atracoes: str | None
    observacoes: str | None
    link_da_imagem_de_capa: str | None
    resumo_do_roteiro: str | None
    data_criacao: Instante
    data_atualizacao: Instante
