"""Identificação de coordenada e meio da viagem. O Google é substituído."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, CoordenadasAusentes
from app.esquemas.deslocamento import PedidoDoDia
from app.esquemas.lugar import CadastroDeLugar
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.mapas.identificacao import (
    dentro_do_retangulo,
    eh_atividade_generica,
    mensagem_de_paradas_sem_lugar,
    resultado_unico,
)
from app.modelos.destino import Destino
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.identificacao_de_parada import IdentificacaoDeParada
from app.servicos.locomocao_da_viagem import TRANSPORTE_PADRAO

_INSTANTE = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
_DIA = uuid.uuid4()
_VIAGEM = uuid.uuid4()
_RETANGULO_RIO = (-23.1, -43.8, -22.7, -43.0)
_RETANGULO_LISBOA = (38.6, -9.3, 38.9, -9.0)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="d" * 32,
        google_maps_api_key="cole-aqui-a-chave-privada",
    )


def _parada(nome: str, cidade: str, pais: str = "Brasil", lugar: uuid.UUID | None = None) -> Parada:
    return Parada(
        id=uuid.uuid4(),
        id_do_dia=_DIA,
        ordem_no_dia=1,
        id_lugar=lugar,
        nome_da_parada=nome,
        cidade=cidade,
        pais=pais,
    )


def _lugar(
    identificador: uuid.UUID | None = None,
    codigo: str = "ChIJ-pao",
    latitude: str | None = None,
    longitude: str | None = None,
    cidade: str | None = "Rio de Janeiro",
) -> Lugar:
    return Lugar(
        id=identificador or uuid.uuid4(),
        id_google=codigo,
        nome_do_lugar="Pão de Açúcar",
        endereco_completo="Urca, Rio de Janeiro - RJ, Brasil",
        cidade=cidade,
        pais="Brasil",
        sigla_do_pais="BR",
        tipo_busca="busca_de_texto_no_google",
        latitude=None if latitude is None else Decimal(latitude),
        longitude=None if longitude is None else Decimal(longitude),
        data_consulta=_INSTANTE,
    )


def _destino(cidade: str = "Rio de Janeiro", codigo: str | None = "ChIJ-rio") -> Destino:
    return Destino(
        id=uuid.uuid4(),
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino=cidade,
        cidade=cidade,
        pais="Brasil",
        id_google_cidade=codigo,
    )


def _ponto(destino: Destino, nome: str, codigo: str, cidade: str | None = None) -> PontoDestino:
    return PontoDestino(
        id=uuid.uuid4(),
        id_do_destino=destino.id,
        ordem=1,
        nome=nome,
        id_google=codigo,
        cidade=cidade or destino.cidade,
        pais=destino.pais,
    )


def _cadastro(codigo: str = "ChIJ-pao", latitude: str = "-22.949", longitude: str = "-43.156") -> CadastroDeLugar:
    return CadastroDeLugar(
        id_google=codigo,
        nome_do_lugar="Pão de Açúcar",
        endereco_completo="Urca, Rio de Janeiro - RJ, Brasil",
        cidade="Rio de Janeiro",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal(latitude),
        longitude=Decimal(longitude),
        tipo_busca="busca_de_texto_no_google",
    )


def _resultado(
    codigo: str,
    nome: str,
    cidade: str,
    latitude: str,
    longitude: str,
    pais: str = "Brasil",
) -> ResultadoDePesquisa:
    return ResultadoDePesquisa(
        id_google=codigo,
        nome_do_lugar=nome,
        endereco_completo=f"{cidade}, {pais}",
        cidade=cidade,
        pais=pais,
        latitude=Decimal(latitude),
        longitude=Decimal(longitude),
    )


def _identificacao(destino: Destino | None = None, ponto: PontoDestino | None = None):
    sessao = AsyncMock()
    lugares = AsyncMock()
    paradas = AsyncMock()
    destinos = AsyncMock()
    pontos = AsyncMock()
    lugares.buscar_por_ids.return_value = []
    lugares.buscar_por_id_google.return_value = None
    destinos.listar.return_value = [] if destino is None else [destino]
    pontos.listar_dos_destinos.return_value = [] if ponto is None else [ponto]

    async def guardar(lugar: Lugar) -> Lugar:
        if lugar.id is None:
            lugar.id = uuid.uuid4()
        return lugar

    lugares.adicionar.side_effect = guardar
    servico = IdentificacaoDeParada(sessao, lugares, paradas, destinos, pontos, _configuracao())
    return servico, sessao, lugares, paradas


def test_coordenada_invalida_nao_entra_no_retangulo():
    from app.mapas.deslocamento import ponto_de

    assert dentro_do_retangulo(Decimal("-22.95"), Decimal("-43.16"), _RETANGULO_RIO) is True
    assert dentro_do_retangulo(Decimal("38.72"), Decimal("-9.14"), _RETANGULO_RIO) is False
    assert dentro_do_retangulo(Decimal("91"), Decimal("0"), _RETANGULO_RIO) is False
    with pytest.raises(CoordenadasAusentes):
        ponto_de(Decimal("91"), Decimal("0"))


def test_resultado_de_outra_cidade_nao_e_escolhido():
    parada = _parada("Pão de Açúcar", "Rio de Janeiro")
    outro = _resultado("ChIJ-belem", "Pão de Açúcar", "Belém", "-1.456", "-48.490")
    certo = _resultado("ChIJ-pao", "Pão de Açúcar", "Rio de Janeiro", "-22.949", "-43.156")
    assert resultado_unico([outro], parada, _RETANGULO_RIO) is None
    assert resultado_unico([outro, certo], parada, _RETANGULO_RIO) is certo
    assert resultado_unico([certo, _resultado("ChIJ-outro", "Pão de Açúcar", "Rio de Janeiro", "-22.980", "-43.250")], parada, _RETANGULO_RIO) is None


def test_parada_com_coordenada_gravada_nao_consulta_o_google(monkeypatch):
    destino = _destino()
    servico, sessao, lugares, _paradas = _identificacao(destino)
    lugar = _lugar(latitude="-22.949", longitude="-43.156")
    parada = _parada("Pão de Açúcar", "Rio de Janeiro", lugar=lugar.id)
    lugares.buscar_por_ids.return_value = [lugar]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("coordenada gravada não consulta o Google")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))

    assert pontos[0].latitude == Decimal("-22.949000")
    assert parada.id_lugar == lugar.id
    sessao.commit.assert_not_called()
    lugares.buscar_por_id_google.assert_not_called()


def test_place_id_sem_coordenada_grava_o_detalhe(monkeypatch):
    destino = _destino()
    ponto = _ponto(destino, "Pão de Açúcar", "ChIJ-pao")
    servico, sessao, lugares, paradas = _identificacao(destino, ponto)
    parada = _parada("Pão de Açúcar", "Rio de Janeiro")

    async def detalhe(*_args, **_kwargs):
        return _cadastro()

    async def viewport(*_args, **_kwargs):
        return _RETANGULO_RIO

    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr(
        "app.servicos.identificacao_de_parada.pesquisar_no_google",
        AsyncMock(side_effect=AssertionError("Place ID não pesquisa de novo")),
    )
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))

    assert pontos[0].longitude == Decimal("-43.156000")
    assert parada.id_lugar is not None
    lugares.adicionar.assert_awaited()
    paradas.atualizar.assert_awaited()
    sessao.commit.assert_awaited_once()


def test_busca_unica_na_cidade_grava_e_a_ambigua_nao(monkeypatch):
    destino = _destino(codigo=None)
    servico, sessao, lugares, _paradas = _identificacao(destino)
    parada = _parada("Museu do Amanhã", "Rio de Janeiro")
    unico = _resultado("ChIJ-amanha", "Museu do Amanhã", "Rio de Janeiro", "-22.894", "-43.179")

    async def busca(*_args, **_kwargs):
        return [unico]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))
    assert pontos[0].latitude == Decimal("-22.894000")
    lugares.adicionar.assert_awaited()

    ambiguo = _resultado("ChIJ-outro", "Museu do Amanhã", "Rio de Janeiro", "-22.980", "-43.250")

    async def varios(*_args, **_kwargs):
        return [unico, ambiguo]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", varios)
    servico._buscas.clear()
    outra = _parada("Museu do Amanhã", "Rio de Janeiro")
    with pytest.raises(CoordenadasAusentes) as erro:
        asyncio.run(servico.pontos(_VIAGEM, [outra]))
    assert "Museu do Amanhã" in str(erro.value)
    assert outra.id_lugar is None


def test_parada_sem_correspondencia_nao_inventa_coordenada(monkeypatch):
    destino = _destino()
    servico, sessao, lugares, _paradas = _identificacao(destino)
    parada = _parada("Lugar inexistente", "Rio de Janeiro")

    async def busca(*_args, **_kwargs):
        return [_resultado("ChIJ-belem", "Lugar inexistente", "Belém", "-1.456", "-48.490")]

    async def viewport(*_args, **_kwargs):
        return _RETANGULO_RIO

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    with pytest.raises(CoordenadasAusentes) as erro:
        asyncio.run(servico.pontos(_VIAGEM, [parada]))

    assert "Lugar inexistente" in str(erro.value)
    assert parada.id_lugar is None
    lugares.adicionar.assert_not_called()
    sessao.commit.assert_not_called()


def test_cidades_diferentes_nao_compartilham_lugar(monkeypatch):
    rio = _destino()
    lisboa = Destino(
        id=uuid.uuid4(),
        id_da_viagem=_VIAGEM,
        ordem_do_destino=2,
        nome_destino="Lisboa",
        cidade="Lisboa",
        pais="Portugal",
        id_google_cidade="ChIJ-lisboa",
    )
    servico, _sessao, _lugares, _paradas = _identificacao()
    servico._destinos.listar.return_value = [rio, lisboa]
    cristo_rio = _ponto(rio, "Cristo Redentor", "ChIJ-cristo-rio")
    cristo_lisboa = PontoDestino(
        id=uuid.uuid4(),
        id_do_destino=lisboa.id,
        ordem=1,
        nome="Cristo Rei",
        id_google="ChIJ-cristo-lisboa",
        cidade="Lisboa",
        pais="Portugal",
    )
    servico._pontos.listar_dos_destinos.return_value = [cristo_rio, cristo_lisboa]
    parada = _parada("Cristo Redentor", "Lisboa", "Portugal")

    async def busca(*_args, **_kwargs):
        return [
            _resultado(
                "ChIJ-cristo-rio",
                "Cristo Redentor",
                "Rio de Janeiro",
                "-22.951",
                "-43.210",
            )
        ]

    async def viewport(_cliente, codigo: str):
        if codigo == "ChIJ-rio":
            return _RETANGULO_RIO
        return _RETANGULO_LISBOA

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    with pytest.raises(CoordenadasAusentes) as erro:
        asyncio.run(servico.pontos(_VIAGEM, [parada]))
    assert "Cristo Redentor" in str(erro.value)
    assert parada.id_lugar is None


def test_atividade_generica_nao_escolhe_o_primeiro_resultado(monkeypatch):
    assert eh_atividade_generica("Almoço") is True
    assert eh_atividade_generica("Caminhada pela orla") is True
    assert eh_atividade_generica("Passeio pela orla de Copacabana") is True
    assert eh_atividade_generica("Museu do Amanhã") is False
    destino = _destino()
    servico, _sessao, lugares, _paradas = _identificacao(destino)
    parada = _parada("Caminhada pela orla", "Rio de Janeiro")

    async def proibido(*_args, **_kwargs):
        raise AssertionError("atividade genérica não consulta o Google")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)
    with pytest.raises(CoordenadasAusentes):
        asyncio.run(servico.pontos(_VIAGEM, [parada]))
    assert parada.id_lugar is None
    lugares.adicionar.assert_not_called()


def test_sigla_do_ponto_escolhe_o_place_id_sem_confundir_uuid(monkeypatch):
    destino = _destino()
    ponto = _ponto(destino, "MASP - Museu de Arte de São Paulo", "ChIJ-masp", cidade="São Paulo")
    destino.cidade = "São Paulo"
    destino.nome_destino = "São Paulo"
    servico, _sessao, lugares, paradas = _identificacao(destino, ponto)
    # G7: o desvio do ponto da pessoa exige nome IGUAL (antes bastava "MASP" estar contido no nome do ponto).
    parada = _parada("MASP - Museu de Arte de São Paulo", "São Paulo")
    cadastro = CadastroDeLugar(
        id_google="ChIJ-masp",
        nome_do_lugar="MASP - Museu de Arte de São Paulo",
        endereco_completo="Avenida Paulista, São Paulo - SP, Brasil",
        cidade="São Paulo",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal("-23.561"),
        longitude=Decimal("-46.656"),
        tipo_busca="busca_de_texto_no_google",
    )

    async def detalhe(*_args, **_kwargs):
        return cadastro

    async def viewport(*_args, **_kwargs):
        return (-23.8, -46.9, -23.3, -46.3)

    async def proibido(*_args, **_kwargs):
        raise AssertionError("Place ID conhecido não pesquisa de novo")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", detalhe)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))

    assert pontos[0].latitude == Decimal("-23.561000")
    assert parada.id_lugar is not None
    assert parada.id_lugar != cadastro.id_google
    lugares.adicionar.assert_awaited()
    paradas.atualizar.assert_awaited()


def test_place_id_ja_cadastrado_nao_duplica_o_lugar(monkeypatch):
    destino = _destino()
    ponto = _ponto(destino, "Pão de Açúcar", "ChIJ-pao")
    servico, _sessao, lugares, paradas = _identificacao(destino, ponto)
    existente = _lugar(codigo="ChIJ-pao", latitude="-22.949", longitude="-43.156")
    lugares.buscar_por_id_google.return_value = existente
    parada = _parada("Pão de Açúcar", "Rio de Janeiro")

    async def viewport(*_args, **_kwargs):
        return _RETANGULO_RIO

    async def proibido(*_args, **_kwargs):
        raise AssertionError("lugar já cadastrado não é buscado de novo")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.retangulo_da_cidade", viewport)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))

    assert pontos[0].latitude == Decimal("-22.949000")
    assert parada.id_lugar == existente.id
    lugares.adicionar.assert_not_called()
    paradas.atualizar.assert_awaited()


def test_resultado_sem_coordenada_nao_e_gravado(monkeypatch):
    destino = _destino(codigo=None)
    servico, _sessao, lugares, _paradas = _identificacao(destino)
    parada = _parada("Mirante sem ponto", "Rio de Janeiro")
    sem_ponto = _resultado("ChIJ-sem", "Mirante sem ponto", "Rio de Janeiro", "-22.900", "-43.180")
    sem_ponto = sem_ponto.model_copy(update={"latitude": None, "longitude": None})

    async def busca(*_args, **_kwargs):
        return [sem_ponto]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    with pytest.raises(CoordenadasAusentes):
        asyncio.run(servico.pontos(_VIAGEM, [parada]))
    assert parada.id_lugar is None
    lugares.adicionar.assert_not_called()


def test_associacao_continua_disponivel_na_leitura_seguinte(monkeypatch):
    destino = _destino(codigo=None)
    servico, _sessao, lugares, _paradas = _identificacao(destino)
    parada = _parada("Museu do Amanhã", "Rio de Janeiro")
    unico = _resultado("ChIJ-amanha", "Museu do Amanhã", "Rio de Janeiro", "-22.894", "-43.179")

    async def busca(*_args, **_kwargs):
        return [unico]

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", busca)
    asyncio.run(servico.associar(_VIAGEM, [parada]))
    assert parada.id_lugar is not None
    gravado = lugares.adicionar.await_args.args[0]
    lugares.buscar_por_ids.return_value = [gravado]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("lugar já associado não é pesquisado de novo")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    pontos = asyncio.run(servico.pontos(_VIAGEM, [parada]))
    assert pontos[0].latitude == Decimal("-22.894000")
    assert parada.id_lugar == gravado.id


def test_mensagem_nomeia_a_parada_e_nao_inventa_numero():
    texto = mensagem_de_paradas_sem_lugar(["Pão de Açúcar"])
    assert "Pão de Açúcar" in texto
    assert "inventada" in texto
    assert "0 m" not in texto


def test_o_meio_do_deslocamento_e_sempre_carro():
    # Tarefa 9: a preferência de locomoção foi descontinuada; não há mais recusa por meio ausente.
    assert TRANSPORTE_PADRAO == "carro"


def test_calculo_usa_sempre_carro_e_ignora_viagem_antiga_e_corpo(monkeypatch):
    # Tarefa 9: viagem antiga com meio "transporte_publico" e corpo "bicicleta" calculam em carro.
    servico, sessao = _deslocamento("transporte_publico")
    lugares = [uuid.uuid4(), uuid.uuid4()]
    primeira = _parada("Pão de Açúcar", "Rio de Janeiro", lugar=lugares[0])
    primeira.hora_de_inicio = time(11, 0)
    segunda = _parada("Museu do Amanhã", "Rio de Janeiro", lugar=lugares[1])
    primeira.ordem_no_dia = 1
    segunda.ordem_no_dia = 2
    servico._paradas.listar.return_value = [primeira, segunda]
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugares[0], "ChIJ-um", "-22.949", "-43.156"),
        _lugar(lugares[1], "ChIJ-dois", "-22.894", "-43.179"),
    ]
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        from app.mapas.deslocamento import TrechoMedido

        return [TrechoMedido(100, 60, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    asyncio.run(
        servico.calcular_dia(
            uuid.uuid4(),
            _VIAGEM,
            uuid.uuid4(),
            _DIA,
            PedidoDoDia(transporte="bicicleta", evitar_pedagios=False),
            _configuracao(),
        )
    )

    assert chamadas[0][0][4] == "carro"
    assert "partida" not in chamadas[0][1]
    assert "evitar_pedagios" not in chamadas[0][1]
    sessao.commit.assert_awaited()


@pytest.mark.parametrize("meio", [None, "", "indeciso", "moto", "aplicativo_ou_taxi", "a_pe"])
def test_viagem_antiga_sem_meio_ou_com_meio_sem_rota_agora_calcula_em_carro(monkeypatch, meio):
    # Antes: meio nulo, indeciso, moto ou aplicativo_ou_taxi era recusado (422). Agora o meio da
    # viagem não é lido: toda viagem antiga calcula em carro.
    servico, _sessao = _deslocamento(meio)
    lugares = [uuid.uuid4(), uuid.uuid4()]
    servico._paradas.listar.return_value = [
        _parada("Pão de Açúcar", "Rio de Janeiro", lugar=lugares[0]),
        _parada("Museu", "Rio de Janeiro", lugar=lugares[1]),
    ]
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugares[0], "ChIJ-um", "-22.949", "-43.156"),
        _lugar(lugares[1], "ChIJ-dois", "-22.894", "-43.179"),
    ]
    chamadas = []

    async def medir(*args, **_kwargs):
        from app.mapas.deslocamento import TrechoMedido

        chamadas.append(args)
        return [TrechoMedido(100, 60, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    asyncio.run(
        servico.calcular_dia(uuid.uuid4(), _VIAGEM, uuid.uuid4(), _DIA, PedidoDoDia(), _configuracao())
    )

    assert chamadas[0][4] == "carro"


def _deslocamento(meio: str) -> tuple[DeslocamentoServico, AsyncMock]:
    sessao = AsyncMock()
    sessao.in_transaction = MagicMock(return_value=False)  # T14-06
    sessao.expire = MagicMock()
    servico = DeslocamentoServico(sessao)
    servico._viagens = AsyncMock()
    servico._propostas = AsyncMock()
    servico._dias = AsyncMock()
    servico._paradas = AsyncMock()
    servico._lugares = AsyncMock()
    servico._destinos = AsyncMock()
    servico._pontos_destino = AsyncMock()
    servico._trajetos = AsyncMock()
    servico._viagens.pertence_ao_usuario.return_value = True
    servico._viagens.buscar_do_usuario.return_value = type("Viagem", (), {"meio_de_locomocao": meio, "evitar_pedagios": False, "id_lugar_aeroporto_chegada": None, "id_lugar_aeroporto_saida": None, "hora_de_chegada": None, "hora_de_saida": None, "antecedencia_da_saida_em_minutos": None})()
    servico._propostas.pertence_a_viagem.return_value = True

    class Dia:
        data_dia = date(2026, 11, 6)

    servico._dias.buscar_da_proposta.return_value = Dia()
    servico._trajetos.listar_por_saidas.return_value = []

    async def completar(linha):
        linha.id = uuid.uuid4()
        return linha

    servico._trajetos.adicionar.side_effect = completar
    return servico, sessao
