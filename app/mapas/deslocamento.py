"""Cálculo de deslocamento na Routes API. Não otimiza a ordem e não grava trajeto."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, CoordenadasAusentes
from app.mapas.cliente import classificar_falha, enviar, obter_cliente
from app.mapas.erros import RespostaDoGoogleMapsInesperada, RotaDoGoogleNaoEncontrada

_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
_MASCARA = "routes.distanceMeters,routes.duration,routes.legs.distanceMeters,routes.legs.duration"
# A linha vem por perna (cada trecho tem a sua). Não se pede a linha da rota inteira.
_MASCARA_COM_LINHA = _MASCARA + ",routes.legs.polyline.encodedPolyline"
_MODOS = {
    "carro": "DRIVE",
    "caminhada": "WALK",
    "bicicleta": "BICYCLE",
    "transporte_publico": "TRANSIT",
}
_INTERMEDIARIOS_NO_MAXIMO = 25


class Ponto:
    """Coordenada já validada. Latitude e longitude ficam em graus decimais."""

    def __init__(self, latitude: Decimal, longitude: Decimal) -> None:
        self.latitude = latitude
        self.longitude = longitude


class TrechoMedido:
    """Um trecho consecutivo. A linha só vem quando a máscara a pediu."""

    def __init__(
        self,
        distancia_em_metros: int,
        tempo_em_segundos: int,
        polilinha: str | None,
    ) -> None:
        self.distancia_em_metros = distancia_em_metros
        self.tempo_em_segundos = tempo_em_segundos
        self.polilinha = polilinha


def montar_rota(
    origem: Ponto,
    destino: Ponto,
    intermediarios: list[Ponto],
    transporte: str,
    *,
    evitar_pedagios: bool = False,
    partida: str | None = None,
    incluir_linha: bool,
) -> tuple[dict[str, object], str]:
    """Monta o corpo e a máscara. A chave não entra em nenhum dos dois."""

    if len(intermediarios) > _INTERMEDIARIOS_NO_MAXIMO:
        raise CalculoDeRotaRecusado("O dia excede o limite de 27 paradas do cálculo.")
    modo = _MODOS[transporte]
    corpo: dict[str, object] = {
        "origin": waypoint_do_ponto(origem),
        "destination": waypoint_do_ponto(destino),
        "travelMode": modo,
        "computeAlternativeRoutes": False,
        "languageCode": "pt-BR",
        "units": "METRIC",
    }
    if intermediarios:
        corpo["intermediates"] = [waypoint_do_ponto(ponto) for ponto in intermediarios]
    if modo == "DRIVE":
        corpo["routingPreference"] = "TRAFFIC_UNAWARE"
        if evitar_pedagios:
            corpo["routeModifiers"] = {"avoidTolls": True}
    if modo == "TRANSIT":
        corpo["departureTime"] = partida
    return corpo, _MASCARA_COM_LINHA if incluir_linha else _MASCARA


async def calcular_no_google(
    configuracao: Configuracao,
    origem: Ponto,
    destino: Ponto,
    intermediarios: list[Ponto],
    transporte: str,
    *,
    evitar_pedagios: bool = False,
    partida: str | None = None,
    incluir_linha: bool,
) -> list[TrechoMedido]:
    """Mede a sequência informada. A quantidade de trechos precisa bater com os pontos."""

    corpo, mascara = montar_rota(
        origem,
        destino,
        intermediarios,
        transporte,
        evitar_pedagios=evitar_pedagios,
        partida=partida,
        incluir_linha=incluir_linha,
    )
    cliente = obter_cliente(configuracao)
    try:
        resposta = await enviar(cliente, "post", _URL, tipo="routes", repetir=False, headers={"X-Goog-FieldMask": mascara}, json=corpo)
        resposta.raise_for_status()
        conteudo = resposta.json()
    except (TypeError, ValueError):
        raise RespostaDoGoogleMapsInesperada() from None
    except Exception as erro:
        raise classificar_falha(erro) from None
    return ler_rota(conteudo, 1 + len(intermediarios), incluir_linha)


def ler_rota(corpo: object, trechos_esperados: int, incluir_linha: bool) -> list[TrechoMedido]:
    """Lê distância e tempo. Lista vazia ou medida ausente não vira zero inventado."""

    if not isinstance(corpo, dict):
        raise RespostaDoGoogleMapsInesperada()
    rotas = corpo.get("routes")
    if not isinstance(rotas, list):
        raise RespostaDoGoogleMapsInesperada()
    if not rotas:
        raise RotaDoGoogleNaoEncontrada()
    rota = rotas[0]
    if not isinstance(rota, dict):
        raise RespostaDoGoogleMapsInesperada()
    pernas = rota.get("legs")
    if not isinstance(pernas, list) or len(pernas) != trechos_esperados:
        raise RotaDoGoogleNaoEncontrada()
    # Com uma só perna a linha da rota é a da perna: resposta antiga continua valendo.
    linha_unica = _linha(rota.get("polyline")) if incluir_linha and trechos_esperados == 1 else None
    medidas = []
    for perna in pernas:
        linha = _linha(perna.get("polyline")) if incluir_linha and isinstance(perna, dict) else None
        medida = _perna(perna, linha or linha_unica)
        if medida is None:
            raise RotaDoGoogleNaoEncontrada()
        medidas.append(medida)
    return medidas


def ponto_de(latitude: Decimal | None, longitude: Decimal | None) -> Ponto:
    """Recusa coordenada ausente ou fora do intervalo antes de chamar o Google."""

    if latitude is None or longitude is None:
        raise CoordenadasAusentes()
    if latitude < -90 or latitude > 90 or longitude < -180 or longitude > 180:
        raise CoordenadasAusentes()
    return Ponto(latitude, longitude)


def waypoint_do_ponto(ponto: Ponto) -> dict[str, object]:
    return {
        "location": {
            "latLng": {
                "latitude": float(ponto.latitude),
                "longitude": float(ponto.longitude),
            }
        }
    }


def _perna(perna: object, linha: str | None) -> TrechoMedido | None:
    if not isinstance(perna, dict):
        return None
    distancia = perna.get("distanceMeters")
    if isinstance(distancia, bool) or not isinstance(distancia, int) or distancia < 0:
        return None
    segundos = segundos_da_duracao(perna.get("duration"))
    if segundos is None:
        return None
    return TrechoMedido(distancia, segundos, linha)


def segundos_da_duracao(valor: object) -> int | None:
    if not isinstance(valor, str) or not valor.endswith("s") or len(valor) < 2:
        return None
    try:
        numero = Decimal(valor[:-1])
    except InvalidOperation:
        return None
    if numero < 0:
        return None
    return int(numero.to_integral_value(rounding=ROUND_HALF_UP))


def _linha(valor: object) -> str | None:
    if not isinstance(valor, dict):
        return None
    texto = valor.get("encodedPolyline")
    if not isinstance(texto, str) or not texto.strip():
        return None
    return texto
