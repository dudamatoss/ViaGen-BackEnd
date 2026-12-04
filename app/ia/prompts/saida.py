"""Contratos de saída da IA. Forma aceita não publica roteiro nem grava."""

import json
import re
from datetime import date, time
from typing import Annotated, Any, Literal, TypeVar

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.esquemas.base import EsquemaSaida
from app.esquemas.parada import TipoDaParada
from app.esquemas.viagem import CODIGOS_DE_FAIXA as _FAIXAS
from app.ia.prompts.comum import (
    ALTERAR_ROTEIRO,
    CONVERSAR,
    GERAR_ROTEIRO,
    EntradaDePromptInvalida,
)

OPERACOES = (
    "adicionar_parada",
    "remover_atividade",
    "substituir_lugar",
    "alterar_horarios",
    "reorganizar_sequencia",
    "transferir_entre_dias",
    "adaptar_preferencias",
)

_MOEDA = re.compile(r"^[A-Z]{3}$")
_TEXTO = Annotated[str, Field(min_length=1)]
_ORDEM = Annotated[int, Field(ge=1)]
_PROIBIDAS = frozenset(
    {
        "status_exibicao",
        "aprovado",
        "valida",
        "valido",
        "alteracao_aplicada",
        "alteracao_realizada",
        "pode_persistir",
        "exige_validacao",
        "situacao",
        "atual",
        "decisao",
        "senha",
        "senha_protegida",
        "api_key",
        "openai_api_key",
        "email",
        "telefone",
        "id_do_usuario",
        "id_google",
    }
)


class RespostaEstruturadaInvalida(Exception):
    """O texto não obedece ao contrato. A mensagem não repete o corpo recebido."""

    def __init__(self) -> None:
        super().__init__("A resposta estruturada da IA é inválida.")


class DeslocamentoCandidato(EsquemaSaida):
    """Estimativa declarada pelo modelo. Não é medição de mapa."""

    transporte: str | None = Field(default=None, min_length=1)
    distancia_em_metros: int | None = Field(default=None, ge=0)
    tempo_em_segundos: int | None = Field(default=None, ge=0)


def _relogio_sem_fuso(valor: object) -> object:
    """O roteiro guarda o relógio, sem deslocamento de fuso."""

    if isinstance(valor, time):
        return valor.replace(tzinfo=None)
    if not isinstance(valor, str):
        return valor
    texto = valor.strip()
    if "T" in texto:
        texto = texto.split("T", 1)[1]
    texto = re.sub(r"(?:Z|[+-]\d{2}(?::?\d{2})?)$", "", texto)
    if len(texto) > 8 and texto[2] == ":" and texto[5] == ":" and texto[8] in "+-":
        return texto[:8]
    if len(texto) > 5 and texto[2] == ":" and texto[5] in "+-":
        return texto[:5]
    return texto


class ParadaCandidata(EsquemaSaida):
    """Atividade proposta. A geração exige horário; este contrato ainda aceita ausência."""

    ordem_no_dia: int = Field(ge=1)
    nome_da_parada: str = Field(min_length=1)
    cidade: str = Field(min_length=1)
    pais: str = Field(min_length=1)
    hora_de_inicio: time | None = None
    hora_de_fim: time | None = None
    comentario: str | None = Field(default=None, min_length=1)
    deslocamento: DeslocamentoCandidato | None = None
    # Tarefa 9. Opcionais aqui (alteração e roteiro antigo não trazem); a geração os exige no
    # validador. Sem `max_length` no esquema: o limite é aplicado no backend (`ia/texto_gerado.py`),
    # que apara o excesso em vez de descartar uma resposta inteira por poucos caracteres.
    tipo_da_parada: TipoDaParada | None = None
    atividade_principal: str | None = None
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None
    # Tarefa 13 (M2): nome oficial do lugar no idioma local ("Colosseo", "Gruta do Lago Azul"). Opcional e só
    # interno (BE <-> OpenAI): ajuda a busca no Google; nunca é exibido nem gravado.
    nome_local: str | None = None
    # T18 (BE-A2): referências do SERVIDOR (internas, BE <-> OpenAI; nunca expostas no contrato HTTP). `ref_do_ponto` (p1…) liga a
    # parada a um ponto que a pessoa escolheu em Pontos turísticos; `ref_do_lugar` (a1…, r1…, h1…) a um lugar real já
    # validado pelo mapa. Ausente = a IA nomeou por conta própria (segue pela identificação normal).
    ref_do_ponto: str | None = None
    ref_do_lugar: str | None = None

    @field_validator("hora_de_inicio", "hora_de_fim", mode="before")
    @classmethod
    def _relogio(cls, valor: object) -> object:
        return _relogio_sem_fuso(valor)

    @model_validator(mode="after")
    def _janela(self) -> "ParadaCandidata":
        _recusar_janela(self.hora_de_inicio, self.hora_de_fim)
        return self


