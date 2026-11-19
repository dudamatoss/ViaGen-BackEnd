"""HTTP dos dados da própria conta. Os serviços são substituídos e o banco não abre."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import jwt
import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO, RecursoNaoEncontrado
from app.esquemas.configuracao import ConfiguracaoSaida
from app.esquemas.notificacao import NotificacaoSaida
from app.esquemas.preferencia import PreferenciaSaida
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.dados_da_conta import (
    obter_servico_de_configuracao,
    obter_servico_de_notificacao,
    obter_servico_de_preferencia,
)
from app.servicos.configuracao import ConfiguracaoServico
from app.servicos.notificacao import NotificacaoServico
from app.servicos.preferencia import PreferenciaServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_CONTA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRA = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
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


def _usuario(identificador: uuid.UUID = _CONTA) -> UsuarioSaida:
    return UsuarioSaida(
        id=identificador,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone="11900000000",
        pais_onde_mora="Brasil",
        caminho_da_foto="fotos/perfil",
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _preferencia(identificador: uuid.UUID = _CONTA) -> PreferenciaSaida:
    return PreferenciaSaida(
        id_do_usuario=identificador,
        estilo_de_viagem="economico",
        tipo_de_acomodacao="hotel",
        interesses="museus",
        destinos_que_quer_evitar="aeroportos lotados",
        data_atualizacao=_INSTANTE,
    )


def _notificacao(identificador: uuid.UUID = _CONTA) -> NotificacaoSaida:
    return NotificacaoSaida(
        id_do_usuario=identificador,
        avisa_roteiro=True,
        avisa_viagem=True,
        avisa_novidades=False,
        data_atualizacao=_INSTANTE,
    )


def _configuracao_da_conta(identificador: uuid.UUID = _CONTA) -> ConfiguracaoSaida:
    return ConfiguracaoSaida(
        id_do_usuario=identificador,
        idioma="pt-BR",
        aparencia_da_tela="claro",
        tamanho_da_fonte="padrao",
        data_atualizacao=_INSTANTE,
    )


def _cliente(monkeypatch, **servicos: AsyncMock) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    dependencias = {
        "usuarios": obter_servico_de_usuario,
        "preferencias": obter_servico_de_preferencia,
        "notificacoes": obter_servico_de_notificacao,
        "configuracoes": obter_servico_de_configuracao,
    }
    for nome, servico in servicos.items():
        aplicacao.dependency_overrides[dependencias[nome]] = _devolver(servico)
    return TestClient(aplicacao)


def _devolver(servico: AsyncMock):
    def fornecer() -> AsyncMock:
        return servico

    return fornecer


def _servico_de_usuario(conta: UsuarioSaida | None = None) -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)
    servico.buscar_autenticado.return_value = conta or _usuario()
    servico.buscar.return_value = conta or _usuario()
    servico.atualizar.return_value = conta or _usuario()
    return servico


def _token(identificador: uuid.UUID = _CONTA) -> str:
    return criar_token_de_acesso(identificador, _configuracao())


def _cabecalho(identificador: uuid.UUID = _CONTA) -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(identificador)}"}


def _recusa() -> dict[str, str]:
    return {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}


def _ausente() -> dict[str, str]:
    return {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}


def _pedidos_protegidos() -> list[tuple[str, str, dict[str, object] | None]]:
    conta = str(_CONTA)
    return [
        ("GET", f"/usuarios/{conta}", None),
        ("PATCH", f"/usuarios/{conta}", {"nome_completo": "Pessoa de exemplo"}),
        ("POST", f"/usuarios/{conta}/preferencias", {}),
        ("GET", f"/usuarios/{conta}/preferencias", None),
        ("PATCH", f"/usuarios/{conta}/preferencias", {"interesses": "museus"}),
        ("DELETE", f"/usuarios/{conta}/preferencias", None),
        ("POST", f"/usuarios/{conta}/notificacoes", {}),
        ("GET", f"/usuarios/{conta}/notificacoes", None),
        ("PATCH", f"/usuarios/{conta}/notificacoes", {"avisa_novidades": True}),
        ("DELETE", f"/usuarios/{conta}/notificacoes", None),
        ("POST", f"/usuarios/{conta}/configuracao", {}),
        ("GET", f"/usuarios/{conta}/configuracao", None),
        (
            "PATCH",
            f"/usuarios/{conta}/configuracao",
            {"idioma": "pt-BR", "aparencia_da_tela": "claro"},
        ),
        ("DELETE", f"/usuarios/{conta}/configuracao", None),
    ]


def test_token_valido_consulta_e_altera_somente_a_propria_conta(monkeypatch):
    usuarios = _servico_de_usuario()
    preferencias = AsyncMock(spec=PreferenciaServico)
    notificacoes = AsyncMock(spec=NotificacaoServico)
    configuracoes = AsyncMock(spec=ConfiguracaoServico)
    preferencias.buscar.return_value = _preferencia()
    preferencias.atualizar.return_value = _preferencia()
    notificacoes.listar.return_value = [_notificacao()]
    notificacoes.atualizar.return_value = _notificacao()
    configuracoes.buscar.return_value = _configuracao_da_conta()
    configuracoes.atualizar.return_value = _configuracao_da_conta()

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        preferencias=preferencias,
        notificacoes=notificacoes,
        configuracoes=configuracoes,
    ) as cliente:
        conta = cliente.get(f"/usuarios/{_CONTA}", headers=_cabecalho())
        perfil = cliente.patch(
            f"/usuarios/{_CONTA}",
            headers=_cabecalho(),
            json={"nome_completo": "Pessoa de exemplo"},
        )
        preferencia = cliente.get(f"/usuarios/{_CONTA}/preferencias", headers=_cabecalho())
        aviso = cliente.get(f"/usuarios/{_CONTA}/notificacoes", headers=_cabecalho())
        configuracao = cliente.get(f"/usuarios/{_CONTA}/configuracao", headers=_cabecalho())
        saude = cliente.get("/health")

    assert conta.status_code == 200
    assert conta.json()["id"] == str(_CONTA)
    assert perfil.status_code == 200
    assert preferencia.status_code == 200
    assert preferencia.json()["id_do_usuario"] == str(_CONTA)
    assert aviso.status_code == 200
    assert aviso.json()[0]["id_do_usuario"] == str(_CONTA)
    assert configuracao.status_code == 200
    assert configuracao.json()["idioma"] == "pt-BR"
    assert saude.status_code == 200
    for resposta in (conta, perfil, preferencia, aviso, configuracao):
        assert "senha" not in resposta.text
        assert "senha_protegida" not in resposta.text
        assert _SEGREDO not in resposta.text
    assert usuarios.buscar.await_args.args == (_CONTA, _CONTA)
    assert usuarios.atualizar.await_args.args[0:2] == (_CONTA, _CONTA)
    assert preferencias.buscar.await_args.args == (_CONTA, _CONTA)
    assert notificacoes.listar.await_args.args == (_CONTA, _CONTA)
    assert configuracoes.buscar.await_args.args == (_CONTA, _CONTA)


def test_outra_conta_responde_404_e_o_caminho_nao_vira_quem_pede(monkeypatch):
    usuarios = _servico_de_usuario()
    preferencias = AsyncMock(spec=PreferenciaServico)
    notificacoes = AsyncMock(spec=NotificacaoServico)
    configuracoes = AsyncMock(spec=ConfiguracaoServico)
    async def conta_do_token(identificador: uuid.UUID) -> UsuarioSaida:
        return _usuario(identificador)

    usuarios.buscar_autenticado.side_effect = conta_do_token
    usuarios.buscar.side_effect = RecursoNaoEncontrado()
    usuarios.atualizar.side_effect = RecursoNaoEncontrado()
    preferencias.buscar.side_effect = RecursoNaoEncontrado()
    preferencias.atualizar.side_effect = RecursoNaoEncontrado()
    notificacoes.listar.side_effect = RecursoNaoEncontrado()
    notificacoes.atualizar.side_effect = RecursoNaoEncontrado()
    configuracoes.buscar.side_effect = RecursoNaoEncontrado()
    configuracoes.atualizar.side_effect = RecursoNaoEncontrado()

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        preferencias=preferencias,
        notificacoes=notificacoes,
        configuracoes=configuracoes,
    ) as cliente:
        consulta = cliente.get(f"/usuarios/{_OUTRA}", headers=_cabecalho())
        perfil = cliente.patch(
            f"/usuarios/{_CONTA}",
            headers=_cabecalho(_OUTRA),
            json={"nome_completo": "Outra pessoa"},
        )
        preferencia = cliente.patch(
            f"/usuarios/{_OUTRA}/preferencias",
            headers=_cabecalho(),
            json={"interesses": "praia"},
        )
        aviso = cliente.get(f"/usuarios/{_OUTRA}/notificacoes", headers=_cabecalho())
        leitura = cliente.patch(
            f"/usuarios/{_CONTA}/notificacoes",
            headers=_cabecalho(_OUTRA),
            json={"avisa_novidades": False},
        )
        configuracao = cliente.patch(
            f"/usuarios/{_OUTRA}/configuracao",
            headers=_cabecalho(),
            json={"idioma": "pt-BR", "aparencia_da_tela": "escuro"},
        )

    for resposta in (consulta, perfil, preferencia, aviso, leitura, configuracao):
        assert resposta.status_code == 404
        assert resposta.json() == _ausente()
        assert "outra@exemplo.com" not in resposta.text
        assert "senha_protegida" not in resposta.text
    assert usuarios.buscar.await_args.args == (_CONTA, _OUTRA)
    assert usuarios.atualizar.await_args.args[0:2] == (_OUTRA, _CONTA)
    assert preferencias.atualizar.await_args.args[0:2] == (_CONTA, _OUTRA)
    assert notificacoes.listar.await_args.args == (_CONTA, _OUTRA)
    assert notificacoes.atualizar.await_args.args[0:2] == (_OUTRA, _CONTA)
    assert configuracoes.atualizar.await_args.args[0:2] == (_CONTA, _OUTRA)


def test_pedido_sem_token_valido_responde_401_sem_abrir_o_recurso(monkeypatch):
    usuarios = _servico_de_usuario()
    agora = datetime.now(timezone.utc)
    expirado = criar_token_de_acesso(_CONTA, _configuracao(), agora=agora - timedelta(minutes=31))
    invalido = jwt.encode(
        {"sub": "conta", "iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )

    with _cliente(monkeypatch, usuarios=usuarios) as cliente:
        for metodo, caminho, corpo in _pedidos_protegidos():
            ausente = cliente.request(metodo, caminho, json=corpo)
            ruim = cliente.request(
                metodo,
                caminho,
                json=corpo,
                headers={"Authorization": f"Bearer {invalido}"},
            )
            vencido = cliente.request(
                metodo,
                caminho,
                json=corpo,
                headers={"Authorization": f"Bearer {expirado}"},
            )
            for resposta in (ausente, ruim, vencido):
                assert resposta.status_code == 401, f"{metodo} {caminho}"
                assert resposta.json() == _recusa()
                assert resposta.headers["www-authenticate"] == "Bearer"
                assert "conta" not in resposta.text
                assert _SEGREDO not in resposta.text

    usuarios.buscar_autenticado.assert_not_called()
    usuarios.buscar.assert_not_called()
    usuarios.atualizar.assert_not_called()


def test_corpo_nao_envia_senha_nem_dono_e_configuracao_exige_os_dois_campos(monkeypatch):
    usuarios = _servico_de_usuario()
    preferencias = AsyncMock(spec=PreferenciaServico)
    configuracoes = AsyncMock(spec=ConfiguracaoServico)

    with _cliente(
        monkeypatch,
        usuarios=usuarios,
        preferencias=preferencias,
        configuracoes=configuracoes,
    ) as cliente:
        senha = cliente.patch(
            f"/usuarios/{_CONTA}",
            headers=_cabecalho(),
            json={"senha": "uma-frase-de-exemplo", "senha_protegida": "hash"},
        )
        dono = cliente.patch(
            f"/usuarios/{_CONTA}/preferencias",
            headers=_cabecalho(),
            json={"id_do_usuario": str(_OUTRA), "interesses": "praia"},
        )
        incompleta = cliente.patch(
            f"/usuarios/{_CONTA}/configuracao",
            headers=_cabecalho(),
            json={"aparencia_da_tela": "Claro"},
        )

    assert senha.status_code == 422
    assert dono.status_code == 422
    assert incompleta.status_code == 422
    assert incompleta.json()["codigo"] == "dados_invalidos"
    assert incompleta.json()["campos"][0]["mensagem"] == "campo obrigatório"
    assert "uma-frase-de-exemplo" not in senha.text
    assert "hash" not in senha.text
    usuarios.atualizar.assert_not_called()
    preferencias.atualizar.assert_not_called()
    configuracoes.atualizar.assert_not_called()


def test_patch_da_configuracao_tamanho_da_fonte_e_opcional_e_validado(monkeypatch):
    configuracoes = AsyncMock(spec=ConfiguracaoServico)
    configuracoes.atualizar.return_value = _configuracao_da_conta()

    with _cliente(monkeypatch, usuarios=_servico_de_usuario(), configuracoes=configuracoes) as cliente:
        sem = cliente.patch(
            f"/usuarios/{_CONTA}/configuracao",
            headers=_cabecalho(),
            json={"idioma": "pt-BR", "aparencia_da_tela": "claro"},
        )
        com = cliente.patch(
            f"/usuarios/{_CONTA}/configuracao",
            headers=_cabecalho(),
            json={"idioma": "pt-BR", "aparencia_da_tela": "claro", "tamanho_da_fonte": "muito_grande"},
        )
        invalido = cliente.patch(
            f"/usuarios/{_CONTA}/configuracao",
            headers=_cabecalho(),
            json={"idioma": "pt-BR", "aparencia_da_tela": "claro", "tamanho_da_fonte": "enorme"},
        )
        nulo = cliente.patch(
            f"/usuarios/{_CONTA}/configuracao",
            headers=_cabecalho(),
            json={"idioma": "pt-BR", "aparencia_da_tela": "claro", "tamanho_da_fonte": None},
        )

    assert sem.status_code == 200 and com.status_code == 200
    assert sem.json()["tamanho_da_fonte"] == "padrao"
    assert configuracoes.atualizar.await_args_list[0].kwargs["tamanho_da_fonte"] is None
    assert configuracoes.atualizar.await_args_list[1].kwargs["tamanho_da_fonte"] == "muito_grande"
    assert invalido.status_code == 422 and nulo.status_code == 422
    assert configuracoes.atualizar.await_count == 2
