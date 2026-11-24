"""Proposta de ordem com matriz falsa. Não chama o Google nem abre o banco."""

import asyncio
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import CalculoDeRotaRecusado, CoordenadasAusentes, RecursoNaoEncontrado
from app.esquemas.deslocamento import PedidoDoDia
from app.esquemas.otimizacao import ParadaNaOrdem, PropostaDeOrdem
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.mapas.deslocamento import Ponto
from app.mapas.erros import PrazoDoGoogleMapsEsgotado, RespostaDoGoogleMapsInesperada, RotaDoGoogleNaoEncontrada
from app.mapas.matriz import calcular_matriz_no_google, ler_matriz, montar_matriz
from app.mapas.ordem import Atividade, escolher_ordem, horarios_se_cruzam
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.preferencia import Preferencia
from app.persistencia import registrar_modelos
from app.rotas.planejamento import obter_servico_de_otimizacao
from app.servicos.otimizacao import OtimizacaoServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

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


def _parada(ordem: int, lugar: uuid.UUID | None, inicio: time | None = None, fim: time | None = None) -> Parada:
    return Parada(
        id=uuid.uuid4(),
        id_do_dia=_DIA,
        ordem_no_dia=ordem,
        id_lugar=lugar,
        nome_da_parada=f"Parada {ordem}",
        cidade="Lisboa",
        pais="Portugal",
        hora_de_inicio=inicio,
        hora_de_fim=fim,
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


def _servico() -> tuple[OtimizacaoServico, AsyncMock]:
    sessao = AsyncMock()
    servico = OtimizacaoServico(sessao)
    servico._viagens = AsyncMock()
    servico._propostas = AsyncMock()
    servico._dias = AsyncMock()
    servico._paradas = AsyncMock()
    servico._lugares = AsyncMock()
    servico._destinos = AsyncMock()
    servico._pontos_destino = AsyncMock()
    servico._preferencias = AsyncMock()
    servico._viagens.pertence_ao_usuario.return_value = True
    servico._viagens.buscar_do_usuario.return_value = _Viagem()
    servico._propostas.pertence_a_viagem.return_value = True
    servico._dias.buscar_da_proposta.return_value = _Dia()
    servico._lugares.buscar_por_ids.return_value = []
    servico._lugares.buscar_por_id_google.return_value = None
    servico._destinos.listar.return_value = []
    servico._pontos_destino.listar_dos_destinos.return_value = []
    servico._preferencias.buscar_por_usuario.return_value = None
    return servico, sessao


def _preparar_dia(servico: OtimizacaoServico, horarios: list[tuple[time | None, time | None]] | None = None):
    lugares = [uuid.uuid4() for _ in range(3)]
    if horarios is None:
        horarios = [(None, None), (None, None), (None, None)]
    paradas = [
        _parada(ordem, lugar, inicio, fim)
        for ordem, (lugar, (inicio, fim)) in enumerate(zip(lugares, horarios, strict=True), start=1)
    ]
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [
        _lugar(lugar, str(38 + indice / 100), str(-9 - indice / 100)) for indice, lugar in enumerate(lugares)
    ]
    return paradas


def test_uma_parada_nao_chama_o_google_nem_grava(monkeypatch):
    servico, sessao = _servico()
    parada = _parada(1, uuid.uuid4())
    servico._paradas.listar.return_value = [parada]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("não deve chamar o google")

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", proibido)
    resultado = asyncio.run(
        servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="caminhada"), _configuracao())
    )

    assert resultado.adequada is True
    assert [item.id for item in resultado.ordem_atual] == [parada.id]
    assert resultado.ordem_sugerida == resultado.ordem_atual
    assert resultado.distancia_atual_em_metros is None
    assert resultado.diferenca_tempo_em_segundos is None
    assert "menos de duas paradas" in resultado.justificativa
    sessao.commit.assert_not_called()
    servico._lugares.buscar_por_ids.assert_not_called()


def test_sem_coordenada_e_viagem_alheia_nao_chamam_o_google(monkeypatch):
    servico, sessao = _servico()
    servico._paradas.listar.return_value = [_parada(1, None), _parada(2, uuid.uuid4())]

    async def proibido(*_args, **_kwargs):
        raise AssertionError("não deve chamar o google")

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", proibido)

    async def sem_busca(*_args, **_kwargs):
        return []

    async def sem_detalhe(*_args, **_kwargs):
        return None

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", sem_busca)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", sem_detalhe)
    with pytest.raises(CoordenadasAusentes):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))

    lugar = uuid.uuid4()
    servico._paradas.listar.return_value = [_parada(1, lugar), _parada(2, lugar)]
    servico._lugares.buscar_por_ids.return_value = [_lugar(lugar, None, None)]
    with pytest.raises(CoordenadasAusentes):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))

    consultas = servico._paradas.listar.await_count
    servico._viagens.pertence_ao_usuario.return_value = False
    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))
    assert servico._paradas.listar.await_count == consultas
    sessao.commit.assert_not_called()