class AvisoDoCandidato(EsquemaSaida):
    """Ressalva escrita pelo modelo. Não escolhe se o roteiro pode aparecer."""

    problema: str = Field(min_length=1)
    mensagem: str = Field(min_length=1)


class DiaCandidato(EsquemaSaida):
    """Dia proposto, com paradas em ordem única."""

    numero_do_dia: int = Field(ge=1)
    data_dia: date
    titulo_do_dia: str | None = Field(default=None, min_length=1)
    paradas: list[ParadaCandidata]

    @model_validator(mode="after")
    def _ordens(self) -> "DiaCandidato":
        ordens = [parada.ordem_no_dia for parada in self.paradas]
        if len(ordens) != len(set(ordens)):
            raise ValueError("valor não permitido")
        return self


class CandidatoDeRoteiro(EsquemaSaida):
    """Candidato para validação posterior. A faixa repete o código gravado na viagem."""

    quantidade_de_dias: int = Field(ge=1)
    quantidade_de_viajantes: int = Field(ge=1)
    data_de_inicio: date
    data_de_termino: date
    moeda: str
    faixa_de_orcamento: str
    dias: list[DiaCandidato]
    avisos: list[AvisoDoCandidato] = Field(default_factory=list)

    @field_validator("moeda", mode="before")
    @classmethod
    def _moeda(cls, valor: object) -> str:
        if isinstance(valor, str):
            codigo = valor.strip().upper()
            if _MOEDA.fullmatch(codigo):
                return codigo
        raise PydanticCustomError("literal_error", "valor não permitido")

    @field_validator("faixa_de_orcamento", mode="before")
    @classmethod
    def _faixa(cls, valor: object) -> str:
        if isinstance(valor, str):
            codigo = valor.strip()
            if codigo in _FAIXAS:
                return codigo
        raise PydanticCustomError("literal_error", "valor não permitido")

    @model_validator(mode="after")
    def _dias(self) -> "CandidatoDeRoteiro":
        if self.data_de_termino < self.data_de_inicio:
            raise ValueError("valor não permitido")
        numeros = [dia.numero_do_dia for dia in self.dias]
        datas = [dia.data_dia for dia in self.dias]
        if len(numeros) != len(set(numeros)) or len(datas) != len(set(datas)):
            raise ValueError("valor não permitido")
        return self


class SaidaDeGeracao(EsquemaSaida):
    """Objeto que o modelo devolveria na geração. Ainda não é roteiro publicado."""

    texto: str = Field(min_length=1)
    candidato: CandidatoDeRoteiro
    informacoes_ausentes: list[_TEXTO] = Field(default_factory=list)
    avisos: list[_TEXTO] = Field(default_factory=list)


class ConsultaGeografica(EsquemaSaida):
    """Pedido de leitura externa. O modelo não envia coordenada nem identificador."""

    operacao: Literal["nenhuma", "pesquisar_lugares", "medir_deslocamento", "propor_ordem"] = "nenhuma"
    texto: str | None = Field(default=None, max_length=200)
    categoria: Literal[
        "restaurante",
        "cafeteria",
        "bar",
        "balada",
        "museu",
        "parque",
        "compras",
        "hospedagem",
        "aeroporto",
        "ponto_turistico",
        "atracao",
        "atividade",
        "outros",
    ] | None = None
    numero_do_dia: int | None = Field(default=None, ge=1)
    ordem_no_dia: int | None = Field(default=None, ge=1)


