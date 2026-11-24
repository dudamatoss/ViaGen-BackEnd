"""Contratos do cálculo de deslocamento. A linha do mapa não entra no banco."""

from typing import Any

from pydantic import Field

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.hospedagem import PontoDoDia, TrechoExtra
from app.esquemas.tipos import Identificador, Instante
from app.esquemas.trajeto import TrajetoSaida

_OBSOLETO = "Obsoleto. Aceito e ignorado: o deslocamento é sempre calculado em carro."


class _PedidoDeCalculo(EsquemaCadastro):
    transporte: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)
    evitar_pedagios: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)
    partida: Any = Field(default=None, exclude=True, deprecated=True, description=_OBSOLETO)


class PedidoDeTrecho(_PedidoDeCalculo):
    """Duas paradas seguidas do mesmo dia."""

    id_saida: Identificador
    id_chegada: Identificador


class PedidoDoDia(_PedidoDeCalculo):
    """Todas as paradas consecutivas do dia, na ordem já gravada."""


class TrechoCalculado(EsquemaSaida):
    """Medida gravada. A polilinha do trecho volta no cálculo do trecho e do dia e não é persistida."""

    transporte: str
    distancia_em_metros: int
    tempo_em_segundos: int
    polilinha: str | None = None
    trajeto: TrajetoSaida


class CalculoDoDia(EsquemaSaida):
    """Trechos que a Routes API confirmou, na ordem do dia.

    Par consecutivo sem coordenada nas duas pontas não entra na lista
    e não é gravado como trajeto.
    """

    trechos: list[TrechoCalculado]
    # Tarefa 12 (aditivo): início e fim do dia pela regra R2 e os trechos extras (com polilinha, que não é gravada).
    origem_do_dia: PontoDoDia | None = None
    destino_do_dia: PontoDoDia | None = None
    inicio_do_dia_motivo: str | None = None
    fim_do_dia_motivo: str | None = None
    trecho_de_ida: TrechoExtra | None = None
    trecho_de_retorno: TrechoExtra | None = None
    avisos: list[str] = Field(default_factory=list)


class ParadaSemLocalizacao(EsquemaSaida):
    """Parada que exige estabelecimento e não tem local gravado (a identificação já falhou)."""

    id: Identificador
    nome: str
    ordem_no_dia: int
    motivo: str = "sem_local_confirmado"


class ParadaAIdentificar(EsquemaSaida):
    """Parada que exige estabelecimento, ainda sem local, cuja identificação ainda não falhou.

    O cálculo tenta identificá-la no clique (identificação no Google, já existente no produto).
    """

    id: Identificador
    nome: str
    ordem_no_dia: int


class DisponibilidadeDoDia(EsquemaSaida):
    """O que as ações de deslocamento podem fazer no dia, calculado só com o que o banco já tem.

    `parcial` é verdadeiro quando a ação possível não cobre todas as paradas. `motivo` é a frase legível
    para o cliente exibir de forma discreta. Paradas sem estabelecimento (chegada, livre, deslocamento)
    nunca bloqueiam.
    """

    id_do_dia: Identificador
    numero_do_dia: int
    pode_calcular: bool
    pode_propor: bool
    parcial: bool = False
    codigo_calcular: str | None = None
    codigo_propor: str | None = None
    motivo: str | None = None
    trechos_possiveis: int = 0
    segmentos_otimizaveis: int = 0
    paradas_a_identificar: list[ParadaAIdentificar] = Field(default_factory=list)
    paradas_sem_localizacao: list[ParadaSemLocalizacao] = Field(default_factory=list)
    trechos_extras_previstos: list[str] = Field(
        default_factory=list,
        description="`ida` e/ou `retorno` que o cálculo vai medir a mais (hospedagem ou aeroporto). Vazio quando não se aplica.",
    )


class DisponibilidadeDaProposta(EsquemaSaida):
    """Disponibilidade de todos os dias da proposta, na ordem do dia."""

    dias: list[DisponibilidadeDoDia]
