"""HTTP do cadastro de usuário, com o serviço substituído. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_CONFLITO,
    MENSAGEM_DADOS_INVALIDOS,
    MENSAGEM_ERRO_INTERNO,
    Conflito,
)
from app.esquemas.usuario import CadastroDeUsuario, UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.conta import obter_servico_de_usuario
from app.servicos.usuario import UsuarioServico

_IDENTIFICADOR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
    )


def _pedido(**alteracoes) -> dict[str, object]:
    corpo = {
        "nome_completo": "Pessoa de exemplo",
        "email": "pessoa@exemplo.com",
        "senha": "uma-frase-de-exemplo",
        "telefone": "11900000000",
        "pais_onde_mora": "Brasil",
        "caminho_da_foto": "fotos/perfil",
        "data_aceite_termos": "2026-11-03T19:00:00Z",
    }
    corpo.update(alteracoes)
    return corpo


def _saida() -> UsuarioSaida:
    return UsuarioSaida(
        id=_IDENTIFICADOR,
        nome_completo="Pessoa de exemplo",
        email="pessoa@exemplo.com",
        telefone="11900000000",
        pais_onde_mora="Brasil",
        caminho_da_foto="fotos/perfil",
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _cliente(
    servico: AsyncMock,
    monkeypatch,
    *,
    raise_server_exceptions: bool = True,
) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: servico
    return TestClient(aplicacao, raise_server_exceptions=raise_server_exceptions)


def _servico(resultado: UsuarioSaida | None = None) -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)
    servico.cadastrar.return_value = resultado or _saida()
    return servico


def test_dependencia_monta_o_servico_com_a_sessao_recebida():
    sessao = AsyncMock()

    servico = obter_servico_de_usuario(sessao)

    assert isinstance(servico, UsuarioServico)
    assert servico._sessao is sessao


def test_cadastro_bem_sucedido_devolve_a_conta_sem_senha(monkeypatch):
    servico = _servico()
    saida = _saida()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/usuarios", json=_pedido())

    assert resposta.status_code == 201
    assert resposta.json() == saida.para_json()
    assert "senha" not in resposta.json()
    assert "senha_protegida" not in resposta.json()
    assert "uma-frase-de-exemplo" not in resposta.text
    argumento = servico.cadastrar.await_args.args[0]
    assert isinstance(argumento, CadastroDeUsuario)
    assert argumento.email == "pessoa@exemplo.com"
    assert argumento.senha == "uma-frase-de-exemplo"
    servico.cadastrar.assert_awaited_once()


def test_cadastro_recusa_corpo_invalido_sem_chamar_o_servico(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        sem_nome = cliente.post("/usuarios", json=_pedido(nome_completo="  "))
        email = cliente.post("/usuarios", json=_pedido(email="sem-arroba"))
        senha = cliente.post("/usuarios", json=_pedido(senha="1234567"))
        instante = cliente.post(
            "/usuarios",
            json=_pedido(data_aceite_termos="2026-11-03T19:00:00"),
        )

    assert sem_nome.status_code == 422
    assert sem_nome.json()["codigo"] == "dados_invalidos"
    assert sem_nome.json()["mensagem"] == MENSAGEM_DADOS_INVALIDOS
    assert sem_nome.json()["campos"] == [{"campo": "nome_completo", "mensagem": "tamanho inválido"}]
    assert email.status_code == 422
    assert email.json()["campos"] == [{"campo": "email", "mensagem": "valor inválido"}]
    assert "sem-arroba" not in email.text
    assert senha.status_code == 422
    assert senha.json()["campos"][0]["campo"] == "senha"
    assert instante.status_code == 422
    assert instante.json()["campos"] == [
        {"campo": "data_aceite_termos", "mensagem": "valor inválido"},
    ]
    servico.cadastrar.assert_not_called()


def test_cadastro_recusa_campo_controlado_pelo_sistema(monkeypatch):
    servico = _servico()
    proibidos = (
        "id",
        "senha_protegida",
        "data_criacao",
        "data_atualizacao",
    )

    with _cliente(servico, monkeypatch) as cliente:
        respostas = {
            campo: cliente.post("/usuarios", json=_pedido(**{campo: "valor-de-fora"}))
            for campo in proibidos
        }

    for campo, resposta in respostas.items():
        assert resposta.status_code == 422
        assert resposta.json()["codigo"] == "dados_invalidos"
        assert resposta.json()["campos"] == [
            {"campo": campo, "mensagem": "campo não reconhecido"},
        ]
        assert "valor-de-fora" not in resposta.text
    servico.cadastrar.assert_not_called()


def test_cadastro_com_email_duplicado_responde_conflito(monkeypatch):
    servico = _servico()
    servico.cadastrar.side_effect = Conflito()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/usuarios", json=_pedido(email="Pessoa@Exemplo.com"))

    assert resposta.status_code == 409
    assert resposta.json() == {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
    assert "Pessoa@Exemplo.com" not in resposta.text
    assert "campos" not in resposta.json()


def test_falha_de_integridade_no_cadastro_responde_conflito_sem_sql(monkeypatch):
    servico = _servico()
    servico.cadastrar.side_effect = IntegrityError(
        "INSERT INTO usuarios (email) VALUES (%(email)s)",
        {"email": "pessoa@exemplo.com"},
        Exception("duplicate key"),
    )

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/usuarios", json=_pedido())

    assert resposta.status_code == 409
    assert resposta.json() == {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
    assert "INSERT" not in resposta.text
    assert "duplicate key" not in resposta.text
    assert "segredo-de-teste" not in resposta.text


def test_falha_inesperada_no_cadastro_nao_revela_o_detalhe(monkeypatch):
    servico = _servico()
    servico.cadastrar.side_effect = RuntimeError("senha_protegida=scrypt$sal")

    with _cliente(servico, monkeypatch, raise_server_exceptions=False) as cliente:
        resposta = cliente.post("/usuarios", json=_pedido())

    assert resposta.status_code == 500
    assert resposta.json() == {"codigo": "erro_interno", "mensagem": MENSAGEM_ERRO_INTERNO}
    assert "scrypt" not in resposta.text
    assert "senha_protegida" not in resposta.text


def test_openapi_do_cadastro_omite_senha_e_as_outras_operacoes(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    operacao = documento["paths"]["/usuarios"]["post"]
    assert set(documento["paths"]["/usuarios"]) == {"post"}
    assert set(documento["paths"]["/usuarios/{identificador}"]) == {"get", "patch", "delete"}
    assert operacao["tags"] == ["Conta"]
    assert operacao["summary"] == "Cadastrar usuário"
    assert "201" in operacao["responses"]
    assert "409" in operacao["responses"]
    assert "422" in operacao["responses"]
    esquemas = documento["components"]["schemas"]
    registro = documento["paths"]["/auth/registrar"]["post"]
    assert set(documento["paths"]["/auth/registrar"]) == {"post"}
    assert registro["summary"] == "Cadastrar usuário"
    assert "201" in registro["responses"]
    assert "senha" not in esquemas["UsuarioSaida"]["properties"]
    assert "senha_protegida" not in esquemas["UsuarioSaida"]["properties"]
    pedido = esquemas["CadastroDeUsuario"]["properties"]
    assert set(pedido) == {
        "nome_completo",
        "email",
        "senha",
        "telefone",
        "pais_onde_mora",
        "caminho_da_foto",
        "data_aceite_termos",
        "aceitou_termos",
        "versao_dos_termos",
    }
    assert "id" not in pedido
    assert "senha_protegida" not in pedido
    assert pedido["senha"]["minLength"] == 8


def test_registro_grava_pelo_mesmo_servico_e_esconde_o_hash(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        resposta = cliente.post("/auth/registrar", json=_pedido())
        curto = cliente.post("/auth/registrar", json=_pedido(senha="1234567"))
        email = cliente.post("/auth/registrar", json=_pedido(email="sem-arroba"))

    assert resposta.status_code == 201
    assert "senha" not in resposta.json()
    assert "senha_protegida" not in resposta.json()
    assert "uma-frase-de-exemplo" not in resposta.text
    assert isinstance(servico.cadastrar.await_args.args[0], CadastroDeUsuario)
    assert curto.status_code == 422
    assert curto.json()["campos"][0]["campo"] == "senha"
    assert "1234567" not in curto.text
    assert email.status_code == 422
    assert email.json()["campos"] == [{"campo": "email", "mensagem": "valor inválido"}]
    servico.cadastrar.assert_awaited_once()


def test_registro_com_email_duplicado_ou_corrida_responde_conflito(monkeypatch):
    servico = _servico()
    servico.cadastrar.side_effect = Conflito()

    with _cliente(servico, monkeypatch) as cliente:
        repetido = cliente.post("/auth/registrar", json=_pedido())

    servico.cadastrar.side_effect = IntegrityError(
        "INSERT INTO usuarios (email) VALUES (%(email)s)",
        {"email": "pessoa@exemplo.com"},
        Exception("duplicate key"),
    )
    with _cliente(servico, monkeypatch) as cliente:
        corrida = cliente.post("/auth/registrar", json=_pedido())

    assert repetido.status_code == 409
    assert corrida.status_code == 409
    assert repetido.json()["codigo"] == "conflito"
    assert "INSERT" not in corrida.text
    assert "duplicate key" not in corrida.text
    assert "pessoa@exemplo.com" not in repetido.text


def test_cadastro_sem_aceite_aponta_o_campo_aceitou_termos(monkeypatch):
    """O1: o 422 do aceite ausente ou falso aponta `aceitou_termos`, não o corpo inteiro."""

    servico = _servico()
    sem = _pedido()
    sem.pop("data_aceite_termos")

    with _cliente(servico, monkeypatch) as cliente:
        ausente = cliente.post("/auth/registrar", json=sem)
        falso = cliente.post("/auth/registrar", json={**sem, "aceitou_termos": False})
        data_invalida = cliente.post("/auth/registrar", json=_pedido(data_aceite_termos="2026-11-03T19:00:00"))
        pela_data = cliente.post("/auth/registrar", json=_pedido())

    for resposta in (ausente, falso):
        assert resposta.status_code == 422
        assert resposta.json()["campos"] == [{"campo": "aceitou_termos", "mensagem": "valor inválido"}]
    assert [c["campo"] for c in data_invalida.json()["campos"]] == ["data_aceite_termos"]  # só o erro real
    assert pela_data.status_code == 201
    servico.cadastrar.assert_awaited_once()