class SaidaDoAssistente(EsquemaSaida):
    """Resposta de conversa. Não carrega operação de escrita."""

    texto: str = Field(min_length=1)
    sugestoes: list[_TEXTO] = Field(default_factory=list)
    informacoes_ausentes: list[_TEXTO] = Field(default_factory=list)
    avisos: list[_TEXTO] = Field(default_factory=list)
    intencao: Literal["pergunta", "sugestao", "alteracao", "esclarecimento"] = "pergunta"
    consulta: ConsultaGeografica = Field(default_factory=ConsultaGeografica)
    # Cada estabelecimento que `texto` nomeia. O backend só publica o texto se todos constarem do contexto
    # da viagem ou de uma pesquisa do mapa (ia/verificacao.py).
    estabelecimentos_citados: list[_TEXTO] = Field(default_factory=list)


IntencaoDoTurno = Literal["pergunta", "recomendacao", "alteracao", "informacao_nova", "esclarecimento"]


class LugarEscolhido(EsquemaSaida):
    """Candidato que o modelo quer mostrar. O modelo dá só o `ref`: o servidor escreve nome e dados."""

    ref: str = Field(min_length=1)
    motivo: str | None = None
    mostrar_horarios: bool = False


class SaidaDoTurno(EsquemaSaida):
    """Resposta final do turno com ferramentas. Não traz operação de escrita nem identificador.

    `texto` não nomeia estabelecimento: quem aparece na recomendação vem de `lugares` (referências a
    candidatos do servidor). A alteração não vem aqui: ela é preparada pela ferramenta `propor_alteracao`.
    """

    intencao: IntencaoDoTurno
    texto: str = Field(min_length=1)
    lugares: list[LugarEscolhido] = Field(default_factory=list)
    informacoes_ausentes: list[_TEXTO] = Field(default_factory=list)
    avisos: list[_TEXTO] = Field(default_factory=list)


class ParametrosDeAlteracao(EsquemaSaida):
    """Dados citados no pedido. Campo ausente permanece nulo."""

    numero_do_dia: int | None = Field(default=None, ge=1)
    numero_do_dia_destino: int | None = Field(default=None, ge=1)
    ordem_no_dia: int | None = Field(default=None, ge=1)
    nome_da_parada: str | None = Field(default=None, min_length=1)
    nome_novo: str | None = Field(default=None, min_length=1)
    cidade: str | None = Field(default=None, min_length=1)
    pais: str | None = Field(default=None, min_length=1)
    hora_de_inicio: time | None = None
    hora_de_fim: time | None = None
    nova_ordem: list[_ORDEM] | None = None

    @field_validator("hora_de_inicio", "hora_de_fim", mode="before")
    @classmethod
    def _relogio(cls, valor: object) -> object:
        return _relogio_sem_fuso(valor)

    @field_validator("nova_ordem")
    @classmethod
    def _ordens(cls, valor: list[int] | None) -> list[int] | None:
        if valor is not None and len(valor) != len(set(valor)):
            raise PydanticCustomError("literal_error", "valor não permitido")
        return valor

    # A janela (fim depois do início) NÃO é validada aqui. Uma atividade que cruza a meia-noite ("balada das
    # 23h às 3h") invalidava a resposta inteira do modelo e virava "tente de novo". O planejador recusa só
    # a operação, com a pergunta certa (ia/alteracao.py, código atividade_cruza_meia_noite).


class SaidaDeAlteracao(EsquemaSaida):
    """Operação proposta. O candidato, se vier, continua sem publicação."""

    texto: str = Field(min_length=1)
    operacao: str
    parametros: ParametrosDeAlteracao = Field(default_factory=ParametrosDeAlteracao)
    candidato: CandidatoDeRoteiro | None = None
    informacoes_ausentes: list[_TEXTO] = Field(default_factory=list)
    avisos: list[_TEXTO] = Field(default_factory=list)

    @field_validator("operacao", mode="before")
    @classmethod
    def _operacao(cls, valor: object) -> str:
        if isinstance(valor, str) and valor.strip() in OPERACOES:
            return valor.strip()
        raise PydanticCustomError("literal_error", "valor não permitido")


