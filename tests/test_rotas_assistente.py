"""HTTP do assistente, com os serviços substituídos. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, Conflito, RecursoNaoEncontrado
from app.esquemas.chamada_ia import CadastroDeChamadaIA, ChamadaIASaida
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import CadastroDeGeracao, GeracaoSaida
from app.esquemas.mensagem import CadastroDeMensagem, MensagemSaida
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.assistente import (
    obter_servico_de_chamada,
    obter_servico_de_conversa,
    obter_servico_de_geracao,
    obter_servico_de_mensagem,
)
from app.servicos.chamada_ia import ChamadaIAServico
from app.servicos.conversa import ConversaServico
from app.servicos.geracao import GeracaoServico
from app.servicos.mensagem import MensagemServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_CONVERSA = uuid.UUID("22222222-3333-4444-5555-666666666666")
_MENSAGEM = uuid.UUID("33333333-4444-5555-6666-777777777777")
_GERACAO = uuid.UUID("44444444-5555-6666-7777-888888888888")
_PROPOSTA = uuid.UUID("55555555-6666-7777-8888-999999999999")
_CHAMADA = uuid.UUID("66666666-7777-8888-9999-aaaaaaaaaaaa")
_AVISO = uuid.UUID("77777777-8888-9999-aaaa-bbbbbbbbbbbb")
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


def _conversa() -> ConversaSaida:
    return ConversaSaida(
        id=_CONVERSA,
        id_da_viagem=_VIAGEM,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _mensagem() -> MensagemSaida:
    return MensagemSaida(
        id=_MENSAGEM,
        id_da_conversa=_CONVERSA,
        ordem_da_mensagem=1,
        quem_escreveu="usuario",
        texto_da_mensagem="Olá",
        data_envio=_INSTANTE,
    )


def _geracao() -> GeracaoSaida:
    return GeracaoSaida(
        id=_GERACAO,
        id_da_viagem=_VIAGEM,
        origem="planejamento_inicial",
        id_mensagem=None,
        status_geracao="pendente",
        id_proposta_gerada=None,
        codigo_erro=None,
        data_pedido=_INSTANTE,
        data_inicio=None,
        data_fim=None,
    )


def _chamada() -> ChamadaIASaida:
    return ChamadaIASaida(
        id=_CHAMADA,
        id_geracao=_GERACAO,
        ordem_da_chamada=1,
        fornecedor="openai",
        modelo="gpt-6-luna",
        esforco=None,
        modo_de_raciocinio=None,
        motivo="gerar_roteiro",
        resultado="concluida",
        texto_enviado_para_ia=12,
        texto_reusado=0,
        texto_resposta=8,
        custo_dolar=Decimal("0.001200"),
        codigo_erro=None,
        data_inicio=_INSTANTE,
        data_fim=None,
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
        "conversas": obter_servico_de_conversa,
        "mensagens": obter_servico_de_mensagem,
        "geracoes": obter_servico_de_geracao,
        "chamadas": obter_servico_de_chamada,
    }
    for nome, servico in servicos.items():
        aplicacao.dependency_overrides[dependencias[nome]] = _devolver(servico)
    return TestClient(aplicacao)


def _cabecalho(identificador: uuid.UUID = _CONTA) -> dict[str, str]:
    return {"Authorization": f"Bearer {criar_token_de_acesso(identificador, _configuracao())}"}


def _corpo_da_mensagem(**extras: str) -> dict[str, str]:
    return {"quem_escreveu": "usuario", "texto_da_mensagem": "Olá", **extras}


def _corpo_da_geracao(**extras: str) -> dict[str, str]:
    return {"origem": "planejamento_inicial", **extras}


def _corpo_da_chamada(**extras: str) -> dict[str, object]:
    return {
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "gpt-6-luna",
        "motivo": "gerar_roteiro",
        "resultado": "concluida",
        "data_inicio": "2026-11-03T19:00:00Z",
        **extras,
    }


def test_conversa_da_propria_viagem_e_recusa_da_outra_conta(monkeypatch):
    conversas = AsyncMock(spec=ConversaServico)

    async def abrir(solicitante: uuid.UUID, viagem: uuid.UUID) -> ConversaSaida:
        if solicitante != _CONTA:
            raise RecursoNaoEncontrado()
        return _conversa()

    conversas.cadastrar.side_effect = abrir
    conversas.buscar_da_viagem.return_value = _conversa()
    conversas.buscar.return_value = _conversa()

    with _cliente(monkeypatch, conversas=conversas) as cliente:
        criada = cliente.post(f"/viagens/{_VIAGEM}/conversa", headers=_cabecalho())
        consulta = cliente.get(f"/viagens/{_VIAGEM}/conversa", headers=_cabecalho())
        pelo_id = cliente.get(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}",
            headers=_cabecalho(),
        )
        corpo = cliente.post(
            f"/viagens/{_VIAGEM}/conversa",
            headers=_cabecalho(),
            json={"id_da_viagem": str(_OUTRA), "id_do_usuario": str(_OUTRA)},
        )
        alheia = cliente.post(f"/viagens/{_VIAGEM}/conversa", headers=_cabecalho(_OUTRA))
        solta = cliente.get(f"/conversas/{_CONVERSA}", headers=_cabecalho())
        ausente = cliente.get(f"/viagens/{_VIAGEM}/conversa")

    assert criada.status_code == 201
    assert consulta.status_code == 200
    assert consulta.json()["id"] == str(_CONVERSA)
    assert pelo_id.status_code == 200
    assert corpo.status_code == 201
    assert alheia.status_code == 404
    assert alheia.json()["mensagem"] == MENSAGEM_NAO_ENCONTRADO
    assert solta.status_code == 404
    assert ausente.status_code == 401
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert conversas.cadastrar.await_args_list[0].args == (_CONTA, _VIAGEM)
    assert conversas.cadastrar.await_args_list[1].args == (_CONTA, _VIAGEM)
    assert conversas.cadastrar.await_args.args == (_OUTRA, _VIAGEM)
    assert conversas.buscar.await_args.args == (_CONTA, _VIAGEM, _CONVERSA)


def test_excluir_conversa_alheia_e_segunda_conversa(monkeypatch):
    conversas = AsyncMock(spec=ConversaServico)
    conversas.excluir.side_effect = RecursoNaoEncontrado()
    conversas.buscar.side_effect = RecursoNaoEncontrado()
    conversas.cadastrar.side_effect = Conflito()

    with _cliente(monkeypatch, conversas=conversas) as cliente:
        exclusao = cliente.delete(
            f"/viagens/{_OUTRA}/conversa/{_CONVERSA}",
            headers=_cabecalho(),
        )
        consulta = cliente.get(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}",
            headers=_cabecalho(_OUTRA),
        )
        repetida = cliente.post(f"/viagens/{_VIAGEM}/conversa", headers=_cabecalho())
        alteracao = cliente.patch(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}",
            headers=_cabecalho(),
            json={"id_da_viagem": str(_OUTRA)},
        )

    assert exclusao.status_code == 404
    assert consulta.status_code == 404
    assert repetida.status_code == 409
    assert alteracao.status_code == 405
    assert conversas.excluir.await_args.args == (_CONTA, _OUTRA, _CONVERSA)
    assert conversas.buscar.await_args.args == (_OUTRA, _VIAGEM, _CONVERSA)
    conversas.existe.assert_not_called()


def test_mensagens_proprias_e_uuids_de_outra_conta(monkeypatch):
    mensagens = AsyncMock(spec=MensagemServico)
    mensagens.cadastrar.return_value = _mensagem()
    mensagens.listar.return_value = [_mensagem()]
    mensagens.buscar.return_value = _mensagem()

    with _cliente(monkeypatch, mensagens=mensagens) as cliente:
        criada = cliente.post(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens",
            headers=_cabecalho(),
            json=_corpo_da_mensagem(),
        )
        lista = cliente.get(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens",
            headers=_cabecalho(),
        )
        consulta = cliente.get(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens/{_MENSAGEM}",
            headers=_cabecalho(),
        )
        dono = cliente.post(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens",
            headers=_cabecalho(),
            json=_corpo_da_mensagem(id_da_conversa=str(_OUTRA), id_do_usuario=str(_OUTRA)),
        )
        solta = cliente.get(f"/mensagens/{_MENSAGEM}", headers=_cabecalho())

    assert criada.status_code == 201
    assert lista.status_code == 200
    assert lista.json()[0]["texto_da_mensagem"] == "Olá"
    assert consulta.status_code == 200
    assert dono.status_code == 422
    assert str(_OUTRA) not in dono.text
    assert solta.status_code == 404
    assert isinstance(mensagens.cadastrar.await_args.args[3], CadastroDeMensagem)
    assert mensagens.cadastrar.await_args.args[:3] == (_CONTA, _VIAGEM, _CONVERSA)
    assert mensagens.buscar.await_args.args == (_CONTA, _VIAGEM, _CONVERSA, _MENSAGEM)

    mensagens.cadastrar.side_effect = RecursoNaoEncontrado()
    mensagens.buscar.side_effect = RecursoNaoEncontrado()
    mensagens.listar.side_effect = RecursoNaoEncontrado()
    with _cliente(monkeypatch, mensagens=mensagens) as cliente:
        alheia = cliente.post(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens",
            headers=_cabecalho(_OUTRA),
            json=_corpo_da_mensagem(id_da_geracao=str(_GERACAO)),
        )
        outra_conversa = cliente.get(
            f"/viagens/{_OUTRA}/conversa/{_CONVERSA}/mensagens/{_MENSAGEM}",
            headers=_cabecalho(),
        )
        alteracao = cliente.patch(
            f"/viagens/{_VIAGEM}/conversa/{_CONVERSA}/mensagens/{_MENSAGEM}",
            headers=_cabecalho(_OUTRA),
            json={"texto_da_mensagem": "invasão"},
        )
        exclusao = cliente.delete(
            f"/viagens/{_OUTRA}/conversa/{_CONVERSA}/mensagens/{_MENSAGEM}",
            headers=_cabecalho(),
        )

    assert alheia.status_code == 404
    assert outra_conversa.status_code == 404
    assert alteracao.status_code == 405
    assert exclusao.status_code == 405
    assert mensagens.cadastrar.await_args.args[:3] == (_OUTRA, _VIAGEM, _CONVERSA)
    assert mensagens.cadastrar.await_args.args[3].id_da_geracao == _GERACAO
    assert mensagens.buscar.await_args.args[:2] == (_CONTA, _OUTRA)
    mensagens.atualizar.assert_not_called()
    mensagens.excluir.assert_not_called()


def test_geracao_propria_e_vinculos_de_outro_contexto(monkeypatch):
    geracoes = AsyncMock(spec=GeracaoServico)
    geracoes.cadastrar.return_value = _geracao()
    geracoes.buscar.return_value = _geracao()
    geracoes.listar.return_value = [_geracao()]

    with _cliente(monkeypatch, geracoes=geracoes) as cliente:
        criada = cliente.post(
            f"/viagens/{_VIAGEM}/geracoes",
            headers=_cabecalho(),
            json=_corpo_da_geracao(),
        )
        consulta = cliente.get(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}",
            headers=_cabecalho(),
        )
        dono = cliente.post(
            f"/viagens/{_VIAGEM}/geracoes",
            headers=_cabecalho(),
            json=_corpo_da_geracao(id_da_viagem=str(_OUTRA), id_do_usuario=str(_OUTRA)),
        )
        solta = cliente.get(f"/geracoes/{_GERACAO}", headers=_cabecalho())

    assert criada.status_code == 201
    assert criada.json()["status_geracao"] == "pendente"
    assert consulta.status_code == 200
    assert dono.status_code == 422
    assert solta.status_code == 404
    assert isinstance(geracoes.cadastrar.await_args.args[2], CadastroDeGeracao)
    assert geracoes.buscar.await_args.args == (_CONTA, _VIAGEM, _GERACAO)

    geracoes.cadastrar.side_effect = [RecursoNaoEncontrado(), Conflito(), RecursoNaoEncontrado()]
    geracoes.buscar.side_effect = RecursoNaoEncontrado()
    with _cliente(monkeypatch, geracoes=geracoes) as cliente:
        viagem_alheia = cliente.post(
            f"/viagens/{_OUTRA}/geracoes",
            headers=_cabecalho(),
            json=_corpo_da_geracao(id_mensagem=str(_MENSAGEM), id_proposta_gerada=str(_PROPOSTA)),
        )
        proposta_ocupada = cliente.post(
            f"/viagens/{_VIAGEM}/geracoes",
            headers=_cabecalho(),
            json=_corpo_da_geracao(id_proposta_gerada=str(_PROPOSTA)),
        )
        leitura = cliente.get(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}",
            headers=_cabecalho(_OUTRA),
        )

    assert viagem_alheia.status_code == 404
    assert proposta_ocupada.status_code == 409
    assert leitura.status_code == 404
    pedido = geracoes.cadastrar.await_args_list[-2].args
    assert pedido[:2] == (_CONTA, _OUTRA)
    assert pedido[2].id_mensagem == _MENSAGEM
    assert pedido[2].id_proposta_gerada == _PROPOSTA
    assert geracoes.cadastrar.await_args.args[2].id_proposta_gerada == _PROPOSTA
    assert geracoes.buscar.await_args.args[0] == _OUTRA


def test_chamada_propria_nao_escolhe_aviso_nem_geracao_alheia(monkeypatch):
    chamadas = AsyncMock(spec=ChamadaIAServico)
    chamadas.cadastrar.return_value = _chamada()
    chamadas.buscar.return_value = _chamada()
    chamadas.listar.return_value = [_chamada()]

    with _cliente(monkeypatch, chamadas=chamadas) as cliente:
        criada = cliente.post(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}/chamadas-ia",
            headers=_cabecalho(),
            json=_corpo_da_chamada(),
        )
        consulta = cliente.get(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}/chamadas-ia/{_CHAMADA}",
            headers=_cabecalho(),
        )
        lista = cliente.get(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}/chamadas-ia",
            headers=_cabecalho(),
        )
        aviso = cliente.post(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}/chamadas-ia",
            headers=_cabecalho(),
            json=_corpo_da_chamada(id_aviso=str(_AVISO), id_do_usuario=str(_OUTRA)),
        )
        solta = cliente.get(f"/chamadas-ia/{_CHAMADA}", headers=_cabecalho())
        aviso_solto = cliente.post(
            f"/viagens/{_VIAGEM}/propostas/{_PROPOSTA}/avisos",
            headers=_cabecalho(),
            json={"id_chamada": str(_CHAMADA)},
        )

    assert criada.status_code == 201
    assert consulta.status_code == 200
    assert consulta.json()["custo_dolar"] == "0.001200"
    assert lista.status_code == 200
    assert aviso.status_code == 422
    assert str(_AVISO) not in aviso.text
    assert solta.status_code == 404
    assert aviso_solto.status_code == 422
    assert str(_CHAMADA) not in aviso_solto.text
    assert isinstance(chamadas.cadastrar.await_args.args[3], CadastroDeChamadaIA)
    assert chamadas.cadastrar.await_args.args[:3] == (_CONTA, _VIAGEM, _GERACAO)
    assert chamadas.buscar.await_args.args == (_CONTA, _VIAGEM, _GERACAO, _CHAMADA)
    chamadas.cadastrar.assert_awaited_once()

    chamadas.cadastrar.side_effect = RecursoNaoEncontrado()
    chamadas.buscar.side_effect = RecursoNaoEncontrado()
    with _cliente(monkeypatch, chamadas=chamadas) as cliente:
        geracao_alheia = cliente.post(
            f"/viagens/{_OUTRA}/geracoes/{_GERACAO}/chamadas-ia",
            headers=_cabecalho(),
            json=_corpo_da_chamada(),
        )
        leitura = cliente.get(
            f"/viagens/{_VIAGEM}/geracoes/{_GERACAO}/chamadas-ia/{_CHAMADA}",
            headers=_cabecalho(_OUTRA),
        )

    assert geracao_alheia.status_code == 404
    assert leitura.status_code == 404
    assert chamadas.cadastrar.await_args.args[:3] == (_CONTA, _OUTRA, _GERACAO)
    assert chamadas.buscar.await_args.args[0] == _OUTRA
