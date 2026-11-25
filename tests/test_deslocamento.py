"""Cálculo de deslocamento com cliente falso. Não chama o Google nem abre o banco."""

import asyncio
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, Conflito, CoordenadasAusentes, RecursoNaoEncontrado
from app.esquemas.deslocamento import PedidoDeTrecho, PedidoDoDia
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.mapas.deslocamento import (
    Ponto,
    TrechoMedido,
    calcular_no_google,
    ler_rota,
    montar_rota,
    ponto_de,
)
from app.mapas.erros import PrazoDoGoogleMapsEsgotado, RotaDoGoogleNaoEncontrada
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos
from app.rotas.planejamento import obter_servico_de_deslocamento
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

registrar_modelos()

_CHAVE = "cole-aqui-a-chave-privada"
_SEGREDO = "d" * 32
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.uuid4()
_PROPOSTA = uuid.uuid4()
_DIA = uuid.uuid4()
_INSTANTE = datetime(2026, 11, 6, 22, 0, tzinfo=timezone.utc)


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "segredo-de-teste",
        "viagen_jwt_segredo": _SEGREDO,
        "google_maps_api_key": _CHAVE,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def _ponto(latitude: str, longitude: str) -> Ponto:
    return Ponto(Decimal(latitude), Decimal(longitude))


def test_monta_os_meios_sem_otimizar_e_sem_a_chave():
    origem = _ponto("38.71", "-9.13")
    destino = _ponto("38.72", "-9.14")
    a_pe, mascara_pe = montar_rota(origem, destino, [], "caminhada", evitar_pedagios=False, partida=None, incluir_linha=True)
    carro, mascara_carro = montar_rota(origem, destino, [_ponto("38.715", "-9.135")], "carro", evitar_pedagios=True, partida=None, incluir_linha=False)
    publico, _ = montar_rota(origem, destino, [], "transporte_publico", evitar_pedagios=False, partida="2026-11-06T10:00:00+00:00", incluir_linha=False)
    bike, _ = montar_rota(origem, destino, [], "bicicleta", evitar_pedagios=False, partida=None, incluir_linha=False)

    assert a_pe["travelMode"] == "WALK"
    assert "routingPreference" not in a_pe
    assert "optimizeWaypointOrder" not in a_pe
    assert "routes.legs.polyline.encodedPolyline" in mascara_pe
    assert carro["travelMode"] == "DRIVE"
    assert carro["routingPreference"] == "TRAFFIC_UNAWARE"
    assert carro["routeModifiers"] == {"avoidTolls": True}
    assert "polyline" not in mascara_carro
    assert publico["travelMode"] == "TRANSIT"
    assert publico["departureTime"] == "2026-11-06T10:00:00+00:00"
    assert bike["travelMode"] == "BICYCLE"
    assert _CHAVE not in str(a_pe)


def test_leitura_rejeita_rota_vazia_e_medida_ausente():
    medida = ler_rota(
        {"routes": [{"legs": [{"distanceMeters": 1200, "duration": "90.6s"}], "polyline": {"encodedPolyline": "abc"}}]},
        1,
        True,
    )
    assert medida[0].distancia_em_metros == 1200
    assert medida[0].tempo_em_segundos == 91
    assert medida[0].polilinha == "abc"
    with pytest.raises(RotaDoGoogleNaoEncontrada):
        ler_rota({"routes": []}, 1, False)
    with pytest.raises(RotaDoGoogleNaoEncontrada):
        ler_rota({"routes": [{"legs": [{"duration": "10s"}]}]}, 1, False)
    with pytest.raises(RotaDoGoogleNaoEncontrada):
        ler_rota({"routes": [{"legs": [{"distanceMeters": 1, "duration": "10s"}]}]}, 2, False)


def test_coordenada_invalida_nao_chama_o_google():
    with pytest.raises(CoordenadasAusentes):
        ponto_de(None, Decimal("1"))
    with pytest.raises(CoordenadasAusentes):
        ponto_de(Decimal("91"), Decimal("0"))


