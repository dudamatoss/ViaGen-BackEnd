"""Atribuição das chamadas reais ao Google a um usuário (R2 do Lote D).

A dependência da rota guarda aqui uma função que gasta um uso da cota do usuário. O cliente
HTTP de mapas (`app/mapas/cliente.py`) a chama **antes de cada requisição ao Google**, em qualquer
ponto do fluxo: pesquisa, rota, matriz, identificação de parada, consulta do assistente e
execução de confirmação. Sem função guardada (testes, rotinas internas), nada é contado.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from app.mapas.erros import CotaDoGoogleExcedida

_cobranca: ContextVar[Callable[[], None] | None] = ContextVar("cobranca_do_google", default=None)


def definir_cobranca(funcao: Callable[[], None] | None) -> Token:
    return _cobranca.set(funcao)


def restaurar_cobranca(marca: Token) -> None:
    _cobranca.reset(marca)


def cobrar_chamada_ao_google() -> None:
    """Gasta uma chamada da cota do usuário do pedido atual. Levanta `CotaDoGoogleExcedida`.

    Dentro de uma geração com orçamento definido (`orcamento_da_geracao`), a chamada gasta o ORÇAMENTO DA GERAÇÃO e o
    teto diário da geração (`_cobranca_da_geracao`), e não a cota diária da pessoa (T18, M3)."""

    orcamento = _orcamento.get()
    if orcamento is not None and orcamento.definido:
        orcamento.consumir()
        funcao_da_geracao = _cobranca_da_geracao.get()
        if funcao_da_geracao is not None:
            funcao_da_geracao()
        return
    funcao = _cobranca.get()
    if funcao is not None:
        funcao()


_interna: ContextVar[bool] = ContextVar("consulta_interna_ao_google", default=False)


@contextmanager
def consulta_interna() -> Iterator[None]:
    """Marca as requisições feitas dentro do bloco como consulta INTERNA do ViaGen (U2, Tarefa 13).

    Viewport da cidade e autocomplete da resolução de lugares não gastam a cota diária da pessoa: o limite
    continua valendo para o que a pessoa pede (pesquisa, autocomplete que ela digita, rota). O tráfego continua
    sujeito ao teto de tentativas por parada e às cotas do próprio Google.
    """

    marca = _interna.set(True)
    try:
        yield
    finally:
        _interna.reset(marca)


def e_consulta_interna() -> bool:
    return _interna.get()


class OrcamentoDaGeracao:
    """Teto de requisições cobradas ao Google de UMA geração (T18, M3): `por_parada` x paradas que exigem lugar + base.

    Nasce sem valor (`definido` falso): enquanto não se sabe quantas paradas há, vale a cota diária de sempre. A geração
    chama `definir` quando o candidato está validado e `ampliar` antes da rodada de recuperação. Esgotado, levanta
    `CotaDoGoogleExcedida` (a geração já trata: aviso de limite e paradas "não consultadas"). Consulta interna não gasta."""

    BASE = 20

    def __init__(self) -> None:
        self.maximo: int | None = None
        self.usadas = 0

    @property
    def definido(self) -> bool:
        return self.maximo is not None

    def definir(self, paradas: int, por_parada: int) -> int:
        """BE-10: a verba da fase é RESERVADA em cima do que já foi gasto (âncoras, horários), não no lugar dele."""

        self.maximo = self.usadas + max(1, paradas) * max(1, por_parada) + self.BASE
        return self.maximo

    def ampliar(self, paradas: int, por_parada: int) -> int:
        self.maximo = (self.maximo or 0) + max(0, paradas) * max(1, por_parada) + self.BASE // 2
        return self.maximo

    def consumir(self) -> None:
        if self.maximo is not None and self.usadas >= self.maximo:
            raise CotaDoGoogleExcedida()
        self.usadas += 1


class DisjuntorDoGoogle:
    """Para de consultar o Google quando ele está fora (T18).

    Conta falhas TRANSITÓRIAS (timeout, conexão, 5xx, 429 do Google) CONSECUTIVAS; qualquer resposta do Google (inclusive
    4xx e "sem resultado") zera a contagem. Aberto, `enviar` recusa na hora, sem requisição, sem custo e sem gastar o
    orçamento. Vale para uma geração (ou retomada); nada persiste."""

    def __init__(self, limite: int) -> None:
        self.limite = limite
        self.consecutivas = 0
        self.aberto = False

    def sucesso(self) -> None:
        self.consecutivas = 0

    def falha(self) -> None:
        self.consecutivas += 1
        if self.limite > 0 and self.consecutivas >= self.limite:
            self.aberto = True


_disjuntor: ContextVar[DisjuntorDoGoogle | None] = ContextVar("disjuntor_do_google", default=None)


_prazo: ContextVar[float | None] = ContextVar("prazo_da_associacao", default=None)  # instante `time.monotonic()`


def prazo_atual() -> float | None:
    """Teto de tempo da associação em curso (BE-13): a espera do retry não pode passar dele."""

    return _prazo.get()


@contextmanager
def com_prazo(ate: float | None) -> Iterator[None]:
    marca = _prazo.set(ate)
    try:
        yield
    finally:
        _prazo.reset(marca)


def disjuntor_atual() -> DisjuntorDoGoogle | None:
    return _disjuntor.get()


@contextmanager
def disjuntor_do_google(limite: int) -> Iterator[DisjuntorDoGoogle]:
    disjuntor = DisjuntorDoGoogle(limite)
    marca = _disjuntor.set(disjuntor)
    try:
        yield disjuntor
    finally:
        _disjuntor.reset(marca)


_orcamento: ContextVar[OrcamentoDaGeracao | None] = ContextVar("orcamento_da_geracao", default=None)
_cobranca_da_geracao: ContextVar[Callable[[], None] | None] = ContextVar("cobranca_da_geracao", default=None)


def definir_cobranca_da_geracao(funcao: Callable[[], None] | None) -> Token:
    """A rota da geração guarda aqui o teto DIÁRIO do tráfego da geração (categoria própria do limitador)."""

    return _cobranca_da_geracao.set(funcao)


def restaurar_cobranca_da_geracao(marca: Token) -> None:
    _cobranca_da_geracao.reset(marca)


def orcamento_atual() -> OrcamentoDaGeracao | None:
    return _orcamento.get()


@contextmanager
def orcamento_da_geracao() -> Iterator[OrcamentoDaGeracao]:
    orcamento = OrcamentoDaGeracao()
    marca = _orcamento.set(orcamento)
    try:
        yield orcamento
    finally:
        _orcamento.reset(marca)
