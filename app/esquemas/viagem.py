"""Contratos da viagem.

O banco grava o código da faixa. O rótulo listado no dicionário entra
neste contrato e sai como esse código. `orcamento_por_pessoa` só existe
quando a faixa é `personalizado`: é o valor em reais por pessoa, não o
total da viagem. O dono chega pelo serviço. Destino, proposta, conversa
e geração ficam fora daqui.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import (
    Dia,
    Identificador,
    Instante,
    QuantidadeDeDias,
    QuantidadeDeViajantes,
    TextoOpcional,
    dia_na_faixa_ampla,
    dia_na_faixa_de_criacao,
    endereco_https,
)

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
    "ate_1000": "ate_1000",
    "Até R$ 1.000 por pessoa": "ate_1000",
    "de_1000_a_2500": "de_1000_a_2500",
    "R$ 1.000 a R$ 2.500 por pessoa": "de_1000_a_2500",
    "de_2500_a_5000": "de_2500_a_5000",
    "R$ 2.500 a R$ 5.000 por pessoa": "de_2500_a_5000",
    "de_5000_a_10000": "de_5000_a_10000",
    "R$ 5.000 a R$ 10.000 por pessoa": "de_5000_a_10000",
    "acima_10000": "acima_10000",
    "Acima de R$ 10.000 por pessoa": "acima_10000",
    "personalizado": "personalizado",
    "Personalizado": "personalizado",
}
CODIGOS_DE_FAIXA = frozenset(_FAIXAS.values())
_PERSONALIZADO = "personalizado"
_MEIOS = frozenset(
    {
        "carro",
        "a_pe",
        "bicicleta",
        "transporte_publico",
        "aplicativo_ou_taxi",
        "moto",
        "indeciso",
    }
)


def _meio(valor: object) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise PydanticCustomError("string_type", "tipo inválido")
    texto = valor.strip()
    if not texto:
        return None
    if texto not in _MEIOS:
        raise PydanticCustomError("literal_error", "valor inválido")
    return texto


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


def _preparar_valor(valor: object) -> object:
    if valor is None:
        return None
    if isinstance(valor, str):
        return valor.strip()
    if isinstance(valor, bool) or not isinstance(valor, (int, Decimal)):
        raise PydanticCustomError("decimal_type", "tipo inválido")
    return valor


def _canonizar_valor(valor: Decimal | None) -> Decimal | None:
    if valor is None:
        return None
    if not valor.is_finite():
        raise PydanticCustomError("decimal_type", "tipo inválido")
    expoente = valor.as_tuple().exponent
    if not isinstance(expoente, int) or expoente < -2:
        raise PydanticCustomError("decimal_max_places", "valor fora do limite")
    canonico = valor.quantize(Decimal("0.01"))
    if len(canonico.as_tuple().digits) > 12:
        raise PydanticCustomError("decimal_max_digits", "valor fora do limite")
    return canonico


# Os limites ficam no Decimal, dentro da união. Aplicados à união `Decimal | None`, um
# `null` explícito estoura `TypeError` ("Unable to apply constraint 'gt'") e vira 500.
_ValorPositivo = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]

OrcamentoPorPessoa = Annotated[
    _ValorPositivo | None,
    BeforeValidator(_preparar_valor),
    AfterValidator(_canonizar_valor),
    Field(
        description=(
            "Valor em reais por pessoa, em numeric(12, 2). "
            "Obrigatório quando a faixa é personalizado. "
            "Nas outras faixas fica nulo. Não é o total da viagem. "
            "No JSON, chega e sai como texto."
        ),
        examples=["1500.50"],
    ),
]


def _conferir_orcamento(faixa: str | None, valor: Decimal | None, faixa_informada: bool) -> None:
    if not faixa_informada:
        return
    personalizado = faixa == _PERSONALIZADO
    if personalizado and valor is None:
        raise PydanticCustomError("missing", "campo obrigatório")
    if not personalizado and valor is not None:
        raise PydanticCustomError("value_error", "valor inválido")


class CadastroDeViagem(EsquemaCadastro):
    """Viagem que a pessoa abre. O dono vem do serviço, não deste corpo."""

    local_de_partida: str = Field(
        max_length=200,
        min_length=1,
        description="Texto da partida. Não fica em branco.",
        examples=["São Paulo"],
    )
    id_lugar_partida: Identificador | None = Field(
        default=None,
        description="Lugar já reconhecido. A existência fica no serviço.",
    )
    quantidade_de_dias: QuantidadeDeDias = Field(
        description="Duração em dias, maior que zero.",
        examples=[4],
    )
    quantidade_de_viajantes: QuantidadeDeViajantes = Field(
        description="Quantidade de pessoas, maior que zero.",
        examples=[2],
    )
    data_de_inicio: Dia = Field(description="Dia de início, sem hora.")
    faixa_de_orcamento: str = Field(
        description=(
            "Faixa gravada. Aceita o código do CHECK ou o rótulo do dicionário. "
            "personalizado exige orcamento_por_pessoa."
        ),
        examples=["ate_3000"],
    )
    orcamento_por_pessoa: OrcamentoPorPessoa = None
    moeda: str = Field(
        default="BRL",
        min_length=3,
        max_length=3,
        description="Código de três letras. Neste contrato, BRL.",
        examples=["BRL"],
    )
    atracoes: TextoOpcional = Field(
        max_length=2000,
        default=None,
        description="Atrações pedidas. Vazio fica nulo.",
        examples=["museus"],
    )
    observacoes: TextoOpcional = Field(
        max_length=2000,
        default=None,
        description="Observações livres. Vazio fica nulo.",
        examples=["sem escada"],
    )
    meio_de_locomocao: str | None = Field(
        default=None,
        description=(
            "Preferência geral da viagem. Ausente ou vazio fica nulo. "
            "Não é o transporte de um dia."
        ),
        examples=["transporte_publico"],
    )
    evitar_pedagios: bool = Field(
        default=False,
        description=(
            "Quando verdadeiro e o meio for carro, o cálculo de rota evita pedágio. "
            "Não troca o meio escolhido. Ausente fica falso."
        ),
    )
    link_da_imagem_de_capa: TextoOpcional = Field(
        max_length=2048,
        default=None,
        description="Endereço da imagem do cartão. Vazio fica nulo.",
        examples=["https://exemplo.test/capa"],
    )
    resumo_do_roteiro: TextoOpcional = Field(
        max_length=500,
        default=None,
        description="Texto curto do cartão. Vazio fica nulo.",
        examples=["Quatro dias na cidade"],
    )

    @field_validator("data_de_inicio")
    @classmethod
    def _data_de_criacao(cls, valor: date) -> date:
        return dia_na_faixa_de_criacao(valor)

    @field_validator("link_da_imagem_de_capa")
    @classmethod
    def _capa_https(cls, valor: str | None) -> str | None:
        return endereco_https(valor)

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _normalizar_faixa(cls, valor: object) -> object:
        return _faixa(valor)

    @field_validator("moeda", mode="before")
    @classmethod
    def _restringir_moeda(cls, valor: object) -> object:
        return _moeda(valor)

    @field_validator("meio_de_locomocao", mode="before")
    @classmethod
    def _meio_informado(cls, valor: object) -> str | None:
        return _meio(valor)

    @model_validator(mode="after")
    def _orcamento_coerente(self) -> "CadastroDeViagem":
        _conferir_orcamento(self.faixa_de_orcamento, self.orcamento_por_pessoa, True)
        return self


class AtualizacaoDeViagem(EsquemaAtualizacao):
    """Pedido editável. Campo ausente conserva; nulo só entra se a coluna aceita."""

    local_de_partida: str | None = Field(
        max_length=200,
        default=None,
        min_length=1,
        description="Texto da partida. Nulo não substitui o gravado.",
        examples=["São Paulo"],
    )
    id_lugar_partida: Identificador | None = Field(
        default=None,
        description="Lugar da partida. Ausente conserva; nulo apaga.",
    )
    quantidade_de_dias: QuantidadeDeDias | None = Field(
        default=None,
        description="Duração em dias. Nulo não substitui o gravado.",
        examples=[4],
    )
    quantidade_de_viajantes: QuantidadeDeViajantes | None = Field(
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
        description=(
            "Faixa gravada. Nulo não substitui a gravada. "
            "personalizado, no mesmo pedido, exige orcamento_por_pessoa."
        ),
        examples=["ate_3000"],
    )
    orcamento_por_pessoa: OrcamentoPorPessoa = None
    moeda: str = Field(
        default="BRL",
        min_length=3,
        max_length=3,
        description="Código de três letras. Ausente permanece BRL neste contrato.",
        examples=["BRL"],
    )
    atracoes: TextoOpcional = Field(
        max_length=2000,
        default=None,
        description="Atrações. Ausente conserva; vazio ou nulo apaga.",
        examples=["museus"],
    )
    observacoes: TextoOpcional = Field(
        max_length=2000,
        default=None,
        description="Observações. Ausente conserva; vazio ou nulo apaga.",
        examples=["sem escada"],
    )
    meio_de_locomocao: str | None = Field(
        default=None,
        description="Preferência geral. Ausente conserva; vazio ou nulo apaga.",
        examples=["carro"],
    )
    evitar_pedagios: bool | None = Field(
        default=None,
        description="Ausente conserva. Verdadeiro pede rota de carro sem pedágio.",
    )
    link_da_imagem_de_capa: TextoOpcional = Field(
        max_length=2048,
        default=None,
        description="Imagem do cartão. Ausente conserva; vazio ou nulo apaga.",
    )
    resumo_do_roteiro: TextoOpcional = Field(
        max_length=500,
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

    @field_validator("data_de_inicio")
    @classmethod
    def _data_na_faixa(cls, valor: date) -> date:
        return dia_na_faixa_ampla(valor)

    @field_validator("link_da_imagem_de_capa")
    @classmethod
    def _capa_https(cls, valor: str | None) -> str | None:
        return endereco_https(valor)

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _faixa_informada(cls, valor: object) -> object:
        return _faixa(valor)

    @field_validator("moeda", mode="before")
    @classmethod
    def _moeda_informada(cls, valor: object) -> object:
        return _moeda(valor)

    @field_validator("meio_de_locomocao", mode="before")
    @classmethod
    def _meio_informado(cls, valor: object) -> str | None:
        return _meio(valor)

    @field_validator("evitar_pedagios", mode="before")
    @classmethod
    def _pedagio_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "bool_type")

    @model_validator(mode="after")
    def _orcamento_coerente(self) -> "AtualizacaoDeViagem":
        faixa_informada = "faixa_de_orcamento" in self.model_fields_set
        valor_informado = "orcamento_por_pessoa" in self.model_fields_set
        if valor_informado and not faixa_informada:
            raise PydanticCustomError("value_error", "valor inválido")
        _conferir_orcamento(self.faixa_de_orcamento, self.orcamento_por_pessoa, faixa_informada)
        return self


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
    orcamento_por_pessoa: Decimal | None = Field(
        description="Valor em reais por pessoa. Nulo quando a faixa não é personalizado.",
        examples=["1500.50"],
    )
    moeda: str
    atracoes: str | None
    observacoes: str | None
    meio_de_locomocao: str | None = Field(
        default=None,
        description="Preferência geral da viagem. Nulo nas viagens anteriores.",
        examples=["a_pe"],
    )
    evitar_pedagios: bool = Field(
        default=False,
        description="Preferência gravada. Falso nas viagens anteriores a esta coluna.",
    )
    link_da_imagem_de_capa: str | None
    resumo_do_roteiro: str | None
    data_criacao: Instante
    data_atualizacao: Instante
