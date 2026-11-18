"""Matriz de deslocamento na Routes API. Não grava trajeto e não reordena sozinha."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado
from app.mapas.cliente import classificar_falha, obter_cliente
from app.mapas.deslocamento import Ponto
from app.mapas.erros import RespostaDoGoogleMapsInesperada

_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
_MASCARA = "originIndex,destinationIndex,distanceMeters,duration,condition"
_MODOS = {
    "carro": "DRIVE",
    "caminhada": "WALK",
    "bicicleta": "BICYCLE",
    "transporte_publico": "TRANSIT",
}
_ELEMENTOS_NO_MAXIMO = 625
_ELEMENTOS_TRANSITO = 100


class Matriz:
    """Distância e tempo entre os índices do dia. A diagonal não entra na soma."""

    def __init__(self, tamanho: int) -> None:
        self.tamanho = tamanho
        self.distancia: list[list[int | None]] = [
            [None for _ in range(tamanho)] for _ in range(tamanho)
        ]
        self.tempo: list[list[int | None]] = [
            [None for _ in range(tamanho)] for _ in range(tamanho)
        ]

    def preencher(self, origem: int, destino: int, distancia: int, tempo: int) -> None:
        if origem == destino:
            return
        if not 0 <= origem < self.tamanho or not 0 <= destino < self.tamanho:
            raise RespostaDoGoogleMapsInesperada()
        self.distancia[origem][destino] = distancia
        self.tempo[origem][destino] = tempo

    def custo(self, ordem: tuple[int, ...]) -> tuple[int, int] | None:
        """Tempo e distância da sequência. Um trecho sem medida anula a soma."""

        tempo = 0
        distancia = 0
        for saida, chegada in zip(ordem, ordem[1:]):
            trecho_tempo = self.tempo[saida][chegada]
            trecho_distancia = self.distancia[saida][chegada]
            if trecho_tempo is None or trecho_distancia is None:
                return None
            tempo += trecho_tempo
            distancia += trecho_distancia
        return tempo, distancia


def montar_matriz(
    pontos: list[Ponto],
    transporte: str,
    *,
    evitar_pedagios: bool = False,
    partida: str | None = None,
) -> tuple[dict[str, object], str]:
    """Monta o corpo e a máscara. A chave não entra em nenhum dos dois."""

    quantidade = len(pontos)
    teto = _ELEMENTOS_TRANSITO if transporte == "transporte_publico" else _ELEMENTOS_NO_MAXIMO
    if quantidade * quantidade > teto:
        raise CalculoDeRotaRecusado("O dia excede o limite de elementos da matriz de rotas.")
    modo = _MODOS[transporte]
    corpo: dict[str, object] = {
        "origins": [_origem(ponto, modo, evitar_pedagios) for ponto in pontos],
        "destinations": [_destino(ponto) for ponto in pontos],
        "travelMode": modo,
        "languageCode": "pt-BR",
    }
    if modo == "DRIVE":
        corpo["routingPreference"] = "TRAFFIC_UNAWARE"
    if modo == "TRANSIT":
        corpo["departureTime"] = partida
    return corpo, _MASCARA


async def calcular_matriz_no_google(
    configuracao: Configuracao,
    pontos: list[Ponto],
    transporte: str,
    *,
    evitar_pedagios: bool = False,
    partida: str | None = None,
) -> Matriz:
    """Uma chamada mede todos os pares. A ordem do dia continua por conta de quem chama."""

    corpo, mascara = montar_matriz(
        pontos,
        transporte,
        evitar_pedagios=evitar_pedagios,
        partida=partida,
    )
    cliente = obter_cliente(configuracao)
    try:
        resposta = await cliente.post(_URL, headers={"X-Goog-FieldMask": mascara}, json=corpo)
        resposta.raise_for_status()
        conteudo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_matriz(conteudo, len(pontos))


def ler_matriz(corpo: object, tamanho: int) -> Matriz:
    """Lê os pares com rota. Par ausente ou sem medida permanece vazio."""

    if not isinstance(corpo, list):
        raise RespostaDoGoogleMapsInesperada()
    matriz = Matriz(tamanho)
    for item in corpo:
        if not isinstance(item, dict):
            raise RespostaDoGoogleMapsInesperada()
        origem = item.get("originIndex")
        destino = item.get("destinationIndex")
        if isinstance(origem, bool) or isinstance(destino, bool):
            raise RespostaDoGoogleMapsInesperada()
        if not isinstance(origem, int) or not isinstance(destino, int):
            raise RespostaDoGoogleMapsInesperada()
        if origem == destino or item.get("condition") != "ROUTE_EXISTS":
            continue
        medida = _medida(item)
        if medida is None:
            continue
        matriz.preencher(origem, destino, medida[0], medida[1])
    return matriz


def _origem(ponto: Ponto, modo: str, evitar_pedagios: bool) -> dict[str, object]:
    item: dict[str, object] = {"waypoint": _waypoint(ponto)}
    if modo == "DRIVE" and evitar_pedagios:
        item["routeModifiers"] = {"avoidTolls": True}
    return item


def _destino(ponto: Ponto) -> dict[str, object]:
    return {"waypoint": _waypoint(ponto)}


def _waypoint(ponto: Ponto) -> dict[str, object]:
    return {
        "location": {
            "latLng": {
                "latitude": float(ponto.latitude),
                "longitude": float(ponto.longitude),
            }
        }
    }


def _medida(item: dict[str, object]) -> tuple[int, int] | None:
    distancia = item.get("distanceMeters")
    if isinstance(distancia, bool) or not isinstance(distancia, int) or distancia < 0:
        return None
    segundos = _segundos(item.get("duration"))
    if segundos is None:
        return None
    return distancia, segundos


def _segundos(valor: object) -> int | None:
    if not isinstance(valor, str) or not valor.endswith("s") or len(valor) < 2:
        return None
    try:
        numero = Decimal(valor[:-1])
    except InvalidOperation:
        return None
    if numero < 0:
        return None
    return int(numero.to_integral_value(rounding=ROUND_HALF_UP))
