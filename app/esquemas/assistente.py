"""Pedido e resposta de um turno do assistente.

O corpo traz só o texto. A conta sai do token e a conversa sai da viagem.
Sugestões e ressalvas desta resposta não são colunas do banco.
"""

from typing import Literal

from pydantic import Field

from app.esquemas.alteracao import PlanoDeAlteracao
from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.mensagem import MensagemSaida

LIMITE_DO_TEXTO = 4000


class PedidoDoAssistente(EsquemaCadastro):
    """Mensagem do usuário. Não escolhe dono, conversa nem autor."""

    texto: str = Field(
        min_length=1,
        max_length=LIMITE_DO_TEXTO,
        description="Texto da pessoa. Espaços nas pontas saem. Acima do teto é recusado.",
        examples=["O que fazer no primeiro dia?"],
    )


class LugarRecomendado(EsquemaSaida):
    """Lugar recomendado neste turno, com os dados que o Google devolveu. Sem identificador do provedor.

    `numero` é a posição na lista que a pessoa vê (a mesma de "a opção 2"). Campo que o Google não trouxe
    fica nulo: nada é inferido. `faixa_de_preco` já vem legível ("moderado ($$)").
    """

    numero: int
    nome: str
    endereco: str | None = None
    categoria: str | None = None
    avaliacao: float | None = None
    quantidade_de_avaliacoes: int | None = None
    faixa_de_preco: str | None = None
    horarios: list[str] = Field(default_factory=list, description="Horário de funcionamento, só se foi pedido.")
    motivo: str | None = None


class TurnoDoAssistenteSaida(EsquemaSaida):
    """Turno gravado. A fala do assistente falta quando a consulta não produziu resposta."""

    conversa: ConversaSaida
    mensagem_do_usuario: MensagemSaida
    mensagem_do_assistente: MensagemSaida | None = None
    geracao: GeracaoSaida
    chamada: ChamadaIAResumo | None = None
    sugestoes: list[str] = Field(default_factory=list)
    informacoes_ausentes: list[str] = Field(default_factory=list)
    avisos: list[str] = Field(
        default_factory=list,
        description="Ressalvas desta resposta. Não são linhas de avisos_roteiro.",
    )
    plano: PlanoDeAlteracao | None = Field(
        default=None,
        description="Leitura de uma alteração pedida neste turno. Não grava parada nem proposta.",
    )
    intencao: Literal["pergunta", "recomendacao", "alteracao", "informacao_nova", "esclarecimento"] | None = Field(
        default=None,
        description="Intenção entendida no turno (aditivo). Nula nos turnos do caminho legado.",
    )
    lugares: list[LugarRecomendado] = Field(
        default_factory=list,
        description="Lugares recomendados com dados verificados do mapa (aditivo). O texto da fala também os lista.",
    )