def test_falha_de_comunicacao_nao_repete_a_chave(monkeypatch):
    with pytest.raises(Exception) as ausente:
        asyncio.run(
            calcular_no_google(
                _configuracao(google_maps_api_key=""),
                _ponto("1", "2"),
                _ponto("3", "4"),
                [],
                "caminhada",
                evitar_pedagios=False,
                partida=None,
                incluir_linha=False,
            )
        )
    assert "ChaveDoGoogleMapsAusente" in type(ausente.value).__name__

    class _Cliente:
        def __init__(self) -> None:
            self.pedidos = []

        async def post(self, url, headers=None, json=None):
            self.pedidos.append((url, headers, json))
            raise httpx.TimeoutException(_CHAVE)

    cliente = _Cliente()
    monkeypatch.setattr("app.mapas.deslocamento.obter_cliente", lambda _configuracao: cliente)
    with pytest.raises(PrazoDoGoogleMapsEsgotado) as erro:
        asyncio.run(
            calcular_no_google(
                _configuracao(),
                _ponto("1", "2"),
                _ponto("3", "4"),
                [],
                "caminhada",
                evitar_pedagios=False,
                partida=None,
                incluir_linha=False,
            )
        )

    assert _CHAVE not in str(erro.value)
    assert "key=" not in cliente.pedidos[0][0]


def _lugar(identificador: uuid.UUID, latitude: str | None, longitude: str | None) -> Lugar:
    return Lugar(
        id=identificador,
        id_google=f"google-{identificador.hex[:8]}",
        nome_do_lugar="Lugar",
        tipo_busca="busca_de_texto_no_google",
        latitude=None if latitude is None else Decimal(latitude),
        longitude=None if longitude is None else Decimal(longitude),
        data_consulta=_INSTANTE,
    )


def _parada(ordem: int, lugar: uuid.UUID | None) -> Parada:
    return Parada(
        id=uuid.uuid4(),
        id_do_dia=_DIA,
        ordem_no_dia=ordem,
        id_lugar=lugar,
        nome_da_parada=f"Parada {ordem}",
        cidade="Lisboa",
        pais="Portugal",
    )


class _Viagem:
    def __init__(self, meio: str | None = "carro") -> None:
        self.meio_de_locomocao = meio
        self.evitar_pedagios = False
        self.id_lugar_aeroporto_chegada = None
        self.id_lugar_aeroporto_saida = None
        self.hora_de_chegada = None
        self.hora_de_saida = None
        self.antecedencia_da_saida_em_minutos = None


class _Dia:
    data_dia = date(2026, 11, 6)
    numero_do_dia = 1


def _servico() -> tuple[DeslocamentoServico, AsyncMock]:
    sessao = AsyncMock()
    sessao.in_transaction = MagicMock(return_value=False)  # T14-06: sem transação aberta, nada é confirmado antes do Google
    sessao.expire = MagicMock()  # E5-R3: método síncrono do AsyncSession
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
    servico._viagens.buscar_do_usuario.return_value = _Viagem()
    servico._propostas.pertence_a_viagem.return_value = True
    servico._dias.buscar_da_proposta.return_value = _Dia()
    servico._lugares.buscar_por_ids.return_value = []
    servico._lugares.buscar_por_id_google.return_value = None
    servico._destinos.listar.return_value = []
    servico._pontos_destino.listar_dos_destinos.return_value = []
    servico._trajetos.listar_por_saida.return_value = []
    servico._trajetos.listar_por_chegada.return_value = []
    servico._trajetos.listar_por_saidas.return_value = []

    async def completar(linha: Trajeto) -> Trajeto:
        linha.id = uuid.uuid4()
        return linha

    servico._trajetos.adicionar.side_effect = completar
    return servico, sessao


def test_trecho_grava_a_medida_e_atualiza_o_existente(monkeypatch):
    servico, sessao = _servico()
    lugar_saida = uuid.uuid4()
    lugar_chegada = uuid.uuid4()
    saida = _parada(1, lugar_saida)
    chegada = _parada(2, lugar_chegada)
    servico._viagens.buscar_do_usuario.return_value = _Viagem("a_pe")
    servico._paradas.buscar_do_dia.side_effect = [saida, chegada]
    servico._paradas.listar.return_value = [saida, chegada]  # E5-R3: o dia relido depois do lock
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugar_saida, "38.71", "-9.13"),
        _lugar(lugar_chegada, "38.72", "-9.14"),
    ]
    existente = Trajeto(id=uuid.uuid4(), id_saida=saida.id, id_chegada=chegada.id, servico="manual")
    servico._trajetos.listar_por_saida.return_value = [existente]

    async def medir(*_args, **_kwargs):
        return [TrechoMedido(400, 300, "linha")]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    pedido = PedidoDeTrecho(id_saida=saida.id, id_chegada=chegada.id, transporte="caminhada")
    saida_api = asyncio.run(
        servico.calcular_trecho(_CONTA, _VIAGEM, _PROPOSTA, _DIA, pedido, _configuracao())
    )

    assert saida_api.distancia_em_metros == 400
    assert saida_api.tempo_em_segundos == 300
    assert saida_api.polilinha == "linha"
    # Tarefa 9: a viagem antiga tem meio "a_pe" e o corpo pede "caminhada"; o cálculo é sempre de carro.
    assert existente.transporte == "carro"
    assert existente.servico == "rotas_do_google"
    assert existente.distancia_em_metros == 400
    sessao.commit.assert_awaited_once()
    servico._trajetos.adicionar.assert_not_called()


