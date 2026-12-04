"""Situação de um rascunho gerado (T18): pendências, obrigatórios, conflitos, ajustes e diagnóstico.

Tudo aditivo e com padrão. Só números, códigos e frases escritas pelo servidor: nunca texto de pessoa.
"""

from typing import Literal

from pydantic import Field

from app.esquemas.base import EsquemaSaida
from app.esquemas.tipos import Identificador

MotivoDaPendencia = Literal[
    "nao_encontrado",
    "ambiguo",
    "fora_da_cidade",
    "tipo_incompativel",
    "lugar_incompativel",
    "google_indisponivel",
    "cota",
    "tempo",
]


class Pendencia(EsquemaSaida):
    """Parada que exige lugar e não tem lugar válido (T18). `google_indisponivel|cota|tempo` = não consultada (vale retomar)."""

    id_da_parada: Identificador
    numero_do_dia: int
    ordem_no_dia: int
    nome: str
    tipo: str
    obrigatoria: bool = False
    motivo: MotivoDaPendencia = "nao_encontrado"
    tentativas: int = 0


class AlternativaDeConflito(EsquemaSaida):
    tipo: Literal["mover_para_dia", "dia_dedicado", "trocar_sugestao", "aumentar_dias", "escolher_pontos"]
    numero_do_dia: int | None = None
    nome_da_parada: str | None = None


class Conflito(EsquemaSaida):
    """Impossibilidade real de acomodar um ponto obrigatório. Códigos desconhecidos devem ser tolerados pelo cliente."""

    ponto: str
    ref: str | None = None
    id_da_parada: Identificador | None = None
    codigo: str
    explicacao: str
    alternativas: list[AlternativaDeConflito] = Field(default_factory=list)


class ObrigatorioSaida(EsquemaSaida):
    """Ponto escolhido pela pessoa em `pontos_destino`. `em_conflito` sempre vem com um `Conflito`."""

    ref: str
    nome: str
    id_google: str
    id_da_parada: Identificador | None = None
    numero_do_dia: int | None = None
    ordem_no_dia: int | None = None
    situacao: Literal["incluido", "em_conflito"]


class Ajuste(EsquemaSaida):
    """Sugestão do ViaGen retirada para acomodar um ponto obrigatório. Sempre informada à pessoa."""

    tipo: Literal["sugestao_retirada"] = "sugestao_retirada"
    nome: str
    numero_do_dia: int
    motivo_ponto: str


class Diagnostico(EsquemaSaida):
    """Contagens e tempos da geração. Só números e códigos."""

    chamadas_ia: int = 0
    rodadas_de_recuperacao: int = 0
    retomadas: int = 0
    requisicoes_google: dict[str, int] = Field(default_factory=dict)
    tentativas_repetidas: int = 0
    reaproveitadas_do_cache: int = 0
    ancoradas_em_lugar_real: int = 0
    fora_da_lista: int = 0
    disjuntor_do_google_aberto: bool = Field(
        default=False, description="O Google ficou fora (falhas consecutivas) e a geração parou de consultar (T18)."
    )
    segundos: dict[str, float] = Field(default_factory=dict)


