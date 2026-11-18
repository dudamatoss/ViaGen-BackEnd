"""Máscara reduzida da identificação automática (R1.4). Sem chamada real ao Google."""

import asyncio

from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.mapas import pesquisa
from app.mapas.pesquisa import (
    _MASCARA_DA_BUSCA,
    _MASCARA_DA_IDENTIFICACAO,
    pesquisar_no_google,
)
from tests.test_pesquisa_lugar import _Cliente, _LUGAR, _Resposta, _configuracao

_PROIBIDOS = {
    "places.rating",
    "places.userRatingCount",
    "places.priceLevel",
    "places.regularOpeningHours",
    "places.internationalPhoneNumber",
    "places.websiteUri",
    "places.photos.name",
    "places.photos.widthPx",
    "places.photos.heightPx",
    "places.primaryTypeDisplayName",
}
_NECESSARIOS = {
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.addressComponents",
    "places.location",
    "places.types",
    "places.primaryType",
}


def _pedido() -> PedidoDePesquisa:
    return PedidoDePesquisa(texto="museu", destino="Lisboa", limite=5)


def _pesquisar(monkeypatch, **opcoes):
    cliente = _Cliente(_Resposta(200, {"places": [_LUGAR]}))
    monkeypatch.setattr(pesquisa, "obter_cliente", lambda _configuracao: cliente)
    resultados = asyncio.run(pesquisar_no_google(_configuracao(), _pedido(), **opcoes))
    return cliente, resultados


def test_mascara_da_identificacao_tem_so_o_necessario():
    campos = set(_MASCARA_DA_IDENTIFICACAO.split(","))

    assert campos == _NECESSARIOS
    assert not campos & _PROIBIDOS


def test_mascara_completa_da_pesquisa_do_usuario_nao_mudou():
    campos = set(_MASCARA_DA_BUSCA.split(","))

    assert _PROIBIDOS <= campos
    assert _NECESSARIOS <= campos


def test_identificacao_envia_a_mascara_reduzida(monkeypatch):
    cliente, resultados = _pesquisar(monkeypatch, para_identificacao=True)

    assert cliente.pedidos[0][2]["X-Goog-FieldMask"] == _MASCARA_DA_IDENTIFICACAO
    assert resultados[0].id_google == "ChIJ-museu"


def test_pesquisa_manual_segue_com_a_mascara_completa(monkeypatch):
    cliente, _ = _pesquisar(monkeypatch)

    assert cliente.pedidos[0][2]["X-Goog-FieldMask"] == _MASCARA_DA_BUSCA


def test_resposta_sem_campos_caros_ainda_e_lida(monkeypatch):
    minimo = {
        chave: _LUGAR[chave]
        for chave in ("id", "displayName", "formattedAddress", "addressComponents", "location", "types")
        if chave in _LUGAR
    }
    cliente = _Cliente(_Resposta(200, {"places": [minimo]}))
    monkeypatch.setattr(pesquisa, "obter_cliente", lambda _configuracao: cliente)

    resultado = asyncio.run(pesquisar_no_google(_configuracao(), _pedido(), para_identificacao=True))[0]

    assert resultado.latitude is not None and resultado.longitude is not None
    assert resultado.avaliacao is None and resultado.horarios is None and resultado.fotografias == []


def test_a_identificacao_de_parada_pede_a_mascara_reduzida(monkeypatch):
    from app.servicos import identificacao_de_parada as modulo

    recebido = {}

    async def busca(_configuracao, _pedido, **opcoes):
        recebido.update(opcoes)
        return []

    monkeypatch.setattr(modulo, "pesquisar_no_google", busca)
    ident = modulo.IdentificacaoDeParada(None, None, None, None, None, _configuracao())

    class _Parada:
        nome_da_parada = "Museu"
        cidade = "Lisboa"
        pais = "Portugal"

    asyncio.run(ident._busca(_Parada(), None))

    assert recebido == {"para_identificacao": True}