class ParadaSubstituta(EsquemaSaida):
    """Nova sugestão para uma atividade cujo lugar o Google não confirmou. O horário é o da vaga."""

    numero_do_dia: int = Field(ge=1)
    ordem_no_dia: int = Field(ge=1)
    tipo_da_parada: TipoDaParada
    nome_da_parada: str = Field(min_length=1)
    atividade_principal: str = Field(min_length=1)
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None
    comentario: str = Field(min_length=1)
    nome_local: str | None = None  # M2: ver ParadaCandidata


class SaidaDeSubstituicao(EsquemaSaida):
    """Resposta da segunda tentativa: uma substituta por vaga pedida, no máximo."""

    substitutas: list[ParadaSubstituta]


class ResultadoDeGeracao(EsquemaSaida):
    """Leitura do backend. A situação fixa impede tratar o JSON como roteiro pronto."""

    funcionalidade: Literal["gerar_roteiro"]
    situacao: Literal["aguardando_validacao"]
    exige_validacao: Literal[True]
    pode_persistir: Literal[False]
    texto: str
    candidato: CandidatoDeRoteiro
    informacoes_ausentes: list[str]
    avisos: list[str]


class ResultadoDoAssistente(EsquemaSaida):
    """Leitura do backend para a conversa. Não registra a mensagem."""

    funcionalidade: Literal["conversar"]
    situacao: Literal["aguardando_validacao"]
    exige_validacao: Literal[True]
    pode_persistir: Literal[False]
    texto: str
    sugestoes: list[str]
    informacoes_ausentes: list[str]
    avisos: list[str]
    intencao: Literal["pergunta", "sugestao", "alteracao", "esclarecimento"] = "pergunta"


class ResultadoDeAlteracao(EsquemaSaida):
    """Leitura do backend para a proposta de mudança. Não executa a operação."""

    funcionalidade: Literal["alterar_roteiro"]
    situacao: Literal["aguardando_validacao"]
    exige_validacao: Literal[True]
    pode_persistir: Literal[False]
    texto: str
    operacao: str
    parametros: ParametrosDeAlteracao
    candidato: CandidatoDeRoteiro | None
    informacoes_ausentes: list[str]
    avisos: list[str]


_ESQUEMAS = {
    GERAR_ROTEIRO: SaidaDeGeracao,
    CONVERSAR: SaidaDoAssistente,
    ALTERAR_ROTEIRO: SaidaDeAlteracao,
}
_Esquema = TypeVar("_Esquema", bound=EsquemaSaida)


def esquema_da_resposta(funcionalidade: str) -> dict[str, Any]:
    """Devolve o JSON Schema do que o modelo deve produzir, sem o envelope do backend."""

    classe = _ESQUEMAS.get(funcionalidade)
    if classe is None:
        raise EntradaDePromptInvalida()
    return classe.model_json_schema()


def ler_resposta_de_geracao(texto: str) -> ResultadoDeGeracao:
    """Confere a forma da geração. O retorno permanece aguardando validação."""

    saida = _ler(texto, SaidaDeGeracao)
    if not saida.candidato.dias and not saida.informacoes_ausentes:
        raise RespostaEstruturadaInvalida()
    return ResultadoDeGeracao(
        funcionalidade=GERAR_ROTEIRO,
        situacao="aguardando_validacao",
        exige_validacao=True,
        pode_persistir=False,
        texto=saida.texto,
        candidato=saida.candidato,
        informacoes_ausentes=list(saida.informacoes_ausentes),
        avisos=list(saida.avisos),
    )


def ler_resposta_de_substituicao(texto: str) -> SaidaDeSubstituicao:
    """Confere a forma da segunda tentativa. Não grava nada."""

    return _ler(texto, SaidaDeSubstituicao)


