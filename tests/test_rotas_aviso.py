"""HTTP do aviso de roteiro, com o serviço substituído. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, RecursoNaoEncontrado
from app.esquemas.aviso_roteiro import AtualizacaoDeAvisoRoteiro, AvisoRoteiroSaida, CadastroDeAvisoRoteiro
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.assistente import obter_servico_de_aviso
from app.servicos.aviso_roteiro import AvisoRoteiroServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_PROPOSTA = uuid.UUID("22222222-3333-4444-5555-666666666666")
_AVISO = uuid.UUID("33333333-4444-5555-6666-777777777777")
_CHAMADA = uuid.UUID("44444444-5555-6666-7777-888888888888")
_PARADA = uuid.UUID("55555555-6666-7777-8888-999999999999")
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


def _aviso() -> AvisoRoteiroSaida:
    return AvisoRoteiroSaida(
        id=_AVISO,
        id_proposta=_PROPOSTA,
        id_chamada=None,
        id_parada=None,
        conferencia="formato",
        decisao="mostrar_com_aviso",
        problema="formato_incompleto",
        mensagem="Falta um dia no roteiro.",
        data_criacao=_INSTANTE,
    )


def _corpo(**extras: str) -> dict[str, str]:
    return {
        "conferencia": "formato",
        "decisao": "mostrar_com_aviso",
        "problema": "formato_incompleto",
        "mensagem": "Falta um dia no roteiro.",
        **extras,
    }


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


def _cliente(monkeypatch, avisos: AsyncMock) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    def fornecer_avisos() -> AsyncMock:
        return avisos

    def fornecer_usuarios() -> AsyncMock:
        return _usuarios()

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_aviso] = fornecer_avisos
    aplicacao.dependency_overrides[obter_servico_de_usuario] = fornecer_usuarios
    return TestClient(aplicacao)


def _cabecalho(identificador: uuid.UUID = _CONTA) -> dict[str, str]:
    return {"Authorization": f"Bearer {criar_token_de_acesso(identificador, _configuracao())}"}


def _caminho(viagem: uuid.UUID = _VIAGEM, proposta: uuid.UUID = _PROPOSTA) -> str:
    return f"/viagens/{viagem}/propostas/{proposta}/avisos"


def test_aviso_da_propria_proposta(monkeypatch):
    avisos = AsyncMock(spec=AvisoRoteiroServico)
    avisos.cadastrar.return_value = _aviso()
    avisos.listar.return_value = [_aviso()]
    avisos.buscar.return_value = _aviso()
    avisos.atualizar.return_value = _aviso()

    with _cliente(monkeypatch, avisos) as cliente:
        criado = cliente.post(_caminho(), headers=_cabecalho(), json=_corpo())
        lista = cliente.get(_caminho(), headers=_cabecalho())
        consulta = cliente.get(f"{_caminho()}/{_AVISO}", headers=_cabecalho())
        alterado = cliente.patch(
            f"{_caminho()}/{_AVISO}",
            headers=_cabecalho(),
            json={"mensagem": "Falta o segundo dia."},
        )
        solto = cliente.get(f"/avisos/{_AVISO}", headers=_cabecalho())
        ausente = cliente.get(_caminho())

    assert criado.status_code == 201
    assert lista.status_code == 200
    assert lista.json()[0]["id"] == str(_AVISO)
    assert consulta.status_code == 200
    assert alterado.status_code == 200
    assert solto.status_code == 404
    assert ausente.status_code == 401
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert isinstance(avisos.cadastrar.await_args.args[3], CadastroDeAvisoRoteiro)
    assert avisos.cadastrar.await_args.args[:3] == (_CONTA, _VIAGEM, _PROPOSTA)
    assert avisos.listar.await_args.args[:3] == (_CONTA, _VIAGEM, _PROPOSTA)
    assert avisos.buscar.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA, _AVISO)
    assert isinstance(avisos.atualizar.await_args.args[4], AtualizacaoDeAvisoRoteiro)
    assert avisos.atualizar.await_args.args[4].mensagem == "Falta o segundo dia."
    assert "id_chamada" not in avisos.atualizar.await_args.args[4].model_fields_set


def test_aviso_de_outra_conta_e_vinculo_indevido(monkeypatch):
    avisos = AsyncMock(spec=AvisoRoteiroServico)
    avisos.cadastrar.side_effect = RecursoNaoEncontrado()
    avisos.buscar.side_effect = RecursoNaoEncontrado()
    avisos.listar.side_effect = RecursoNaoEncontrado()
    avisos.atualizar.side_effect = RecursoNaoEncontrado()
    avisos.excluir.side_effect = RecursoNaoEncontrado()

    with _cliente(monkeypatch, avisos) as cliente:
        proposta_alheia = cliente.post(
            _caminho(_OUTRA),
            headers=_cabecalho(),
            json=_corpo(id_chamada=str(_CHAMADA), id_parada=str(_PARADA)),
        )
        dono = cliente.post(
            _caminho(),
            headers=_cabecalho(),
            json=_corpo(id_da_proposta=str(_OUTRA), id_do_usuario=str(_OUTRA)),
        )
        consulta = cliente.get(
            f"{_caminho()}/{_AVISO}",
            headers=_cabecalho(_OUTRA),
        )
        lista = cliente.get(_caminho(_VIAGEM, _OUTRA), headers=_cabecalho())
        alteracao = cliente.patch(
            f"{_caminho(_OUTRA)}/{_AVISO}",
            headers=_cabecalho(),
            json={"id_chamada": str(_CHAMADA)},
        )
        exclusao = cliente.delete(
            f"{_caminho()}/{_AVISO}",
            headers=_cabecalho(_OUTRA),
        )
        invalido = cliente.get(
            _caminho(),
            headers={"Authorization": "Bearer nao-e-um-token"},
        )

    for resposta in (proposta_alheia, consulta, lista, alteracao, exclusao):
        assert resposta.status_code == 404
        assert resposta.json()["mensagem"] == MENSAGEM_NAO_ENCONTRADO
    assert dono.status_code == 422
    assert str(_OUTRA) not in dono.text
    assert invalido.status_code == 401
    assert avisos.cadastrar.await_args.args[:2] == (_CONTA, _OUTRA)
    assert avisos.cadastrar.await_args.args[3].id_chamada == _CHAMADA
    assert avisos.cadastrar.await_args.args[3].id_parada == _PARADA
    assert avisos.buscar.await_args.args[0] == _OUTRA
    assert avisos.listar.await_args.args[:3] == (_CONTA, _VIAGEM, _OUTRA)
    assert avisos.atualizar.await_args.args[:2] == (_CONTA, _OUTRA)
    assert avisos.atualizar.await_args.args[4].id_chamada == _CHAMADA
    assert avisos.excluir.await_args.args == (_OUTRA, _VIAGEM, _PROPOSTA, _AVISO)
    avisos.cadastrar.assert_awaited_once()