def test_dia_substitui_os_trechos_consecutivos_numa_chamada(monkeypatch):
    servico, sessao = _servico()
    lugares = [uuid.uuid4() for _ in range(3)]
    paradas = [_parada(ordem, lugar) for ordem, lugar in enumerate(lugares, start=1)]
    servico._viagens.buscar_do_usuario.return_value = _Viagem("bicicleta")
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugar, str(38 + indice / 100), str(-9 - indice / 100)) for indice, lugar in enumerate(lugares)
    ]
    antigo = Trajeto(id=uuid.uuid4(), id_saida=paradas[0].id, id_chegada=paradas[2].id, servico="manual")
    servico._trajetos.listar_por_saidas.return_value = [antigo]
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        return [TrechoMedido(100, 60, None), TrechoMedido(200, 90, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    pedido = PedidoDoDia(transporte="bicicleta")
    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, pedido, _configuracao()))

    assert [trecho.distancia_em_metros for trecho in resultado.trechos] == [100, 200]
    assert resultado.trechos[0].polilinha is None
    assert chamadas[0][1]["incluir_linha"] is True
    # Viagem antiga com meio "bicicleta" e corpo "bicicleta": o meio medido é sempre carro.
    assert chamadas[0][0][4] == "carro"
    assert len(chamadas[0][0][3]) == 1
    servico._trajetos.excluir.assert_awaited_once_with(antigo.id)
    assert servico._trajetos.adicionar.await_count == 2
    sessao.commit.assert_awaited_once()


def test_dia_mede_os_pares_localizados_e_deixa_o_resto_sem_medida(monkeypatch):
    servico, sessao = _servico()
    lugares = [uuid.uuid4() for _ in range(3)]
    primeira = _parada(1, lugares[0])
    segunda = _parada(2, lugares[1])
    almoco = _parada(3, None)
    almoco.nome_da_parada = "Almoço"
    quarta = _parada(4, lugares[2])
    paradas = [primeira, segunda, almoco, quarta]
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugares[0], "1", "2"),
        _lugar(lugares[1], "3", "4"),
        _lugar(lugares[2], "5", "6"),
    ]
    chamadas = []

    async def medir(*args, **_kwargs):
        chamadas.append(args)
        return [TrechoMedido(80, 40, None)]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("atividade genérica não consulta o Google")

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    resultado = asyncio.run(
        servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao())
    )

    assert len(chamadas) == 1
    assert chamadas[0][1].latitude == Decimal("1")
    assert chamadas[0][2].latitude == Decimal("3")
    assert chamadas[0][3] == []
    assert [trecho.distancia_em_metros for trecho in resultado.trechos] == [80]
    assert servico._trajetos.adicionar.await_count == 1
    sessao.commit.assert_awaited()


def test_dia_sem_nenhum_par_localizado_nao_inventa_medida(monkeypatch):
    servico, sessao = _servico()
    almoco = _parada(1, None)
    almoco.nome_da_parada = "Almoço"
    jantar = _parada(2, None)
    jantar.nome_da_parada = "Jantar"
    servico._paradas.listar.return_value = [almoco, jantar]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("não deve chamar o google")

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    with pytest.raises(CoordenadasAusentes) as erro:
        asyncio.run(
            servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao())
        )
    assert "Almoço" in str(erro.value)
    assert "Jantar" in str(erro.value)
    servico._trajetos.adicionar.assert_not_called()
    sessao.commit.assert_not_called()


