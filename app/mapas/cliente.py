"""Cliente HTTP do Google Maps Platform. Não pesquisa lugar nem calcula rota."""

import asyncio
import hashlib
import logging
import random

import httpx

from app.mapas import medicao
import time

from app.mapas.uso import cobrar_chamada_ao_google, disjuntor_atual, e_consulta_interna, prazo_atual

from app.configuracao import Configuracao
from app.mapas.erros import (
    ChaveDoGoogleMapsAusente,
    CredenciaisDoGoogleMapsRecusadas,
    ErroDoGoogleMaps,
    GoogleMapsIndisponivel,
    LimiteDoGoogleMapsExcedido,
    PrazoDoGoogleMapsEsgotado,
    RespostaDoGoogleMapsInesperada,
)

_registro = logging.getLogger("viagen.mapas")
_cliente: httpx.AsyncClient | None = None
_marca: tuple[str, float] | None = None
# T18 (BE-A1): repetição de falha transitória. Valores de `Configuracao` (`viagen_google_tentativas_extras`) entram em
# `obter_cliente`; o padrão do módulo é o mesmo da configuração.
_tentativas_extras = 2
ESPERA_BASE_EM_SEGUNDOS = 0.4
ESPERA_MAXIMA_EM_SEGUNDOS = 3.0
_dormir = asyncio.sleep  # os testes trocam por um dublê que não espera


async def _contar_chamada(_requisicao: httpx.Request) -> None:
    """Gancho de cada requisição ao Google: gasta a cota do usuário atual (R2 do Lote D).

    Consulta interna (contexto da cidade, autocomplete da resolução de lugares), feita dentro de
    `consulta_interna()`, não gasta a cota da pessoa (U2, Tarefa 13).
    """

    if e_consulta_interna():
        return
    cobrar_chamada_ao_google()


def _resumo(chave: str) -> str:
    return hashlib.sha256(chave.encode()).hexdigest()


def obter_cliente(configuracao: Configuracao) -> httpx.AsyncClient:
    """Devolve o cliente do processo. Não abre conexão e não chama o Google."""

    global _cliente, _marca
    chave = configuracao.google_maps_api_key
    if not chave:
        raise ChaveDoGoogleMapsAusente()
    marca = (_resumo(chave), configuracao.google_maps_timeout)
    global _tentativas_extras
    _tentativas_extras = max(0, int(getattr(configuracao, "viagen_google_tentativas_extras", 2)))
    if _cliente is not None and _marca == marca:
        return _cliente
    anterior = _cliente
    _cliente = httpx.AsyncClient(
        timeout=httpx.Timeout(configuracao.google_maps_timeout),
        headers={"X-Goog-Api-Key": chave},
        event_hooks={"request": [_contar_chamada]},
    )
    _marca = marca
    if anterior is not None:
        _agendar_fechamento(anterior)
    return _cliente


async def encerrar_cliente() -> None:
    """Fecha o cliente guardado. O próximo uso cria outro."""

    global _cliente, _marca
    cliente = _cliente
    _cliente = None
    _marca = None
    if cliente is not None:
        await cliente.aclose()


def classificar_falha(erro: BaseException) -> ErroDoGoogleMaps:
    """Traduz uma falha de transporte. O retorno não repete a chave nem o corpo.

    Um `ErroDoGoogleMaps` que já nasceu aqui dentro (como `CotaDoGoogleExcedida`, levantada pelo
    gancho de contagem) volta como está: reclassificá-lo o transformaria em "Google
    indisponível" e esconderia o 429 `limite_excedido` (B1 da rodada 3).
    """

    if isinstance(erro, ErroDoGoogleMaps):
        return erro
    if isinstance(erro, httpx.TimeoutException):
        falha: ErroDoGoogleMaps = PrazoDoGoogleMapsEsgotado()
    elif isinstance(erro, httpx.HTTPStatusError):
        falha = classificar_status(erro.response.status_code)
        status_do_google, mensagem_do_google = _motivo_do_google(erro.response)
        # T14-44: o `status` do Google é uma enumeração (INVALID_ARGUMENT...); a `message` é texto livre que pode
        # repetir o que foi pedido. Ela só sai em DEBUG.
        _registro.warning("mapas http status=%s motivo=%s", erro.response.status_code, status_do_google)
        _registro.debug("mapas http mensagem=%s", mensagem_do_google)
    elif isinstance(erro, httpx.HTTPError):
        falha = GoogleMapsIndisponivel()
    else:
        falha = GoogleMapsIndisponivel()
    _registro.warning("mapas codigo=%s", type(falha).__name__)
    return falha


