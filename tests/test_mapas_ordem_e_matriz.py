"""Algoritmo de ordem (`mapas/ordem.py`) e matriz de tempos (`mapas/matriz.py`) com matriz falsa. Não chama o Google nem abre o banco.

Usados pela consulta `propor_ordem` do assistente. (Os testes do endpoint/serviço de otimização saíram na Etapa 3.)"""

import asyncio
import uuid
from datetime import datetime, time, timezone
from decimal import Decimal

import httpx
import pytest

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado
from app.mapas.deslocamento import Ponto
from app.mapas.erros import PrazoDoGoogleMapsEsgotado, RespostaDoGoogleMapsInesperada, RotaDoGoogleNaoEncontrada
from app.mapas.matriz import calcular_matriz_no_google, ler_matriz, montar_matriz
from app.mapas.ordem import Atividade, escolher_ordem, horarios_se_cruzam
from app.modelos.preferencia import Preferencia
from app.persistencia import registrar_modelos

registrar_modelos()

_CHAVE = "cole-aqui-a-chave-privada"
_SEGREDO = "d" * 32
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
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


def _atividade(inicio: time | None = None, fim: time | None = None) -> Atividade:
    return Atividade(inicio, fim)


def _matriz_de(pares: dict[tuple[int, int], tuple[int, int]], quantidade: int | None = None):
    from app.mapas.matriz import Matriz

    tamanho = quantidade if quantidade is not None else max(max(par) for par in pares) + 1
    matriz = Matriz(tamanho)
    for (origem, destino), (distancia, tempo) in pares.items():
        matriz.preencher(origem, destino, distancia, tempo)
    return matriz


def _completa(quantidade: int, especiais: dict[tuple[int, int], tuple[int, int]]):
    pares = {
        (origem, destino): especiais.get((origem, destino), (1000, 1000))
        for origem in range(quantidade)
        for destino in range(quantidade)
        if origem != destino
    }
    return _matriz_de(pares, quantidade)


def test_matriz_pede_so_os_campos_e_respeita_o_limite():
    pontos = [_ponto("38.71", "-9.13"), _ponto("38.72", "-9.14")]
    carro, mascara = montar_matriz(pontos, "carro", evitar_pedagios=True, partida=None)
    publico, _ = montar_matriz(pontos, "transporte_publico", evitar_pedagios=False, partida="2026-11-06T10:00:00+00:00")
    a_pe, _ = montar_matriz(pontos, "caminhada", evitar_pedagios=False, partida=None)

    assert mascara == "originIndex,destinationIndex,distanceMeters,duration,condition"
    assert carro["travelMode"] == "DRIVE"
    assert carro["routingPreference"] == "TRAFFIC_UNAWARE"
    assert carro["origins"][0]["routeModifiers"] == {"avoidTolls": True}
    assert "optimizeWaypointOrder" not in carro
    assert _CHAVE not in str(carro)
    assert publico["travelMode"] == "TRANSIT"
    assert publico["departureTime"] == "2026-11-06T10:00:00+00:00"
    assert "routingPreference" not in a_pe
    assert "routeModifiers" not in a_pe["origins"][0]

    with pytest.raises(CalculoDeRotaRecusado):
        montar_matriz([_ponto("1", "2")] * 26, "carro", evitar_pedagios=False, partida=None)
    with pytest.raises(CalculoDeRotaRecusado):
        montar_matriz([_ponto("1", "2")] * 11, "transporte_publico", evitar_pedagios=False, partida="2026-11-06T10:00:00+00:00")
    montar_matriz([_ponto("1", "2")] * 25, "carro", evitar_pedagios=False, partida=None)
    montar_matriz([_ponto("1", "2")] * 10, "transporte_publico", evitar_pedagios=False, partida="2026-11-06T10:00:00+00:00")


def test_leitura_ignora_par_sem_rota_e_nao_inventa_zero():
    matriz = ler_matriz(
        [
            {"originIndex": 0, "destinationIndex": 1, "distanceMeters": 1200, "duration": "90.6s", "condition": "ROUTE_EXISTS"},
            {"originIndex": 1, "destinationIndex": 0, "condition": "ROUTE_NOT_FOUND"},
            {"originIndex": 0, "destinationIndex": 0, "distanceMeters": 0, "duration": "0s", "condition": "ROUTE_EXISTS"},
            {"originIndex": 1, "destinationIndex": 2, "distanceMeters": True, "duration": "10s", "condition": "ROUTE_EXISTS"},
        ],
        3,
    )

    assert matriz.custo((0, 1)) == (91, 1200)
    assert matriz.custo((1, 0)) is None
    assert matriz.tempo[0][0] is None
    assert matriz.tempo[1][2] is None
    with pytest.raises(RespostaDoGoogleMapsInesperada):
        ler_matriz({"routes": []}, 1)


def test_falha_da_matriz_nao_repete_a_chave(monkeypatch):
    class _Cliente:
        async def post(self, url, headers=None, json=None):
            raise httpx.TimeoutException(_CHAVE)

    monkeypatch.setattr("app.mapas.matriz.obter_cliente", lambda _configuracao: _Cliente())
    with pytest.raises(PrazoDoGoogleMapsEsgotado) as erro:
        asyncio.run(
            calcular_matriz_no_google(
                _configuracao(),
                [_ponto("1", "2"), _ponto("3", "4")],
                "caminhada",
                evitar_pedagios=False,
                partida=None,
            )
        )
    assert _CHAVE not in str(erro.value)


