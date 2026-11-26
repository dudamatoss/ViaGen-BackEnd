"""Resposta da geração de roteiro.

O corpo não escolhe o dono. A proposta, quando vem, é o rascunho gravado.
`avisos` são ressalvas desta resposta e não são linhas de `avisos_roteiro`.
"""

from datetime import date

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.chamada_ia import ChamadaIAResumo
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
