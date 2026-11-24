"""Plano de alteração devolvido ao cliente.

Os campos saem do backend depois da leitura da resposta. A interpretação
não grava parada. `executada` só fica verdadeiro no endpoint de confirmação.
"""

import uuid
from datetime import datetime, time
from decimal import Decimal
from typing import Literal

from pydantic import Field

from app.esquemas.base import EsquemaSaida

TipoDeOperacao = Literal[
    "adicionar_parada",
    "remover_atividade",
    "substituir_lugar",
    "alterar_horarios",
    "reorganizar_sequencia",
    "transferir_entre_dias",
    "adaptar_preferencias",
    "definir_hospedagem",
    "definir_aeroporto_chegada",
    "definir_aeroporto_saida",
]


class LugarVerificado(EsquemaSaida):
    """Lugar de um candidato verificado do Places, guardado no plano até o botão.

    Nada vai ao catálogo `lugares` antes da confirmação: a execução cria ou reaproveita o lugar, na mesma
    transação que aplica o plano. Este objeto **não é serializado na resposta da API** (o `place_id` fica no
    servidor); só vai ao JSONB `confirmacoes.operacoes`.
    """

    id_google: str
    nome_do_lugar: str
    endereco_completo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    sigla_do_pais: str | None = None
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    categoria: str | None = None


class OperacaoPlanejada(EsquemaSaida):
    """Uma operação já resolvida contra a proposta vigente.

    Os identificadores, quando existem, foram encontrados pelo backend no
    contexto autorizado. O texto do modelo não escolhe esses valores.
    """

    referencia: str
    tipo: TipoDeOperacao
    entidade: Literal["parada", "dia", "roteiro"]
    id_do_dia: uuid.UUID | None = None
    id_da_parada: uuid.UUID | None = None
    id_do_lugar: uuid.UUID | None = None
    numero_do_dia: int | None = None
    numero_do_dia_destino: int | None = None
    ordem_no_dia: int | None = None
    ordem_no_dia_destino: int | None = None
    nome_da_parada: str | None = None
    nome_novo: str | None = None
    cidade: str | None = None
    pais: str | None = None
    hora_de_inicio: time | None = None
    hora_de_fim: time | None = None
    duracao_em_minutos: int | None = None
    nova_ordem: list[int] = Field(default_factory=list)
    id_da_nova_parada: uuid.UUID | None = Field(
        default=None,
        description=(
            "Só em adicionar_parada de um plano composto: id que a parada terá, fixado no plano para que "
            "uma operação seguinte possa se referir a ela e a execução crie exatamente essa parada."
        ),
    )
    lugar_verificado: LugarVerificado | None = Field(
        default=None,
        exclude=True,
        description="Dados do candidato verificado (incl. `place_id`). Fora da resposta da API.",
    )
    # Tarefa 12 (aditivos): hora do voo (nunca presumida), antecedência pedida e o hotel/aeroporto que será trocado.
    hora_do_voo: time | None = None
    antecedencia_em_minutos: int | None = None
    nome_do_lugar_atual: str | None = None
    registra_voo: Literal["chegada", "saida"] | None = Field(
        default=None,
        description=(
            "Só quando o plano passaria do teto de operações: a hora do voo (`hora_do_voo`) vai junto desta operação, em vez de "
            "numa operação própria de registro. A execução grava `viagens.hora_de_chegada/hora_de_saida`."
        ),
    )
    explicacao: str
    justificativa: str = ""
    valida: bool
    codigo: str | None = None


AcaoNaAtividade = Literal[
    "horario", "removida", "movida", "adicionada", "trocada", "reordenada", "hospedagem_definida"
]


class AtividadeAfetada(EsquemaSaida):
    """Uma atividade que o plano muda, em linguagem do roteiro (dia e nome), sem identificador interno."""

    numero_do_dia: int | None = None
    nome: str
    acao: AcaoNaAtividade


class ResumoEstruturado(EsquemaSaida):
    """Resumo curto do plano para o cartão (Tarefa 11, D3). Substitui o parsing do texto numerado.

    `mudancas` tem no máximo 4 itens (operações parecidas são agrupadas); `mais_mudancas` diz quantas não
    couberam. `motivo` só existe quando há retirada ou reorganização.
    """

    entendi: str = Field(max_length=160)
    mudancas: list[str] = Field(default_factory=list, max_length=4)
    afetadas: list[AtividadeAfetada] = Field(default_factory=list, max_length=12)
    motivo: str | None = Field(default=None, max_length=200)
    mais_mudancas: int = 0


class PlanoDeAlteracao(EsquemaSaida):
    """Leitura do turno. A lista pode reunir operações relacionadas.

    A interpretação preenche no máximo uma operação. `pode_executar`
    só fica verdadeiro depois que a confirmação pendente foi gravada.
    """

    classificacao: Literal["pergunta", "sugestao", "alteracao", "esclarecimento"]
    situacao: Literal["ausente", "interpretada", "validada"]
    executada: bool = False
    pode_executar: bool = False
    exige_confirmacao: bool
    id_da_confirmacao: uuid.UUID | None = None
    referencia_de_confirmacao: str | None = None
    id_da_pergunta: uuid.UUID | None = Field(
        default=None,
        description=(
            "Identifica a pergunta pendente cujas `opcoes` o cliente exibe (E2, aditivo). O botão de opção envia a ação "
            "`escolher_opcao` com este id, o `indice` e o `rotulo`. Nulo quando o plano não é uma pergunta guardada."
        ),
    )
    resumo: str
    codigo: str | None = None
    operacoes: list[OperacaoPlanejada] = Field(default_factory=list)
    informacoes_ausentes: list[str] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    impactos: list[str] = Field(default_factory=list)
    expira_em: datetime | None = Field(
        default=None,
        description="Instante em que a confirmação pendente deixa de valer. Só vem com `pode_executar`.",
    )
    pergunta_de_confirmacao: str | None = Field(
        default=None,
        description="Texto fixo do componente de confirmação. Só vem com `pode_executar`.",
    )
    tipo_do_plano: str | None = Field(
        default=None,
        description=(
            "Só em plano de várias operações (aditivo): `ajustar_chegada`, `deslocar_a_partir_de`, "
            "`ajustar_ritmo` ou `plano_composto`. Cada item de `operacoes` traz o seu `explicacao` legível."
        ),
    )
    detalhes: list[str] = Field(
        default_factory=list,
        description=(
            "Notas técnicas do plano (por exemplo, que nada foi gravado ainda ou que as mudanças são aplicadas juntas). "
            "Só para um 'ver detalhes': não fazem parte do que o cartão mostra. Aditivo (Tarefa 11)."
        ),
    )
    resumo_estruturado: ResumoEstruturado | None = Field(
        default=None,
        description=(
            "Resumo curto do plano (entendi, mudancas, afetadas, motivo). Só vem com cartão (plano validado). "
            "Aditivo: `resumo` continua preenchido (agora curto) para clientes antigos."
        ),
    )
    pergunta: str | None = Field(
        default=None,
        description=(
            "Pergunta objetiva para esclarecer o pedido, montada pelo backend a partir do que falta. "
            "Só vem em plano de esclarecimento. Aditivo: nulo nos demais planos."
        ),
    )
    opcoes: list[str] = Field(
        default_factory=list,
        description="Alternativas legíveis da `pergunta` (atividades ou dias possíveis). Vazia quando não há lista.",
    )
