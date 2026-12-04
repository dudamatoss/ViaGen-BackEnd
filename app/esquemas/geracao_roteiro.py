"""Resposta da geração de roteiro.

O corpo não escolhe o dono. A proposta, quando vem, é o rascunho gravado.
`avisos` são ressalvas desta resposta e não são linhas de `avisos_roteiro`.
"""

from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field

from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.pendencia import Ajuste, Conflito, Diagnostico, ObrigatorioSaida, Pendencia
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.parada import TipoDaParada
from app.esquemas.proposta import PropostaSaida
from app.esquemas.tipos import Horario, Identificador


class ParadaGerada(EsquemaSaida):
    """Parada do rascunho. O horário de visita continua sem verificação de mapa."""

    id: Identificador
    id_do_dia: Identificador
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
    origem: Literal["solicitado_pelo_cliente", "sugerido_pelo_viagen"] | None = Field(
        default=None, description="Derivado na leitura (T18): ponto escolhido pela pessoa × sugestão do ViaGen."
    )
    obrigatoria: bool = Field(default=False, description="Ponto escolhido pela pessoa em Pontos turísticos (T18).")


class DiaGerado(EsquemaSaida):
    """Dia do rascunho, com as paradas gravadas nessa resposta."""

    id: Identificador
    numero_do_dia: int
    data_dia: date
    titulo_do_dia: str | None
    paradas: list[ParadaGerada]


class GeracaoDeRoteiroSaida(EsquemaSaida):
    """Tentativa concluída, bloqueada ou falha. Rascunho não substitui a proposta vigente."""

    geracao: GeracaoSaida
    chamada: ChamadaIAResumo | None = None
    proposta: PropostaSaida | None = None
    dias: list[DiaGerado] = Field(default_factory=list)
    texto: str | None = Field(
        default=None,
        description="Resumo desta resposta. Não é coluna do banco.",
    )
    avisos: list[str] = Field(
        default_factory=list,
        description="Ressalvas devolvidas nesta resposta. Não são linhas de avisos_roteiro.",
    )
    rascunho_editado_durante_a_geracao: bool = Field(
        default=False,
        description=(
            "Verdadeiro quando a pessoa alterou o rascunho enquanto a geração confirmava os locais: a 2ª rodada de "
            "locais (ou a reordenação final) não foi gravada e `dias` mostra o que a geração fez, não a edição. O "
            "cliente recarrega o roteiro da proposta (aditivo)."
        ),
    )

    completa: bool | None = Field(
        default=None,
        description="T18: sem pendências e sem ponto obrigatório sem janela. Nulo quando não há rascunho.",
    )
    pendencias: list[Pendencia] = Field(default_factory=list)
    obrigatorios: list[ObrigatorioSaida] = Field(default_factory=list)
    conflitos: list[Conflito] = Field(default_factory=list)
    ajustes: list[Ajuste] = Field(default_factory=list)
    diagnostico: Diagnostico = Field(default_factory=Diagnostico)


class PedidoDeGeracaoDeRoteiro(EsquemaCadastro):
    """Corpo opcional do POST de geração (T18). Sem corpo = gerar do zero; `retomar_pendencias` é explícito.

    Campo desconhecido é ignorado (o POST nunca recebeu corpo e o dono continua sendo o token), nunca vira 422."""

    model_config = ConfigDict(extra="ignore")

    retomar_pendencias: bool = False