def test_falha_do_google_nao_grava_e_commit_falho_se_propaga(monkeypatch):
    servico, sessao = _servico()
    lugares = [uuid.uuid4(), uuid.uuid4()]
    paradas = [_parada(1, lugares[0]), _parada(2, lugares[1])]
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugares[0], "1", "2"),
        _lugar(lugares[1], "3", "4"),
    ]

    async def falha(*_args, **_kwargs):
        raise PrazoDoGoogleMapsEsgotado()

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", falha)
    with pytest.raises(PrazoDoGoogleMapsEsgotado):
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))
    servico._trajetos.excluir.assert_not_called()
    sessao.commit.assert_not_called()

    async def mede(*_args, **_kwargs):
        return [TrechoMedido(10, 10, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", mede)
    sessao.commit.side_effect = RuntimeError("falha ao gravar")
    with pytest.raises(RuntimeError, match="falha ao gravar"):
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))


def test_sem_coordenada_e_viagem_alheia_nao_chamam_o_google(monkeypatch):
    servico, _sessao = _servico()
    parada = _parada(1, None)
    servico._paradas.buscar_do_dia.side_effect = [parada, _parada(2, uuid.uuid4())]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("não deve chamar o google")

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", proibido)

    async def sem_lugar(*_args, **_kwargs):
        return []

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", sem_lugar)
    pedido = PedidoDeTrecho(id_saida=parada.id, id_chegada=uuid.uuid4(), transporte="carro")
    with pytest.raises(CoordenadasAusentes):
        asyncio.run(servico.calcular_trecho(_CONTA, _VIAGEM, _PROPOSTA, _DIA, pedido, _configuracao()))

    servico._viagens.pertence_ao_usuario.return_value = False
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.calcular_dia(_OUTRA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))


def test_paradas_nao_seguidas_recusam_o_calculo(monkeypatch):
    servico, _sessao = _servico()
    servico._paradas.buscar_do_dia.side_effect = [_parada(1, uuid.uuid4()), _parada(3, uuid.uuid4())]
    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", AsyncMock())
    pedido = PedidoDeTrecho(id_saida=uuid.uuid4(), id_chegada=uuid.uuid4(), transporte="caminhada")
    with pytest.raises(Conflito):
        asyncio.run(servico.calcular_trecho(_CONTA, _VIAGEM, _PROPOSTA, _DIA, pedido, _configuracao()))


def test_dia_curto_e_recusado_e_o_corpo_obsoleto_e_aceito_e_ignorado():
    servico, _sessao = _servico()
    servico._paradas.listar.return_value = [_parada(1, uuid.uuid4())]
    with pytest.raises(CalculoDeRotaRecusado):
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))
    # Antes recusados (meio e pedágio incompatíveis; transporte público sem partida). Agora o
    # corpo é obsoleto: qualquer valor é aceito, ignorado e não aparece no objeto serializado.
    antigo = PedidoDoDia(transporte="transporte_publico", evitar_pedagios=True)
    assert antigo.model_dump() == {}


def test_endpoint_exige_token(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    servico = AsyncMock()
    servico.calcular_trecho.side_effect = PrazoDoGoogleMapsEsgotado()
    aplicacao.dependency_overrides[obter_servico_de_deslocamento] = lambda: servico
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    caminho = f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_DIA}/trajetos/trecho"
    corpo = {"transporte": "caminhada", "id_saida": str(uuid.uuid4()), "id_chegada": str(uuid.uuid4())}

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        sem_token = cliente.post(caminho, json=corpo)
        cliente.headers["Authorization"] = f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"
        prazo = cliente.post(caminho, json=corpo)

    assert sem_token.status_code == 401
    assert prazo.status_code == 504
    assert _CHAVE not in prazo.text


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta(identificador: uuid.UUID) -> UsuarioSaida:
        return UsuarioSaida(
            id=identificador,
            nome_completo="Pessoa de exemplo",
            email="pessoa@exemplo.com",
            telefone=None,
            pais_onde_mora=None,
            caminho_da_foto=None,
            data_aceite_termos=_INSTANTE,
            data_criacao=_INSTANTE,
            data_atualizacao=_INSTANTE,
        )

    servico.buscar_autenticado.side_effect = conta
    return servico


# ---- polilinha por perna ----------------------------------------------------


def test_mascara_pede_a_linha_por_perna_e_so_quando_o_calculo_pede():
    origem, destino = _ponto("38.71", "-9.13"), _ponto("38.72", "-9.14")
    _corpo, com_linha = montar_rota(origem, destino, [], "carro", evitar_pedagios=False, partida=None, incluir_linha=True)
    _corpo, sem_linha = montar_rota(origem, destino, [], "carro", evitar_pedagios=False, partida=None, incluir_linha=False)

    assert "routes.legs.polyline.encodedPolyline" in com_linha.split(",")
    assert "routes.polyline.encodedPolyline" not in com_linha.split(",")
    assert "polyline" not in sem_linha


