"""Contratos da parada.

O dia chega pelo serviço. A ordem vem no pedido; o schema não numera.
O lugar, quando vem, é só o identificador. Os dois relógios não são
comparados entre si. O horário de visita gravado é o código do CHECK.
"""

from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import Horario, Identificador, InteiroPositivo, TextoOpcional

# Tipo e conteúdo da parada (Tarefa 9, migration 2026-11-18). Todos opcionais: parada antiga fica nula.
TipoDaParada = Literal["atracao", "restaurante", "hospedagem", "deslocamento", "chegada", "livre"]
TIPOS_DA_PARADA: tuple[str, ...] = (
    "atracao",
    "restaurante",
    "hospedagem",
    "deslocamento",
    "chegada",
    "livre",
)
# Tipos que representam um estabelecimento ou atração visitável: precisam de lugar confirmado.
TIPOS_COM_LUGAR: frozenset[str] = frozenset({"atracao", "restaurante", "hospedagem"})
# Nunca têm lugar nem marcador: chegada, deslocamento e tempo livre. Fonte única (identificação e geração).
TIPOS_SEM_LUGAR: frozenset[str] = frozenset({"deslocamento", "chegada", "livre"})
LIMITE_ATIVIDADE = 200
LIMITE_DESCRICAO = 2000
LIMITE_DESTAQUES = 8
LIMITE_DICAS = 6
_DESTAQUE = Annotated[str, Field(min_length=1, max_length=200)]
_DICA = Annotated[str, Field(min_length=1, max_length=300)]
_VISITA = frozenset(
    {
        "ainda_nao_verificado",
        "horario_desconhecido",
        "dentro_do_horario",
        "fora_do_horario",
    }
)


def _recusar_nulo(valor: object, codigo: str) -> object:
    if valor is None:
        raise PydanticCustomError(codigo, "tipo inválido")
    return valor


def _visita(valor: object) -> str:
    if isinstance(valor, str):
        codigo = valor.strip()
        if codigo in _VISITA:
            return codigo
    raise PydanticCustomError("literal_error", "valor não permitido")