def _motivo_do_google(resposta: httpx.Response) -> tuple[str, str]:
    """(`status`, `message`) do corpo de erro do Google (sem a chave), curtos. Falha ao ler = vazios."""

    try:
        corpo = resposta.json().get("error", {})
        return str(corpo.get("status", ""))[:40], str(corpo.get("message", ""))[:160].replace("\n", " ")
    except Exception:  # noqa: BLE001 - só diagnóstico
        return "", ""


def classificar_status(status: int) -> ErroDoGoogleMaps:
    """Traduz o status HTTP. O número não entra na mensagem."""

    if status in (401, 403):
        return CredenciaisDoGoogleMapsRecusadas()
    if status == 429:
        return LimiteDoGoogleMapsExcedido()
    if status >= 500:
        return GoogleMapsIndisponivel()
    return RespostaDoGoogleMapsInesperada()


def _agendar_fechamento(cliente: httpx.AsyncClient) -> None:
    fechar = cliente.aclose()
    try:
        ciclo = asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(fechar)
        return
    ciclo.create_task(fechar)


def e_transitoria(erro: BaseException) -> bool:
    """Falha que vale repetir: timeout, falha de conexão, 5xx e 429 **do Google**.

    Nunca: `CotaDoGoogleExcedida` (limite do ViaGen, levantada pelo gancho antes de sair), credencial recusada, 4xx de
    pedido, resposta inválida e recusa de negócio. Repetir só gasta cota e dinheiro sem chance de mudar o resultado."""

    if isinstance(erro, ErroDoGoogleMaps):
        return False
    if isinstance(erro, httpx.HTTPStatusError):
        status = erro.response.status_code
        return status == 429 or status >= 500
    return isinstance(erro, httpx.TransportError)  # inclui TimeoutException, ConnectError, ReadError…


def _espera_da_tentativa(tentativa: int, erro: BaseException) -> float:
    """Backoff exponencial com jitter (metade a todo o valor). Respeita `Retry-After` do 429, no máximo o teto."""

    espera = min(ESPERA_BASE_EM_SEGUNDOS * (2**tentativa), ESPERA_MAXIMA_EM_SEGUNDOS)
    espera = random.uniform(espera / 2, espera)
    if isinstance(erro, httpx.HTTPStatusError):
        indicado = erro.response.headers.get("retry-after", "")
        if indicado.isdigit():
            espera = max(espera, min(float(indicado), ESPERA_MAXIMA_EM_SEGUNDOS))
    return espera


async def enviar(
    cliente: httpx.AsyncClient,
    metodo: str,
    url: str,
    *,
    tipo: str,
    repetir: bool = True,
    **parametros: object,
) -> httpx.Response:
    """`cliente.post/get` com contagem (`mapas/medicao.py`) e repetição de falha transitória (T18).

    Devolve a resposta quando o status é de sucesso **ou 4xx** (quem chama decide: 404 ≠ falha); levanta a exceção
    original (httpx ou `ErroDoGoogleMaps`) nos demais casos, para o chamador classificar como antes. Cada repetição é uma
    requisição de verdade: passa pelo gancho de cota/orçamento e é contada. 2 repetições no máximo, com backoff e jitter."""

    tentativas = (_tentativas_extras if repetir else 0) + 1
    disjuntor = disjuntor_atual()
    for numero in range(tentativas):
        if disjuntor is not None and disjuntor.aberto:
            medicao.contar_disjuntor()
            raise GoogleMapsIndisponivel()  # Google fora: nem sai a requisição (sem custo, sem gastar orçamento)
        medicao.contar(tipo)
        if e_consulta_interna():
            medicao.contar("internas")  # subconjunto de `tipo`: não gasta a cota da pessoa, mas o Google cobra
        try:
            resposta = await getattr(cliente, metodo)(url, **parametros)
            status = getattr(resposta, "status_code", 200)  # dublês de teste podem não ter o atributo
            if isinstance(status, int) and (status == 429 or status >= 500):
                resposta.raise_for_status()
            if disjuntor is not None:
                disjuntor.sucesso()  # o Google respondeu (mesmo 4xx): não está fora
            return resposta
        except Exception as erro:  # noqa: BLE001 - classificado abaixo; o que não repete sobe como estava
            if e_transitoria(erro) and disjuntor is not None:
                disjuntor.falha()
            if numero + 1 >= tentativas or not e_transitoria(erro) or (disjuntor is not None and disjuntor.aberto):
                raise
            espera = _espera_da_tentativa(numero, erro)
            prazo = prazo_atual()
            if prazo is not None and time.monotonic() + espera >= prazo:
                raise  # BE-13: sem tempo para outra tentativa dentro do teto da associação
            medicao.contar_repeticao()
            _registro.info("mapas repetindo tipo=%s tentativa=%s motivo=%s", tipo, numero + 2, type(erro).__name__)
            await _dormir(espera)
    raise GoogleMapsIndisponivel()  # inalcançável: o laço sempre devolve ou levanta