def ler_resposta_do_assistente(texto: str) -> ResultadoDoAssistente:
    """Confere a forma da conversa. O retorno não grava mensagem nem roteiro."""

    saida = _ler(texto, SaidaDoAssistente)
    return ResultadoDoAssistente(
        funcionalidade=CONVERSAR,
        situacao="aguardando_validacao",
        exige_validacao=True,
        pode_persistir=False,
        texto=saida.texto,
        sugestoes=list(saida.sugestoes),
        informacoes_ausentes=list(saida.informacoes_ausentes),
        avisos=list(saida.avisos),
        intencao=saida.intencao,
    )


def ler_resposta_de_alteracao(texto: str) -> ResultadoDeAlteracao:
    """Confere a forma da proposta. Operação incompleta sem lacuna declarada é recusada."""

    saida = _ler(texto, SaidaDeAlteracao)
    if _alteracao_incompleta(saida) and not saida.informacoes_ausentes:
        raise RespostaEstruturadaInvalida()
    return ResultadoDeAlteracao(
        funcionalidade=ALTERAR_ROTEIRO,
        situacao="aguardando_validacao",
        exige_validacao=True,
        pode_persistir=False,
        texto=saida.texto,
        operacao=saida.operacao,
        parametros=saida.parametros,
        candidato=saida.candidato,
        informacoes_ausentes=list(saida.informacoes_ausentes),
        avisos=list(saida.avisos),
    )


def _ler(texto: object, classe: type[_Esquema]) -> _Esquema:
    dados = _objeto(texto)
    _recusar_chaves(dados)
    try:
        return classe.model_validate(dados)
    except ValidationError:
        raise RespostaEstruturadaInvalida() from None


def _objeto(texto: object) -> dict[str, Any]:
    if not isinstance(texto, str) or not texto.strip():
        raise RespostaEstruturadaInvalida()
    try:
        dados = json.loads(texto)
    except json.JSONDecodeError:
        raise RespostaEstruturadaInvalida() from None
    if not isinstance(dados, dict):
        raise RespostaEstruturadaInvalida()
    return dados


def _recusar_chaves(valor: object) -> None:
    if isinstance(valor, dict):
        for chave, item in valor.items():
            if _chave_proibida(chave):
                raise RespostaEstruturadaInvalida()
            _recusar_chaves(item)
        return
    if isinstance(valor, list):
        for item in valor:
            _recusar_chaves(item)


def _chave_proibida(chave: object) -> bool:
    if not isinstance(chave, str):
        return True
    nome = chave.casefold()
    if nome in _PROIBIDAS or nome == "id" or nome.startswith("id_"):
        return True
    return False


def _recusar_janela(inicio: time | None, fim: time | None) -> None:
    if inicio is not None and fim is not None and fim < inicio:
        raise ValueError("valor não permitido")


def _alteracao_incompleta(saida: SaidaDeAlteracao) -> bool:
    parametros = saida.parametros
    dia = parametros.numero_do_dia is not None
    parada = bool(parametros.nome_da_parada) or parametros.ordem_no_dia is not None
    if saida.operacao == "adicionar_parada":
        return not (dia and parametros.nome_da_parada and parametros.cidade and parametros.pais)
    if saida.operacao == "remover_atividade":
        return not (dia and parada)
    if saida.operacao == "substituir_lugar":
        return not (
            dia and parada and parametros.nome_novo and parametros.cidade and parametros.pais
        )
    if saida.operacao == "alterar_horarios":
        tem_horario = parametros.hora_de_inicio is not None or parametros.hora_de_fim is not None
        return not (dia and parada and tem_horario)
    if saida.operacao == "reorganizar_sequencia":
        return not (dia and parametros.nova_ordem)
    if saida.operacao == "transferir_entre_dias":
        outro_dia = (
            parametros.numero_do_dia_destino is not None
            and parametros.numero_do_dia_destino != parametros.numero_do_dia
        )
        return not (dia and outro_dia and parada)
    if saida.operacao == "adaptar_preferencias":
        return saida.candidato is None
    return True
