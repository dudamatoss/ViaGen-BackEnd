"""Limites de uso em memória (AUD-02). Um `Limitador` por processo.

LIMITAÇÕES, declaradas de propósito (detalhes em `docs/limites.md`):
- a contagem mora na memória do processo e **zera ao reiniciar**;
- **não vale entre processos ou instâncias**: cada worker conta sozinho;
- o IP do cliente só é confiável quando o BFF o envia em `X-Viagen-IP-Cliente` por uma conexão
  de proxy confiável (`app/ip_do_cliente.py`); sem isso (proxy confiável sem cabeçalho válido) o IP é desconhecido: sem balde de cadastro por IP
  e sem atraso de login por e-mail+IP, ficam o teto por e-mail e o global;
- por isso a cota diária de IA também consulta o banco (`app/servicos/cota.py`).

Nada aqui usa dado pessoal além de uma chave em memória (e-mail normalizado, IP do
cliente ou UUID da conta), que nunca é registrada em log.
"""

import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import contextmanager
from typing import Iterator

from app.configuracao import Limites
from app.erros import LimiteExcedido
from app.ip_do_cliente import SEM_IP
from app.seguranca import registrar_evento

_UM_DIA = 24 * 60 * 60
_UMA_HORA = 60 * 60
_MAXIMO_DE_CHAVES = 50_000

MENSAGEM_LOGIN = "Muitas tentativas de entrada. Aguarde um pouco e tente de novo."
MENSAGEM_CADASTRO = "Muitas tentativas de cadastro. Aguarde um pouco e tente de novo."
MENSAGEM_COTA = "Você atingiu o limite diário deste recurso. Tente novamente mais tarde."
MENSAGEM_SIMULTANEA = "Já existe uma geração de roteiro em andamento. Aguarde ela terminar."

CATEGORIA_ASSISTENTE = "assistente"
CATEGORIA_GERACAO = "geracao"
CATEGORIA_GOOGLE = "google"
CATEGORIA_RETOMADA = "retomada"  # T18: retomadas por rascunho (chave: usuário:proposta)
CATEGORIA_GOOGLE_GERACAO = "google_geracao"  # T18: teto diário do tráfego do Google feito PELA geração
CATEGORIA_BUSCA_WEB = "busca_web"


SEM_IP_PADRAO = "-"  # chamada sem IP (testes/uso interno): chave comum; não é o "IP desconhecido"


def normalizar_email(email: str) -> str:
    return email.strip().lower()


def _chave_email(email: str) -> str:
    return "e:" + normalizar_email(email)


def _chave_par(email: str, ip: str) -> str:
    return f"p:{normalizar_email(email)}|{ip}"