def test_proposta_nao_grava_e_informa_a_reducao(monkeypatch):
    servico, sessao = _servico()
    paradas = _preparar_dia(servico)
    servico._viagens.buscar_do_usuario.return_value = _Viagem("bicicleta")
    ordens = [parada.ordem_no_dia for parada in paradas]
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        return _completa(
            3,
            {(0, 2): (40, 30), (2, 1): (50, 20), (0, 1): (400, 200), (1, 2): (400, 200)},
        )

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", medir)
    resultado = asyncio.run(
        servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="bicicleta"), _configuracao())
    )

    assert [item.id for item in resultado.ordem_sugerida] == [paradas[0].id, paradas[2].id, paradas[1].id]
    assert resultado.tempo_atual_em_segundos == 400
    assert resultado.tempo_sugerido_em_segundos == 50
    assert resultado.diferenca_tempo_em_segundos == 350
    assert resultado.distancia_atual_em_metros == 800
    assert resultado.distancia_sugerida_em_metros == 90
    assert resultado.diferenca_distancia_em_metros == 710
    assert resultado.adequada is False
    assert [parada.ordem_no_dia for parada in paradas] == ordens
    # Tarefa 9: o corpo pediu bicicleta e a viagem tem outro meio; a proposta usa sempre carro.
    assert chamadas[0][0][2] == "carro"
    assert len(chamadas) == 1
    sessao.commit.assert_not_called()


def test_sem_melhora_mantem_a_ordem_e_a_diferenca_zerada(monkeypatch):
    servico, _sessao = _servico()
    paradas = _preparar_dia(servico)

    async def medir(*_args, **_kwargs):
        return _completa(3, {(0, 1): (10, 10), (1, 2): (10, 10)})

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", medir)
    resultado = asyncio.run(
        servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao())
    )

    assert resultado.adequada is True
    assert [item.id for item in resultado.ordem_sugerida] == [parada.id for parada in paradas]
    assert resultado.diferenca_tempo_em_segundos == 0
    assert resultado.diferenca_distancia_em_metros == 0


def test_falha_de_rota_e_de_horario_nao_gravam(monkeypatch):
    servico, sessao = _servico()
    _preparar_dia(servico)

    async def sem_rota(*_args, **_kwargs):
        return _matriz_de({}, 3)

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", sem_rota)
    with pytest.raises(RotaDoGoogleNaoEncontrada):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))

    async def proibido(*_args, **_kwargs):
        raise AssertionError("horários cruzados não pedem matriz")

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", proibido)
    _preparar_dia(
        servico,
        [(time(9, 0), time(12, 0)), (time(11, 0), time(13, 0)), (None, None)],
    )
    with pytest.raises(CalculoDeRotaRecusado):
        asyncio.run(servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="carro"), _configuracao()))
    sessao.commit.assert_not_called()


def test_preferencia_da_conta_nao_troca_o_atalho(monkeypatch):
    servico, _sessao = _servico()
    _preparar_dia(servico)
    servico._viagens.buscar_do_usuario.return_value = _Viagem("a_pe")
    servico._preferencias.buscar_por_usuario.return_value = Preferencia(
        id_do_usuario=_CONTA,
        estilo_de_viagem="economico",
        interesses="ficar na primeira parada",
        data_atualizacao=_INSTANTE,
    )

    async def medir(*_args, **_kwargs):
        return _completa(3, {(0, 2): (10, 10), (2, 1): (10, 10), (0, 1): (80, 80), (1, 2): (80, 80)})

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", medir)
    resultado = asyncio.run(
        servico.propor(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(transporte="caminhada"), _configuracao())
    )

    assert [item.ordem_no_dia for item in resultado.ordem_sugerida] == [1, 3, 2]
    servico._preferencias.buscar_por_usuario.assert_awaited_once_with(_CONTA)


def test_endpoint_devolve_a_proposta_e_exige_token(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    servico = AsyncMock()
    identificador = uuid.uuid4()
    servico.propor.return_value = PropostaDeOrdem(
        adequada=True,
        ordem_atual=[ParadaNaOrdem(id=identificador, ordem_no_dia=1, nome_da_parada="Miradouro")],
        ordem_sugerida=[ParadaNaOrdem(id=identificador, ordem_no_dia=1, nome_da_parada="Miradouro")],
        justificativa="A sequência atual já é adequada.",
    )
    aplicacao.dependency_overrides[obter_servico_de_otimizacao] = lambda: servico
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    caminho = f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/dias/{_DIA}/otimizacao"

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        sem_token = cliente.post(caminho, json={"transporte": "caminhada"})
        cliente.headers["Authorization"] = f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"
        resposta = cliente.post(caminho, json={"transporte": "caminhada"})

    assert sem_token.status_code == 401
    assert resposta.status_code == 200
    assert resposta.json()["adequada"] is True
    assert resposta.json()["ordem_atual"][0]["nome_da_parada"] == "Miradouro"
    assert servico.propor.await_count == 1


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