def test_ordem_mais_curta_e_comparacao_de_tempo_e_distancia():
    atividades = [_atividade(), _atividade(), _atividade()]
    matriz = _completa(
        3,
        {
            (0, 2): (40, 30),
            (2, 1): (50, 20),
            (0, 1): (400, 200),
            (1, 2): (400, 200),
        },
    )
    escolha = escolher_ordem(atividades, matriz)

    assert escolha.indices == (0, 2, 1)
    assert escolha.adequada is False
    assert escolha.tempo_atual == 400
    assert escolha.tempo_sugerido == 50
    assert escolha.distancia_atual == 800
    assert escolha.distancia_sugerida == 90
    assert "tempo" in escolha.justificativa


def test_mesma_duracao_escolhe_a_menor_distancia():
    atividades = [_atividade(), _atividade(), _atividade()]
    matriz = _completa(
        3,
        {
            (0, 1): (500, 100),
            (1, 2): (500, 100),
            (0, 2): (10, 100),
            (2, 1): (15, 100),
        },
    )
    escolha = escolher_ordem(atividades, matriz)

    assert escolha.indices == (0, 2, 1)
    assert escolha.tempo_atual == escolha.tempo_sugerido == 200
    assert escolha.distancia_sugerida == 25
    assert "distância" in escolha.justificativa


def test_sequencia_atual_permanece_quando_nada_melhora():
    atividades = [_atividade(), _atividade(), _atividade()]
    matriz = _completa(3, {(0, 1): (10, 10), (1, 2): (10, 10)})
    escolha = escolher_ordem(atividades, matriz)

    assert escolha.adequada is True
    assert escolha.indices == (0, 1, 2)
    assert escolha.tempo_sugerido == escolha.tempo_atual
    assert escolha.distancia_sugerida == escolha.distancia_atual
    assert escolha.justificativa == "A sequência atual já é adequada."


def test_horario_marcado_impede_um_atalho():
    atividades = [_atividade(time(9, 0)), _atividade(time(15, 0)), _atividade()]
    matriz = _completa(
        3,
        {
            (1, 0): (1, 1),
            (0, 2): (1, 1),
            (0, 1): (20, 20),
            (1, 2): (20, 20),
        },
    )
    escolha = escolher_ordem(atividades, matriz)

    assert escolha.adequada is True
    assert escolha.indices == (0, 1, 2)
    assert escolha.indices[0] == 0


def test_horario_marcado_reordena_mesmo_sem_encurtar():
    atividades = [_atividade(time(15, 0)), _atividade(), _atividade(time(9, 0))]
    matriz = _completa(
        3,
        {
            (0, 1): (10, 10),
            (1, 2): (10, 10),
            (2, 1): (40, 40),
            (1, 0): (40, 40),
        },
    )
    escolha = escolher_ordem(atividades, matriz)

    assert escolha.adequada is False
    assert escolha.indices == (2, 1, 0)
    assert escolha.tempo_atual == 20
    assert escolha.tempo_sugerido == 80
    assert "horários" in escolha.justificativa
    assert "reduz" not in escolha.justificativa


def test_horario_e_deslocamento_sem_vao_recusam_a_proposta():
    atividades = [_atividade(time(9, 0), time(10, 0)), _atividade(time(10, 1), time(11, 0))]
    matriz = _matriz_de({(0, 1): (100, 600), (1, 0): (100, 600)})
    with pytest.raises(CalculoDeRotaRecusado):
        escolher_ordem(atividades, matriz)


def test_horarios_sobrepostos_sao_reconhecidos_sem_matriz():
    assert horarios_se_cruzam([_atividade(time(9, 0), time(12, 0)), _atividade(time(11, 0), time(13, 0))])
    assert not horarios_se_cruzam([_atividade(time(9, 0), time(10, 0)), _atividade(time(10, 0))])


def test_sem_medida_da_ordem_atual_nao_calcula_economia():
    atividades = [_atividade(), _atividade()]
    with pytest.raises(RotaDoGoogleNaoEncontrada):
        escolher_ordem(atividades, _matriz_de({(1, 0): (10, 10)}))


def test_preferencia_gravada_nao_muda_a_ordem():
    atividades = [_atividade(), _atividade(), _atividade()]
    matriz = _completa(3, {(0, 2): (10, 10), (2, 1): (10, 10), (0, 1): (80, 80), (1, 2): (80, 80)})
    preferencia = Preferencia(
        id_do_usuario=_CONTA,
        estilo_de_viagem="economico",
        tipo_de_acomodacao="hostel",
        interesses="museu no fim do dia",
        destinos_que_quer_evitar="praia",
        data_atualizacao=_INSTANTE,
    )
    sem_perfil = escolher_ordem(atividades, matriz, None)
    com_perfil = escolher_ordem(atividades, matriz, preferencia)
    assert com_perfil.indices == sem_perfil.indices == (0, 2, 1)


def test_dia_grande_usa_heuristica_e_reduz_o_percurso():
    quantidade = 9
    atividades = [_atividade() for _ in range(quantidade)]
    ordem_ruim = (0, 2, 1, 3, 5, 4, 6, 8, 7)
    pares = {
        (origem, destino): (
            abs(ordem_ruim[origem] - ordem_ruim[destino]) * 10,
            abs(ordem_ruim[origem] - ordem_ruim[destino]),
        )
        for origem in range(quantidade)
        for destino in range(quantidade)
        if origem != destino
    }
    escolha = escolher_ordem(atividades, _matriz_de(pares, quantidade))

    assert escolha.tempo_atual == 13
    assert escolha.tempo_sugerido == 8
    assert escolha.tempo_sugerido < escolha.tempo_atual
    assert escolha.adequada is False
