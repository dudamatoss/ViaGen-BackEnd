"""Leitura agregada de uma proposta para o PDF (Tarefa 11, B12): dias, paradas, lugar e trajeto numa resposta.

Só leitura. Não inclui identificador da conta, capa nem datas de auditoria. O `id_google` do lugar é o place_id do
Google (não é o identificador interno).
"""

import uuid
from decimal import Decimal

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.hospedagem import (
    AeroportoDaViagem,
    HospedagemDoDia,
    HospedagemDoRoteiro,
    LugarDoRoteiro,
    PontoDoDia,
    TrechoExtra,
)
from app.esquemas.parada import TipoDaParada
from app.esquemas.tipos import Dia, Horario, Identificador


class ViagemDoRoteiro(EsquemaSaida):
    local_de_partida: str
    quantidade_de_viajantes: int
    data_de_inicio: Dia
    faixa_de_orcamento: str
    orcamento_por_pessoa: Decimal | None = None
    moeda: str
    atracoes: str | None = None
    observacoes: str | None = None
    resumo_do_roteiro: str | None = None
    aeroporto_de_chegada: AeroportoDaViagem | None = None
    aeroporto_de_saida: AeroportoDaViagem | None = None


class DestinoDoRoteiro(EsquemaSaida):
    ordem_do_destino: int
    nome_destino: str
    cidade: str | None = None
    pais: str | None = None
    sigla_do_pais: str | None = None
    quantidade_de_dias: int | None = None


class DeslocamentoDoRoteiro(EsquemaSaida):
    id_chegada: Identificador = Field(description="Parada de destino do trajeto (pode pular paradas sem lugar).")
    transporte: str | None = None
    distancia_em_metros: int | None = None
    tempo_em_segundos: int | None = None


class ParadaDoRoteiro(EsquemaSaida):
    id: Identificador
    ordem_no_dia: int
    nome_da_parada: str
    cidade: str
    pais: str
    hora_de_inicio: Horario | None = None
    hora_de_fim: Horario | None = None
    horario_visita: str
    comentario: str | None = None
    tipo_da_parada: TipoDaParada | None = None
    atividade_principal: str | None = None
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None
    lugar: LugarDoRoteiro | None = None
    deslocamento: DeslocamentoDoRoteiro | None = None
    origem_da_hospedagem: str | None = Field(
        default=None,
        description="Só em parada de hospedagem: sugerida ou informada (nulo no banco vale sugerida).",
    )


class DiaDoRoteiro(EsquemaSaida):
    id: Identificador
    numero_do_dia: int
    data_dia: Dia
    titulo_do_dia: str | None = None
    paradas: list[ParadaDoRoteiro]
    hospedagem_do_dia: HospedagemDoDia | None = None
    origem_do_dia: PontoDoDia | None = None
    destino_do_dia: PontoDoDia | None = None
    inicio_do_dia_motivo: str | None = None
    fim_do_dia_motivo: str | None = None
    trecho_de_ida: TrechoExtra | None = None
    trecho_de_retorno: TrechoExtra | None = None
    avisos: list[str] = Field(default_factory=list, description="Avisos do dia: hotel/aeroporto sem local ou fora da cidade e horários de atividades que se sobrepõem.")


class RoteiroCompleto(EsquemaSaida):
    id_da_viagem: Identificador
    id_da_proposta: Identificador
    numero_da_proposta: int
    status_exibicao: str
    atual: bool
    data_inicio: Dia
    quantidade_de_dias: int
    viagem: ViagemDoRoteiro
    destinos: list[DestinoDoRoteiro]
    dias: list[DiaDoRoteiro]
    hospedagens: list[HospedagemDoRoteiro] = Field(default_factory=list)
