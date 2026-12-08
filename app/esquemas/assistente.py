"""Pedido e resposta de um turno do assistente.

O corpo traz só o texto. A conta sai do token e a conversa sai da viagem.
Sugestões e ressalvas desta resposta não são colunas do banco.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.esquemas.alteracao import PlanoDeAlteracao
from app.esquemas.base import EsquemaCadastro, EsquemaSaida
from app.esquemas.chamada_ia import ChamadaIAResumo
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.mensagem import MensagemSaida

LIMITE_DO_TEXTO = 4000


class AcaoIncluirLugar(EsquemaCadastro):
    """Clique em "incluir" de um lugar da lista mostrada. O servidor resolve o lugar; nenhum nome nem place_id vem do cliente."""

    tipo: Literal["incluir_lugar"]
    id_da_lista: uuid.UUID = Field(description="`id_da_lista` do turno que mostrou a lista.")
    numero: int = Field(ge=1, le=50, description="Posição na lista (`LugarRecomendado.numero`).")
    numero_do_dia: int | None = Field(default=None, ge=1, le=366, description="Dia em que incluir, se a tela souber (opcional).")


class AcaoEscolherOpcao(EsquemaCadastro):
    """Clique numa opção da pergunta do plano (`plano.opcoes`). O `rotulo` é o eco do texto: tem de bater com a opção guardada."""

    tipo: Literal["escolher_opcao"]
    id_da_pergunta: uuid.UUID = Field(description="`plano.id_da_pergunta` da pergunta exibida.")
    indice: int = Field(ge=0, le=20, description="Posição em `plano.opcoes`.")
    rotulo: str = Field(min_length=1, max_length=200, description="Texto da opção, como exibido.")


AcaoDoAssistente = Annotated[AcaoIncluirLugar | AcaoEscolherOpcao, Field(discriminator="tipo")]


class PedidoDoAssistente(EsquemaCadastro):
    """Mensagem digitada (`texto`) OU clique (`acao`): exatamente um. Não escolhe dono, conversa nem autor."""

    texto: str | None = Field(
        default=None,
        min_length=1,
        max_length=LIMITE_DO_TEXTO,
        description="Texto da pessoa. Espaços nas pontas saem. Acima do teto é recusado. Ausente quando vem `acao`.",
        examples=["O que fazer no primeiro dia?"],
    )
    acao: AcaoDoAssistente | None = Field(
        default=None,
        description="Clique na tela (lugar da lista ou opção de pergunta). O servidor não grava fala de usuário nesse turno.",
    )

    @model_validator(mode="after")
    def _texto_ou_acao(self) -> "PedidoDoAssistente":
        if (self.texto is None) == (self.acao is None):
            raise ValueError("informe exatamente um entre `texto` e `acao`")
        return self


class AcaoRegistrada(EsquemaSaida):
    """O que o clique significou, escrito pelo servidor (chip da tela). Não é uma fala e não fica no histórico."""

    tipo: Literal["incluir_lugar", "escolher_opcao"]
    rotulo: str


class FonteDoTurno(EsquemaSaida):
    """Fonte externa de uma informação do turno (Tarefa 16). `url` é https, validada e vinda da pesquisa, nunca do texto do modelo."""

    titulo: str
    url: str
    origem: Literal["google_maps", "web", "mapa_do_lugar"] = Field(
        default="web",
        description=(
            "`web` = pesquisa na web; `google_maps` = site que o Google Maps informou para o lugar (nunca \"site oficial\"); "
            "`mapa_do_lugar` (T18) = link do Google Maps que abre o lugar recomendado, montado pelo servidor (sem data de consulta). Aditivo."
        ),
    )
    oficial: bool = Field(
        default=False,
        description="T20: fonte da web no domínio que o Google Maps informa para o lugar perguntado. Só o servidor marca. Aditivo.",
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
    horarios: list[str] = Field(
        default_factory=list,
        description="Horário de funcionamento (até 7 linhas do Google), por padrão em recomendação, só se o Google trouxe (T18).",
    )
    url_do_mapa: str | None = Field(
        default=None,
        description=(
            "Link do Google Maps que abre o lugar exato (T18), montado pelo servidor a partir do Place ID. Nulo se não houver Place ID "
            "válido. Persistido em `mensagens.fontes` (origem `mapa_do_lugar`), nunca no texto da fala."
        ),
    )
    motivo: str | None = None


class TurnoDoAssistenteSaida(EsquemaSaida):
    """Turno gravado. A fala do assistente falta quando a consulta não produziu resposta."""

    conversa: ConversaSaida
    mensagem_do_usuario: MensagemSaida | None = Field(
        default=None,
        description="Nula quando o pedido veio como `acao` (clique) ou quando a OpenAI falhou (`fala_descartada`): nesses turnos o servidor não guarda fala de usuário.",
    )
    fala_descartada: bool = Field(
        default=False,
        description=(
            "Verdadeiro quando a OpenAI não respondeu: a fala da pessoa NÃO foi guardada (`mensagem_do_usuario` nula) e "
            "o cliente reenvia o mesmo texto para tentar de novo (aditivo)."
        ),
    )
    acao_registrada: AcaoRegistrada | None = Field(
        default=None,
        description="Só em turno de ação: `{tipo, rotulo: 'Você escolheu: <nome>'}`, texto do servidor (aditivo).",
    )
    id_da_lista: uuid.UUID | None = Field(
        default=None,
        description="Identifica a lista de `lugares` deste turno; volta na ação `incluir_lugar`. Nulo sem lugares (aditivo).",
    )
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
    fontes: list[FonteDoTurno] = Field(
        default_factory=list,
        max_length=3,
        description="Fontes (https) deste turno, no máximo 3 (aditivo): da pesquisa na web e/ou o site que o Google Maps informou. Vazia sem fonte. Desde a Tarefa 17 também ficam gravadas na fala (`mensagens.fontes`).",
    )
    consultado_em: date | None = Field(
        default=None,
        description="Data (AAAA-MM-DD) da consulta às fontes, escrita pelo servidor. Nula quando não houve pesquisa (aditivo).",
    )
