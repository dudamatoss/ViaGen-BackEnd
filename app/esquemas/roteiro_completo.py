"""Leitura agregada de uma proposta para o PDF (Tarefa 11, B12): dias, paradas, lugar e trajeto numa resposta.

Só leitura. Não inclui identificador da conta, capa nem datas de auditoria. O `id_google` do lugar é o place_id do
Google (não é o identificador interno).
"""

from decimal import Decimal

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.pendencia import Conflito
from app.esquemas.hospedagem import (
    DestinoSemHospedagem,
    AeroportoDaViagem,
    HospedagemDoDia,
    HospedagemDoRoteiro,
    LugarDoRoteiro,
    PontoDoDia,
    SituacaoDoDeslocamento,
    SituacaoDoTrechoSaida,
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
    deslocamento: DeslocamentoDoRoteiro | None = None  # só quando o trecho está `calculado` (T17)
    situacao_do_deslocamento: SituacaoDoDeslocamento | None = Field(
        default=None, description="Situação do trecho até a próxima atividade da rota (calculado, sem_dados ou desatualizado)."
    )
    origem_da_hospedagem: str | None = Field(
        default=None,
        description="Só em parada de hospedagem: sugerida ou informada (nulo no banco vale sugerida).",
    )
    origem: str | None = Field(
        default=None,
        description="T18, derivado: `solicitado_pelo_cliente` (ponto escolhido em Pontos turísticos) ou `sugerido_pelo_viagen`; nulo em hospedagem, chegada, deslocamento, livre e dado antigo.",
    )
    obrigatoria: bool = Field(default=False, description="T18, derivado: ponto escolhido pela pessoa; não sai sem confirmação.")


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
    trecho_de_chegada: TrechoExtra | None = Field(default=None, description="Só no dia 1 com aeroporto de chegada e hotel: aeroporto → hotel. Só quando calculado.")
    trecho_de_ida: TrechoExtra | None = None
    trecho_de_retorno: TrechoExtra | None = None
    situacao_dos_trechos_extras: dict[str, SituacaoDoTrechoSaida] = Field(
        default_factory=dict,
        description="Situação de cada trecho extra que o plano prevê (`chegada`, `ida`, `retorno`). O trecho em si só vem quando `calculado`.",
    )
    recalculavel: bool = Field(
        default=False,
        description="Há trecho desatualizado ou ainda não calculado e dá para calcular (dados suficientes, sem passar do limite). Só informa o botão manual; o recálculo automático vem de `dias_desatualizados` da execução.",
    )
    situacao_dos_deslocamentos: str | None = Field(
        default=None,
        description="Resumo do dia: desatualizado > sem_dados > calculado. Nulo quando o dia não prevê trecho nenhum.",
    )
    assinatura_da_rota: str | None = Field(
        default=None,
        description="Impressão digital opaca da rota do dia (16 hex). O cliente só a compara com a do cálculo que guardou.",
    )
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
    destinos_sem_hospedagem: list[DestinoSemHospedagem] = Field(
        default_factory=list, description="T20: destinos (blocos de dias) com pernoite e sem hospedagem. Derivado, sem gravar."
    )
    completa: bool | None = Field(
        default=None,
        description="T18, derivado: nenhum local sem lugar válido e nenhum ponto obrigatório fora do roteiro. O FE marca rascunho incompleto (telas e PDF).",
    )
    quantidade_de_pendencias: int = Field(default=0, description="T18: paradas que exigem lugar e ainda não têm lugar válido.")
    conflitos: list[Conflito] = Field(
        default_factory=list,
        description="T18 (v2.3): conflitos persistidos do rascunho (`sem_janela`, `horario_funcionamento`, `distancia`), sem alternativas. `distancia` é informativo.",
    )
