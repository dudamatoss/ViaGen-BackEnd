"""T18: POST de geração com corpo opcional (retomada explícita), 409 `nada_a_retomar`, 429 `retomadas_esgotadas` e cota."""

import pytest

from app.erros import ConflitoComCodigo
from app.limitador import CATEGORIA_GERACAO, CATEGORIA_RETOMADA
from tests.test_ia_geracao_roteiro import _CONTA, _VIAGEM, _configuracao, _http, criar_token_de_acesso


class _Servico:
    """Dublê do serviço de geração: guarda como a rota o chamou e executa um comportamento."""

    def __init__(self, comportamento=None):
        self.chamadas: list[dict] = []
        self.comportamento = comportamento

    async def gerar(self, _usuario, _viagem, **opcoes):
        self.chamadas.append(opcoes)
        if self.comportamento is not None:
            return await self.comportamento(opcoes)
        from tests.test_ia_geracao_roteiro import _Memoria  # noqa: F401

        raise AssertionError("o teste precisa de um comportamento")


def _post(cliente, corpo=None):
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"}
    caminho = f"/viagens/{_VIAGEM}/geracoes/roteiro"
    return cliente.post(caminho, headers=cabecalho, **({} if corpo is None else {"json": corpo}))


async def _devolve_envelope(_opcoes):
    from app.esquemas.geracao_roteiro import GeracaoDeRoteiroSaida
    from app.esquemas.geracao import GeracaoSaida
    import uuid
    from datetime import datetime, timezone

    agora = datetime(2026, 12, 1, tzinfo=timezone.utc)
    return GeracaoDeRoteiroSaida(
        geracao=GeracaoSaida(id=uuid.uuid4(), id_da_viagem=_VIAGEM, origem="planejamento_inicial", id_mensagem=None,
                             status_geracao="concluida", id_proposta_gerada=None, codigo_erro=None, data_pedido=agora,
                             data_inicio=agora, data_fim=agora),
    )


def test_sem_corpo_ou_com_corpo_estranho_e_geracao_do_zero_com_os_argumentos_de_sempre(monkeypatch):
    servico = _Servico(_devolve_envelope)
    cliente = _http(monkeypatch, servico)
    assert _post(cliente).status_code == 201
    assert _post(cliente, {"id_do_solicitante": "x"}).status_code == 201  # campo desconhecido é ignorado; o dono é o token
    assert _post(cliente, {"retomar_pendencias": False}).status_code == 201
    assert all(set(c) == {"ao_devolver_a_aberta"} for c in servico.chamadas)  # nada de retomada implícita


def test_retomada_e_explicita_nao_gasta_geracoes_dia_e_consome_o_teto_proprio(monkeypatch):
    usados = []

    async def comportamento(opcoes):
        assert opcoes["retomar_pendencias"] is True
        usados.append(opcoes["ao_retomar"](_VIAGEM))
        return await _devolve_envelope(opcoes)

    servico = _Servico(comportamento)
    cliente = _http(monkeypatch, servico)
    limitador = cliente.app.state.limitador
    for esperado in (1, 2, 3):
        assert _post(cliente, {"retomar_pendencias": True}).status_code == 201
        assert usados[-1] == esperado
    assert limitador.usos(str(_CONTA), CATEGORIA_GERACAO) == 0  # `geracoes_dia` intacto


def test_quarta_retomada_do_mesmo_rascunho_em_24h_e_429_retomadas_esgotadas(monkeypatch):
    async def comportamento(opcoes):
        opcoes["ao_retomar"](_VIAGEM)
        return await _devolve_envelope(opcoes)

    cliente = _http(monkeypatch, _Servico(comportamento))
    for _ in range(3):
        assert _post(cliente, {"retomar_pendencias": True}).status_code == 201
    resposta = _post(cliente, {"retomar_pendencias": True})
    assert resposta.status_code == 429
    assert resposta.json()["codigo"] == "retomadas_esgotadas" and "máximo de vezes" in resposta.json()["mensagem"]


def test_sem_geracao_elegivel_e_409_nada_a_retomar(monkeypatch):
    async def comportamento(_opcoes):
        raise ConflitoComCodigo("nada_a_retomar", "Não há geração bloqueada para retomar nesta viagem.")

    resposta = _post(_http(monkeypatch, _Servico(comportamento)), {"retomar_pendencias": True})
    assert resposta.status_code == 409 and resposta.json()["codigo"] == "nada_a_retomar"


def test_codigos_409_com_extras_chegam_ao_cliente(monkeypatch):
    async def comportamento(_opcoes):
        raise ConflitoComCodigo("geracao_incompleta", "Incompleto.", {"quantidade_de_pendencias": 3})

    corpo = _post(_http(monkeypatch, _Servico(comportamento)), {"retomar_pendencias": True}).json()
    assert corpo == {"codigo": "geracao_incompleta", "mensagem": "Incompleto.", "quantidade_de_pendencias": 3}
