"""Traduz o meio gravado na viagem para a Routes API.

O questionário guarda a preferência em `viagens.meio_de_locomocao`.
O cálculo não escolhe outro meio quando a Routes API não tem a modalidade.
"""

from datetime import date, datetime, time, timezone

from app.erros import CalculoDeRotaRecusado

_PARA_ROTAS = {
    "carro": "carro",
    "a_pe": "caminhada",
    "bicicleta": "bicicleta",
    "transporte_publico": "transporte_publico",
}
_ROTULOS = {
    "carro": "Carro",
    "a_pe": "A pé",
    "bicicleta": "Bicicleta",
    "transporte_publico": "Transporte público",
    "aplicativo_ou_taxi": "Aplicativo ou táxi",
    "moto": "Moto",
    "indeciso": "Ainda não decidi",
}


def transporte_da_viagem(meio: str | None) -> str:
    """Devolve o código da Routes API. Meio ausente ou sem equivalente é recusado."""

    if meio is None or not meio.strip():
        raise CalculoDeRotaRecusado(
            "Esta viagem não tem meio de locomoção escolhido. "
            "O cálculo não escolhe outro meio no lugar dessa preferência."
        )
    codigo = meio.strip()
    if codigo == "indeciso":
        raise CalculoDeRotaRecusado(
            "O meio de locomoção desta viagem ainda não foi decidido. "
            "O cálculo não escolhe outro meio no lugar dessa preferência."
        )
    mapeado = _PARA_ROTAS.get(codigo)
    if mapeado is None:
        rotulo = _ROTULOS.get(codigo, codigo)
        raise CalculoDeRotaRecusado(
            f"O serviço de rotas não calcula o meio {rotulo}. "
            "O cálculo não usa outro meio no lugar dessa preferência."
        )
    return mapeado


def evitar_pedagio_no_carro(transporte: str, evitar_pedagios: bool) -> bool:
    """Pedágio só entra no cálculo de carro. Outro meio permanece o escolhido."""

    return transporte == "carro" and evitar_pedagios


def partida_do_transporte_publico(data_dia: date, hora: time | None) -> str:
    """Instante exigido pela Routes API no transporte público.

    A viagem não guarda fuso. O relógio da primeira parada, ou 09:00,
    é tratado como UTC do dia do roteiro.
    """

    relogio = hora if hora is not None else time(9, 0)
    return datetime.combine(data_dia, relogio, tzinfo=timezone.utc).isoformat()
