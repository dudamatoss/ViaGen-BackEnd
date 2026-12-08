"""Contratos da hospedagem do dia, dos aeroportos e dos trechos extras (Tarefa 12, etapa 1).

Tudo aditivo: cliente antigo ignora os campos novos. `id_google` é o place_id do Google, nunca o identificador interno.
"""

from datetime import datetime

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.lugar import Latitude, Longitude
from app.esquemas.tipos import Horario, Identificador


class LugarDoRoteiro(EsquemaSaida):
    id: Identificador
    id_google: str = Field(description="Place ID do Google. Não é o identificador interno.")
    nome_do_lugar: str
    endereco_completo: str | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    cidade: str | None = None
    pais: str | None = None


class PontoDoDia(EsquemaSaida):
    """Origem ou destino de um dia. Hospedagem e aeroporto sempre têm coordenada (senão o objeto é nulo)."""

    tipo: str = Field(description="hospedagem, aeroporto_de_chegada, aeroporto_de_saida ou atividade.")
    nome: str
    endereco: str | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    id_google: str | None = None
    id_da_parada: Identificador | None = None
    numero_do_dia_da_parada: int | None = Field(
        default=None, description="Só na hospedagem: dia onde está a parada de hotel."
    )


class SituacaoDoTrechoSaida(EsquemaSaida):
    """Situação de um trecho do dia, em campo PARALELO ao trecho: o trecho em si só existe quando `calculado` (T17).

    `calculado` (medida válida para o plano atual), `sem_dados` (o plano prevê o trecho e não há medida) ou `desatualizado`
    (há medida gravada que não vale mais: o valor antigo nunca é devolvido). `motivo`: nao_calculado, pontos_mudaram,
    ordem_mudou ou limite_de_paradas.
    """

    situacao: str
    motivo: str | None = None


class SituacaoDoDeslocamento(SituacaoDoTrechoSaida):
    """Situação do trecho entre a parada e a próxima atividade da rota (`id_chegada`)."""

    id_chegada: Identificador


class TrechoExtra(EsquemaSaida):
    """Trecho `chegada` (aeroporto → hotel, dia 1), `ida` (início do dia) ou `retorno` (fim do dia). A polilinha só vem no cálculo do dia."""

    papel: str
    origem: PontoDoDia
    destino: PontoDoDia
    transporte: str | None = None
    distancia_em_metros: int | None = None
    tempo_em_segundos: int | None = None
    calculado_em: datetime | None = None
    polilinha: str | None = None


class AeroportoDaViagem(EsquemaSaida):
    lugar: LugarDoRoteiro
    hora: Horario | None = Field(default=None, description="Nula quando a pessoa não informou. Nunca presumida.")
    antecedencia_em_minutos: int | None = Field(default=None, description="Só no aeroporto de saída.")
    antecedencia_e_padrao: bool | None = Field(default=None, description="Só no aeroporto de saída.")


class HospedagemDoDia(EsquemaSaida):
    id_da_parada: Identificador
    numero_do_dia_da_parada: int
    nome: str
    endereco: str | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    id_google: str | None = None
    origem: str = Field(description="sugerida ou informada. Nulo no banco vale sugerida.")
    e_sugestao: bool


class ParadaDaHospedagem(EsquemaSaida):
    id: Identificador
    numero_do_dia: int
    ordem_no_dia: int
    nome: str


class DestinoDaHospedagem(EsquemaSaida):
    ordem_do_destino: int
    nome_destino: str
    cidade: str | None = None


class HospedagemDoRoteiro(EsquemaSaida):
    """Uma parada de hospedagem do roteiro (para "Informações gerais" do PDF)."""

    destino: DestinoDaHospedagem | None = None
    parada: ParadaDaHospedagem
    lugar: LugarDoRoteiro | None = Field(default=None, description="Nulo: hotel sem local confirmado.")
    origem: str
    e_sugestao: bool
    dias: list[int] = Field(
        default_factory=list,
        description="Números dos dias em que este hotel vale (período contíguo, ordenado). `parada` é a 1ª ocorrência dele.",
    )


class DestinoSemHospedagem(EsquemaSaida):
    """Tarefa 20: bloco de um destino com pernoite e sem nenhuma hospedagem no roteiro."""

    ordem_do_destino: int
    nome_destino: str
    cidade: str | None = None
    dias: list[int] = Field(description="Dias do bloco (contíguos, ordenados).")