class CadastroDeParada(EsquemaCadastro):
    """Parada nova. Sem código de visita, ela ainda não foi verificada."""

    ordem_no_dia: InteiroPositivo = Field(
        le=200,
        description="Posição no dia. O CHECK exige maior que zero.",
        examples=[1],
    )
    nome_da_parada: str = Field(
        max_length=200,
        min_length=1,
        description="Nome da atividade. Não fica em branco.",
        examples=["Museu"],
    )
    cidade: str = Field(
        max_length=120,
        min_length=1,
        description="Cidade da parada. Não fica em branco.",
        examples=["Paris"],
    )
    pais: str = Field(
        max_length=120,
        min_length=1,
        description="País da parada. Não fica em branco.",
        examples=["França"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar já cadastrado. A existência fica no serviço.",
    )
    hora_de_inicio: Horario | None = Field(
        default=None,
        description="Relógio do destino, sem fuso.",
    )
    hora_de_fim: Horario | None = Field(
        default=None,
        description="Relógio do destino, sem fuso.",
    )
    horario_visita: str = Field(
        default="ainda_nao_verificado",
        description="Código do CHECK. Ausente fica ainda_nao_verificado.",
        examples=["ainda_nao_verificado"],
    )
    comentario: TextoOpcional = Field(
        max_length=1000,
        default=None,
        description="Comentário opcional. Vazio fica nulo.",
        examples=["fila curta"],
    )
    tipo_da_parada: TipoDaParada | None = Field(
        default=None,
        description="Tipo da atividade. Ausente fica nulo.",
        examples=["restaurante"],
    )
    atividade_principal: TextoOpcional = Field(
        max_length=LIMITE_ATIVIDADE,
        default=None,
        description="O que a pessoa fará, em uma frase. Vazio fica nulo.",
        examples=["Provar a moqueca capixaba"],
    )
    descricao: TextoOpcional = Field(
        max_length=LIMITE_DESCRICAO,
        default=None,
        description="Explicação específica do local. Vazio fica nulo.",
    )
    destaques: list[_DESTAQUE] | None = Field(
        default=None,
        max_length=LIMITE_DESTAQUES,
        description="Pontos que vale conhecer. Até 8 itens. Ausente fica nulo.",
    )
    dicas: list[_DICA] | None = Field(
        default=None,
        max_length=LIMITE_DICAS,
        description="Como aproveitar melhor. Até 6 itens. Ausente fica nulo.",
    )

    @field_validator("horario_visita", mode="before")
    @classmethod
    def _visita_informada(cls, valor: object) -> str:
        return _visita(valor)


class AtualizacaoDeParada(EsquemaAtualizacao):
    """Dados editáveis. O dia de origem fica de fora."""

    ordem_no_dia: InteiroPositivo | None = Field(
        le=200,
        default=None,
        description="Posição no dia. Nulo não substitui a gravada.",
        examples=[1],
    )
    nome_da_parada: str | None = Field(
        max_length=200,
        default=None,
        min_length=1,
        description="Nome da atividade. Nulo não substitui o gravado.",
        examples=["Museu"],
    )
    cidade: str | None = Field(
        max_length=120,
        default=None,
        min_length=1,
        description="Cidade. Nulo não substitui a gravada.",
        examples=["Paris"],
    )
    pais: str | None = Field(
        max_length=120,
        default=None,
        min_length=1,
        description="País. Nulo não substitui o gravado.",
        examples=["França"],
    )
    id_lugar: Identificador | None = Field(
        default=None,
        description="Lugar. Ausente conserva; nulo apaga.",
    )
    hora_de_inicio: Horario | None = Field(
        default=None,
        description="Início. Ausente conserva; nulo apaga.",
    )
    hora_de_fim: Horario | None = Field(
        default=None,
        description="Fim. Ausente conserva; nulo apaga.",
    )
    horario_visita: str | None = Field(
        default=None,
        description="Código do CHECK. Ausente conserva; nulo é recusado.",
        examples=["dentro_do_horario"],
    )
    comentario: TextoOpcional = Field(
        max_length=1000,
        default=None,
        description="Comentário. Ausente conserva; vazio ou nulo apaga.",
        examples=["fila curta"],
    )
    tipo_da_parada: TipoDaParada | None = Field(
        default=None,
        description="Tipo da atividade. Ausente conserva; nulo apaga.",
        examples=["restaurante"],
    )
    atividade_principal: TextoOpcional = Field(
        max_length=LIMITE_ATIVIDADE,
        default=None,
        description="O que a pessoa fará, em uma frase. Ausente conserva; vazio ou nulo apaga.",
        examples=["Provar a moqueca capixaba"],
    )
    descricao: TextoOpcional = Field(
        max_length=LIMITE_DESCRICAO,
        default=None,
        description="Explicação específica do local. Ausente conserva; vazio ou nulo apaga.",
    )
    destaques: list[_DESTAQUE] | None = Field(
        default=None,
        max_length=LIMITE_DESTAQUES,
        description="Pontos que vale conhecer. Até 8 itens. Ausente conserva; nulo apaga.",
    )
    dicas: list[_DICA] | None = Field(
        default=None,
        max_length=LIMITE_DICAS,
        description="Como aproveitar melhor. Até 6 itens. Ausente conserva; nulo apaga.",
    )

    @field_validator("ordem_no_dia", mode="before")
    @classmethod
    def _ordem_informada(cls, valor: object) -> object:
        return _recusar_nulo(valor, "int_type")

    @field_validator("nome_da_parada", "cidade", "pais", mode="before")
    @classmethod
    def _texto_informado(cls, valor: object) -> object:
        return _recusar_nulo(valor, "string_type")

    @field_validator("horario_visita", mode="before")
    @classmethod
    def _visita_informada(cls, valor: object) -> str:
        return _visita(valor)


class ParadaSaida(EsquemaSaida):
    """Parada devolvida. Não inclui dia, lugar nem trajeto."""

    id: Identificador
    id_do_dia: Identificador = Field(description="Dia a que a parada pertence.")
    ordem_no_dia: int
    id_lugar: Identificador | None
    nome_da_parada: str
    cidade: str
    pais: str
    hora_de_inicio: Horario | None
    hora_de_fim: Horario | None
    horario_visita: str
    comentario: str | None
    tipo_da_parada: TipoDaParada | None = None
    atividade_principal: str | None = None
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None
    origem_da_hospedagem: str | None = Field(
        default=None,
        description="Só em parada de hospedagem: sugerida ou informada (nulo no banco vale sugerida). Não é aceito na escrita.",
    )