class Limitador:
    """Contadores em memória. Não é seguro entre threads; o FastAPI roda um laço só."""

    def __init__(self, limites: Limites, relogio: Callable[[], float] = time.monotonic) -> None:
        self._limites = limites
        self._relogio = relogio
        # login: atraso por (e-mail, IP) e um teto por e-mail, qualquer que seja o IP
        self._falhas_par: OrderedDict[str, deque[float]] = OrderedDict()
        self._falhas_email: OrderedDict[str, deque[float]] = OrderedDict()
        self._bloqueado_ate: OrderedDict[str, float] = OrderedDict()
        self._usos: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._em_voo: dict[str, int] = {}
        self._cadastros: OrderedDict[str, deque[float]] = OrderedDict()
        self._cadastros_ip: OrderedDict[str, deque[float]] = OrderedDict()
        self._cadastros_globais: deque[float] = deque()

    # -- login ---------------------------------------------------------------

    @staticmethod
    def _chaves_de_login(email: str, ip: str) -> tuple[str, ...]:
        if ip == SEM_IP:
            return (_chave_email(email),)
        return (_chave_par(email, ip), _chave_email(email))

    def verificar_login(self, email: str, ip: str = SEM_IP_PADRAO) -> None:
        """Recusa com 429 enquanto algum atraso (do par e-mail+IP ou do e-mail) estiver valendo.

        Não conta como falha. O atraso do par protege a dona da conta de quem erra a senha dela
        de outro IP; o do e-mail só pesa depois de muitas falhas vindas de IPs variados.
        """

        agora = self._relogio()
        espera = 0
        for chave in self._chaves_de_login(email, ip):
            ate = self._bloqueado_ate.get(chave)
            if ate is None:
                continue
            if ate > agora:
                espera = max(espera, math.ceil(ate - agora))
            else:
                del self._bloqueado_ate[chave]
        if espera:
            registrar_evento("login_limitado", espera=espera)
            raise LimiteExcedido(MENSAGEM_LOGIN, espera)

    def registrar_falha_de_login(self, email: str, ip: str = SEM_IP_PADRAO) -> None:
        janela = self._limites.viagen_limite_login_janela_minutos * 60
        agora = self._relogio()
        if ip != SEM_IP:  # IP desconhecido: sem atraso por par; vale só o teto por e-mail
            self._registrar_falha(
                self._falhas_par, _chave_par(email, ip), self._limites.viagen_limite_login_falhas, agora, janela, "par"
            )
        self._registrar_falha(
            self._falhas_email,
            _chave_email(email),
            self._limites.viagen_limite_login_falhas_por_email,
            agora,
            janela,
            "email",
        )

    def _registrar_falha(self, mapa, chave, limite, agora, janela, escopo) -> None:
        falhas = mapa.setdefault(chave, deque())
        mapa.move_to_end(chave)
        self._podar(falhas, agora, janela)
        falhas.append(agora)
        excesso = len(falhas) - limite
        if excesso >= 0:
            atraso = min(
                self._limites.viagen_limite_login_atraso_inicial_segundos * (2 ** min(excesso, 30)),
                self._limites.viagen_limite_login_atraso_maximo_segundos,
            )
            self._bloqueado_ate[chave] = agora + atraso
            self._bloqueado_ate.move_to_end(chave)
            registrar_evento("login_falhas_acima_do_limite", escopo=escopo, falhas=len(falhas), atraso=atraso)
        self._limitar_tamanho(mapa)
        self._limitar_tamanho(self._bloqueado_ate)

    def registrar_sucesso_de_login(self, email: str, ip: str = SEM_IP_PADRAO) -> None:
        """Login certo zera a contagem do par e a do e-mail (só o dono acerta a senha)."""

        for chave in self._chaves_de_login(email, ip):
            self._bloqueado_ate.pop(chave, None)
        self._falhas_par.pop(_chave_par(email, ip), None)
        self._falhas_email.pop(_chave_email(email), None)

    # -- cadastro --------------------------------------------------------------

    def registrar_cadastro(self, email: str, ip: str = SEM_IP_PADRAO) -> None:
        """Conta uma tentativa de cadastro por e-mail, por IP e no total, por hora."""

        chave = normalizar_email(email)
        agora = self._relogio()
        globais = self._cadastros_globais
        self._podar(globais, agora, _UMA_HORA)
        proprias = self._cadastros.setdefault(chave, deque())
        self._cadastros.move_to_end(chave)
        self._podar(proprias, agora, _UMA_HORA)
        do_ip: deque[float] | None = None
        if ip != SEM_IP:  # IP desconhecido: sem balde por IP; ficam e-mail e global
            do_ip = self._cadastros_ip.setdefault(ip, deque())
            self._cadastros_ip.move_to_end(ip)
            self._podar(do_ip, agora, _UMA_HORA)
        excedidos = [("email", proprias, self._limites.viagen_limite_cadastro_por_email_hora)]
        if do_ip is not None:
            excedidos.append(("ip", do_ip, self._limites.viagen_limite_cadastro_por_ip_hora))
        excedidos.append(("global", globais, self._limites.viagen_limite_cadastro_global_hora))
        for escopo, registros, limite in excedidos:
            if len(registros) >= limite:
                espera = max(1, math.ceil(registros[0] + _UMA_HORA - agora))
                registrar_evento("cadastro_limitado", escopo=escopo, espera=espera)
                raise LimiteExcedido(MENSAGEM_CADASTRO, espera)
        proprias.append(agora)
        if do_ip is not None:
            do_ip.append(agora)
        globais.append(agora)
        self._limitar_tamanho(self._cadastros)
        self._limitar_tamanho(self._cadastros_ip)

    # -- cotas diárias por usuário -----------------------------------------------

    def usos(self, usuario: str, categoria: str) -> int:
        usos = self._usos.get((usuario, categoria))
        if usos is None:
            return 0
        self._podar(usos, self._relogio(), _UM_DIA)
        return len(usos)

    def consumir(
        self,
        usuario: str,
        categoria: str,
        limite: int,
        *,
        ja_usado: int = 0,
        espera_do_banco: int | None = None,
    ) -> None:
        """Gasta 1 uso das últimas 24 h ou levanta 429.

        `ja_usado` é a contagem durável (banco) do mesmo período. Vale o maior
        entre ela e a da memória, para a cota sobreviver a um reinício sem
        perder o que acabou de ser consumido neste processo.
        """

        agora = self._relogio()
        chave = (usuario, categoria)
        usos = self._usos.setdefault(chave, deque())
        self._usos.move_to_end(chave)
        self._podar(usos, agora, _UM_DIA)
        if max(len(usos), ja_usado) >= limite:
            if len(usos) >= limite:
                espera = max(1, math.ceil(usos[0] + _UM_DIA - agora))
            else:
                # só o banco atingiu o limite: espera até a geração mais antiga da janela sair dela (O1)
                espera = max(1, espera_do_banco or _UM_DIA)
            registrar_evento("cota_diaria_excedida", categoria=categoria, limite=limite)
            raise LimiteExcedido(MENSAGEM_COTA, espera)
        usos.append(agora)
        self._limitar_tamanho(self._usos)

    def devolver(self, usuario: str, categoria: str) -> None:
        """Devolve o último uso gasto (pedido que não custou nada, como devolver a geração já aberta)."""

        usos = self._usos.get((usuario, categoria))
        if usos:
            usos.pop()

    def exigir_folga(self, usuario: str, categoria: str, limite: int) -> None:
        """Recusa com 429 se a cota já acabou, sem gastar um uso. Pré-checagem das rotas do Google."""

        if self.usos(usuario, categoria) >= limite:
            usos = self._usos[(usuario, categoria)]
            espera = max(1, math.ceil(usos[0] + _UM_DIA - self._relogio()))
            registrar_evento("cota_diaria_excedida", categoria=categoria, limite=limite)
            raise LimiteExcedido(MENSAGEM_COTA, espera)

    # -- geração simultânea --------------------------------------------------------

    @contextmanager
    def geracao_em_andamento(self, usuario: str) -> Iterator[None]:
        limite = self._limites.viagen_limite_geracoes_simultaneas
        if self._em_voo.get(usuario, 0) >= limite:
            registrar_evento("geracao_simultanea_recusada", limite=limite)
            raise LimiteExcedido(MENSAGEM_SIMULTANEA, 30)
        self._em_voo[usuario] = self._em_voo.get(usuario, 0) + 1
        try:
            yield
        finally:
            restante = self._em_voo.get(usuario, 1) - 1
            if restante <= 0:
                self._em_voo.pop(usuario, None)
            else:
                self._em_voo[usuario] = restante

    # -- manutenção -----------------------------------------------------------------

    @staticmethod
    def _podar(registros: deque[float], agora: float, janela: float) -> None:
        while registros and registros[0] <= agora - janela:
            registros.popleft()

    @staticmethod
    def _limitar_tamanho(mapa: OrderedDict) -> None:
        while len(mapa) > _MAXIMO_DE_CHAVES:
            mapa.popitem(last=False)
