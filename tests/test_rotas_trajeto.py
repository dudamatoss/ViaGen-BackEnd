"""HTTP do trajeto e da associação de lugar. Os serviços são substituídos."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, Conflito, RecursoNaoEncontrado
from app.esquemas.destino import DestinoSaida
from app.esquemas.trajeto import CadastroDeTrajeto, TrajetoSaida
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.planejamento import (
    obter_servico_de_destino,
    obter_servico_de_parada,
    obter_servico_de_trajeto,
)
from app.servicos.destino import DestinoServico
from app.servicos.parada import ParadaServico
from app.servicos.trajeto import TrajetoServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_PROPOSTA = uuid.UUID("33333333-4444-5555-6666-777777777777")
_DIA = uuid.UUID("44444444-5555-6666-7777-888888888888")
_TRAJETO = uuid.UUID("55555555-6666-7777-8888-999999999999")
_SAIDA = uuid.UUID("66666666-7777-8888-9999-aaaaaaaaaaaa")
_CHEGADA = uuid.UUID("77777777-8888-9999-aaaa-bbbbbbbbbbbb")
_PARADA_ALHEIA = uuid.UUID("88888888-9999-aaaa-bbbb-cccccccccccc")
_LUGAR = uuid.UUID("99999999-aaaa-bbbb-cccc-dddddddddddd")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_SEGREDO = "d" * 32


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo=_SEGREDO,
        viagen_jwt_minutos=30,
    )


def _trajeto() -> TrajetoSaida:
    return TrajetoSaida(
        id=_TRAJETO,
        id_saida=_SAIDA,
        id_chegada=_CHEGADA,
        transporte="a pé",
        distancia_em_metros=400,
        tempo_em_segundos=300,
        servico="rotas_do_google",
        data_calculo=_INSTANTE,
    )


def _destino() -> DestinoSaida:
    return DestinoSaida(
        id=uuid.UUID("22222222-3333-4444-5555-666666666666"),
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino="Paris",
        id_lugar=_LUGAR,
    )


def _usuarios() -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)

    async def conta_do_token(identificador: uuid.UUID) -> UsuarioSaida:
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

    servico.buscar_autenticado.side_effect = conta_do_token
    return servico


def _devolver(servico: AsyncMock):
    def fornecer() -> AsyncMock:
        return servico

    return fornecer


def _cliente(monkeypatch, **servicos: AsyncMock) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = _devolver(_usuarios())
    dependencias = {
        "trajetos": obter_servico_de_trajeto,
        "destinos": obter_servico_de_destino,
        "paradas": obter_servico_de_parada,
    }
    for nome, servico in servicos.items():
        aplicacao.dependency_overrides[dependencias[nome]] = _devolver(servico)
    return TestClient(aplicacao)


def _cabecalho(identificador: uuid.UUID = _CONTA) -> dict[str, str]:
    return {"Authorization": f"Bearer {criar_token_de_acesso(identificador, _configuracao())}"}


def _caminho(viagem: uuid.UUID = _VIAGEM, dia: uuid.UUID = _DIA) -> str:
    return f"/viagens/{viagem}/propostas/{_PROPOSTA}/dias/{dia}"


def _corpo(saida: uuid.UUID = _SAIDA, chegada: uuid.UUID = _CHEGADA) -> dict[str, str]:
    return {"id_saida": str(saida), "id_chegada": str(chegada)}


def test_token_valido_consulta_e_cria_o_trajeto_do_proprio_dia(monkeypatch):
    trajetos = AsyncMock(spec=TrajetoServico)
    trajetos.buscar.return_value = _trajeto()
    trajetos.cadastrar.return_value = _trajeto()
    trajetos.listar_por_saida.return_value = [_trajeto()]

    with _cliente(monkeypatch, trajetos=trajetos) as cliente:
        consulta = cliente.get(
            f"{_caminho()}/trajetos/{_TRAJETO}",
            headers=_cabecalho(),
        )
        criado = cliente.post(
            f"{_caminho()}/trajetos",
            headers=_cabecalho(),
            json=_corpo(),
        )
        saida = cliente.get(
            f"{_caminho()}/paradas/{_SAIDA}/trajeto-de-saida",
            headers=_cabecalho(),
        )
        solto = cliente.get(f"/trajetos/{_TRAJETO}", headers=_cabecalho())

    assert consulta.status_code == 200
    assert consulta.json()["id"] == str(_TRAJETO)
    assert criado.status_code == 201
    assert saida.status_code == 200
    assert saida.json()[0]["id_saida"] == str(_SAIDA)
    assert solto.status_code == 404
    assert trajetos.buscar.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA, _DIA, _TRAJETO)
    assert trajetos.cadastrar.await_args.args[:4] == (_CONTA, _VIAGEM, _PROPOSTA, _DIA)
    assert isinstance(trajetos.cadastrar.await_args.args[4], CadastroDeTrajeto)
    assert trajetos.listar_por_saida.await_args.args == (
        _CONTA,
        _VIAGEM,
        _PROPOSTA,
        _DIA,
        _SAIDA,
    )


def test_outra_conta_nao_alcanca_trajeto_nem_associa_lugar_na_viagem_alheia(monkeypatch):
    trajetos = AsyncMock(spec=TrajetoServico)
    destinos = AsyncMock(spec=DestinoServico)
    paradas = AsyncMock(spec=ParadaServico)
    trajetos.buscar.side_effect = RecursoNaoEncontrado()
    trajetos.cadastrar.side_effect = RecursoNaoEncontrado()
    trajetos.atualizar.side_effect = RecursoNaoEncontrado()
    trajetos.excluir.side_effect = RecursoNaoEncontrado()
    destinos.cadastrar.side_effect = RecursoNaoEncontrado()
    paradas.cadastrar.side_effect = RecursoNaoEncontrado()

    with _cliente(monkeypatch, trajetos=trajetos, destinos=destinos, paradas=paradas) as cliente:
        consulta = cliente.get(
            f"{_caminho()}/trajetos/{_TRAJETO}",
            headers=_cabecalho(_OUTRA),
        )
        parada_alheia = cliente.post(
            f"{_caminho()}/trajetos",
            headers=_cabecalho(),
            json=_corpo(_PARADA_ALHEIA, _CHEGADA),
        )
        pontas = cliente.post(
            f"{_caminho(_OUTRA)}/trajetos",
            headers=_cabecalho(),
            json=_corpo(),
        )
        alteracao = cliente.patch(
            f"{_caminho()}/trajetos/{_TRAJETO}",
            headers=_cabecalho(_OUTRA),
            json={"transporte": "carro"},
        )
        exclusao = cliente.delete(
            f"{_caminho(_OUTRA)}/trajetos/{_TRAJETO}",
            headers=_cabecalho(),
        )
        destino = cliente.post(
            f"/viagens/{_VIAGEM}/destinos",
            headers=_cabecalho(_OUTRA),
            json={"nome_destino": "Paris", "id_lugar": str(_LUGAR)},
        )
        parada = cliente.post(
            f"{_caminho()}/paradas",
            headers=_cabecalho(_OUTRA),
            json={
                "ordem_no_dia": 1,
                "nome_da_parada": "Museu",
                "cidade": "Paris",
                "pais": "França",
                "id_lugar": str(_LUGAR),
            },
        )

    for resposta in (consulta, parada_alheia, pontas, alteracao, exclusao, destino, parada):
        assert resposta.status_code == 404
        assert resposta.json() == {
            "codigo": "nao_encontrado",
            "mensagem": MENSAGEM_NAO_ENCONTRADO,
        }
    assert trajetos.buscar.await_args.args[0] == _OUTRA
    assert trajetos.cadastrar.await_args_list[0].args[:4] == (_CONTA, _VIAGEM, _PROPOSTA, _DIA)
    assert trajetos.cadastrar.await_args_list[0].args[4].id_saida == _PARADA_ALHEIA
    assert trajetos.cadastrar.await_args_list[1].args[:2] == (_CONTA, _OUTRA)
    assert trajetos.atualizar.await_args.args[0] == _OUTRA
    assert trajetos.excluir.await_args.args[:2] == (_CONTA, _OUTRA)
    assert destinos.cadastrar.await_args.args[:2] == (_OUTRA, _VIAGEM)
    assert destinos.cadastrar.await_args.args[2].id_lugar == _LUGAR
    assert paradas.cadastrar.await_args.args[:4] == (_OUTRA, _VIAGEM, _PROPOSTA, _DIA)
    assert paradas.cadastrar.await_args.args[4].id_lugar == _LUGAR


def test_pontas_de_dias_diferentes_respondem_conflito_e_o_corpo_nao_escolhe_o_dia(monkeypatch):
    trajetos = AsyncMock(spec=TrajetoServico)
    trajetos.cadastrar.side_effect = Conflito()

    with _cliente(monkeypatch, trajetos=trajetos) as cliente:
        conflito = cliente.post(
            f"{_caminho()}/trajetos",
            headers=_cabecalho(),
            json=_corpo(),
        )
        dono = cliente.post(
            f"{_caminho()}/trajetos",
            headers=_cabecalho(),
            json={**_corpo(), "id_do_dia": str(_OUTRA), "id_do_usuario": str(_OUTRA)},
        )
        ausente = cliente.get(f"{_caminho()}/trajetos/{_TRAJETO}")

    assert conflito.status_code == 409
    assert dono.status_code == 422
    assert dono.json()["codigo"] == "dados_invalidos"
    assert str(_OUTRA) not in dono.text
    assert ausente.status_code == 401
    assert ausente.json()["codigo"] == "nao_autenticado"
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    trajetos.cadastrar.assert_awaited_once()
    assert isinstance(trajetos.cadastrar.await_args.args[4], CadastroDeTrajeto)


def test_associa_lugar_ao_proprio_destino(monkeypatch):
    destinos = AsyncMock(spec=DestinoServico)
    destinos.cadastrar.return_value = _destino()

    with _cliente(monkeypatch, destinos=destinos) as cliente:
        resposta = cliente.post(
            f"/viagens/{_VIAGEM}/destinos",
            headers=_cabecalho(),
            json={"nome_destino": "Paris", "id_lugar": str(_LUGAR)},
        )

    assert resposta.status_code == 201
    assert resposta.json()["id_lugar"] == str(_LUGAR)
    assert destinos.cadastrar.await_args.args[:2] == (_CONTA, _VIAGEM)