def test_leitura_devolve_a_linha_de_cada_perna():
    corpo = {
        "routes": [
            {
                "legs": [
                    {"distanceMeters": 100, "duration": "60s", "polyline": {"encodedPolyline": "perna-um"}},
                    {"distanceMeters": 200, "duration": "90s", "polyline": {"encodedPolyline": "perna-dois"}},
                    {"distanceMeters": 300, "duration": "30s", "polyline": {"encodedPolyline": "perna-tres"}},
                ],
                "polyline": {"encodedPolyline": "rota-inteira"},
            }
        ]
    }

    medidas = ler_rota(corpo, 3, True)

    assert [medida.polilinha for medida in medidas] == ["perna-um", "perna-dois", "perna-tres"]
    assert [medida.distancia_em_metros for medida in medidas] == [100, 200, 300]
    assert all(medida.polilinha is None for medida in ler_rota(corpo, 3, False))


def test_perna_sem_linha_fica_nula_sem_quebrar_a_medida_nem_herdar_a_da_rota():
    corpo = {
        "routes": [
            {
                "legs": [
                    {"distanceMeters": 100, "duration": "60s", "polyline": {"encodedPolyline": "perna-um"}},
                    {"distanceMeters": 200, "duration": "90s"},
                    {"distanceMeters": 300, "duration": "30s", "polyline": {"encodedPolyline": "  "}},
                ],
                "polyline": {"encodedPolyline": "rota-inteira"},
            }
        ]
    }

    medidas = ler_rota(corpo, 3, True)

    assert [medida.polilinha for medida in medidas] == ["perna-um", None, None]
    assert [medida.tempo_em_segundos for medida in medidas] == [60, 90, 30]


def test_trecho_unico_continua_igual_com_linha_da_perna_ou_da_rota():
    da_perna = {"routes": [{"legs": [{"distanceMeters": 10, "duration": "5s", "polyline": {"encodedPolyline": "perna"}}]}]}
    da_rota = {"routes": [{"legs": [{"distanceMeters": 10, "duration": "5s"}], "polyline": {"encodedPolyline": "rota"}}]}
    sem_linha = {"routes": [{"legs": [{"distanceMeters": 10, "duration": "5s"}]}]}

    assert ler_rota(da_perna, 1, True)[0].polilinha == "perna"
    assert ler_rota(da_rota, 1, True)[0].polilinha == "rota"
    assert ler_rota(sem_linha, 1, True)[0].polilinha is None


def test_calculo_do_dia_pede_a_linha_e_devolve_uma_polilinha_por_trecho(monkeypatch):
    servico, sessao = _servico()
    lugares = [uuid.uuid4() for _ in range(3)]
    paradas = [_parada(ordem, lugar) for ordem, lugar in enumerate(lugares, start=1)]
    servico._viagens.buscar_do_usuario.return_value = _Viagem("carro")
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugar, str(38 + indice / 100), str(-9 - indice / 100)) for indice, lugar in enumerate(lugares)
    ]
    servico._trajetos.listar_por_saidas.return_value = []
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        return [TrechoMedido(100, 60, "linha-um"), TrechoMedido(200, 90, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    resultado = asyncio.run(
        servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao())
    )

    assert chamadas[0][1]["incluir_linha"] is True
    assert chamadas[0][0][4] == "carro"
    assert [trecho.polilinha for trecho in resultado.trechos] == ["linha-um", None]
    assert [trecho.distancia_em_metros for trecho in resultado.trechos] == [100, 200]
    assert "polilinha" not in resultado.trechos[0].trajeto.model_dump()


def test_polilinha_nao_e_gravada_em_trajetos():
    from app.modelos.trajeto import Trajeto as ModeloDeTrajeto
    from app.servicos.deslocamento import _medir

    assert not hasattr(ModeloDeTrajeto, "polilinha")
    assert "polilinha" not in ModeloDeTrajeto.__table__.columns
    linha = ModeloDeTrajeto(id=uuid.uuid4())
    _medir(linha, TrechoMedido(1, 2, "linha"), "carro")
    assert "linha" not in {str(valor) for valor in vars(linha).values()}
