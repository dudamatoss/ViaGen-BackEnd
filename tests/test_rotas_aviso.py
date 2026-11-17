"""HTTP do aviso de roteiro, com o serviço substituído. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, RecursoNaoEncontrado
from app.esquemas.aviso_roteiro import AvisoRoteiroSaida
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


def test_aviso_e_so_de_leitura_e_nao_aceita_escrita_publica(monkeypatch):
    """AUD-16: o aviso do roteiro nasce da validação do servidor, não de um cliente."""

    avisos = AsyncMock(spec=AvisoRoteiroServico)
    avisos.listar.return_value = [_aviso()]
    avisos.buscar.return_value = _aviso()

    with _cliente(monkeypatch, avisos) as cliente:
        lista = cliente.get(_caminho(), headers=_cabecalho())
        consulta = cliente.get(f"{_caminho()}/{_AVISO}", headers=_cabecalho())
        criado = cliente.post(_caminho(), headers=_cabecalho(), json=_corpo())
        alterado = cliente.patch(
            f"{_caminho()}/{_AVISO}", headers=_cabecalho(), json={"mensagem": "Falta o segundo dia."}
        )
        excluido = cliente.delete(f"{_caminho()}/{_AVISO}", headers=_cabecalho())
        solto = cliente.get(f"/avisos/{_AVISO}", headers=_cabecalho())
        ausente = cliente.get(_caminho())

    assert lista.status_code == 200
    assert lista.json()[0]["id"] == str(_AVISO)
    assert consulta.status_code == 200
    assert avisos.listar.await_args.args[:3] == (_CONTA, _VIAGEM, _PROPOSTA)
    assert avisos.buscar.await_args.args == (_CONTA, _VIAGEM, _PROPOSTA, _AVISO)
    for resposta in (criado, alterado, excluido):
        assert resposta.status_code == 405
    assert solto.status_code == 404
    assert ausente.status_code == 401
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    assert ausente.headers["www-authenticate"] == "Bearer"
    avisos.cadastrar.assert_not_called()
    avisos.atualizar.assert_not_called()
    avisos.excluir.assert_not_called()


def test_aviso_de_outra_conta_responde_nao_encontrado(monkeypatch):
    avisos = AsyncMock(spec=AvisoRoteiroServico)
    avisos.buscar.side_effect = RecursoNaoEncontrado()
    avisos.listar.side_effect = RecursoNaoEncontrado()

    with _cliente(monkeypatch, avisos) as cliente:
        consulta = cliente.get(f"{_caminho()}/{_AVISO}", headers=_cabecalho(_OUTRA))
        lista = cliente.get(_caminho(_VIAGEM, _OUTRA), headers=_cabecalho())
        invalido = cliente.get(_caminho(), headers={"Authorization": "Bearer nao-e-um-token"})

    for resposta in (consulta, lista):
        assert resposta.status_code == 404
        assert resposta.json()["mensagem"] == MENSAGEM_NAO_ENCONTRADO
    assert invalido.status_code == 401
    assert avisos.buscar.await_args.args[0] == _OUTRA
    assert avisos.listar.await_args.args[:3] == (_CONTA, _VIAGEM, _OUTRA)
