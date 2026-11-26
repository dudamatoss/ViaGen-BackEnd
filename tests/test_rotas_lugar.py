"""HTTP do catálogo de lugares, com o serviço substituído. Não abre o banco."""

import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_ERRO_INTERNO,
    MENSAGEM_NAO_ENCONTRADO,
    RecursoNaoEncontrado,
)
from app.esquemas.lugar import LugarSaida
from app.esquemas.usuario import UsuarioSaida
from app.main import criar_aplicacao
from app.rotas.lugar import obter_servico_de_lugar
from app.servicos.lugar import LugarServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario
from app.tokens import criar_token_de_acesso

_IDENTIFICADOR = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_CONTA = uuid.UUID("11111111-2222-3333-4444-555555555555")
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


def _pedido(**alteracoes) -> dict[str, object]:
    corpo = {
        "id_google": "google-paris",
        "nome_do_lugar": "Paris",
        "endereco_completo": "Centro",
        "cidade": "Paris",
        "pais": "França",
        "sigla_do_pais": "FR",
        "tipo_busca": "busca_de_texto_no_google",
    }
    corpo.update(alteracoes)
    return corpo


def _saida() -> LugarSaida:
    return LugarSaida(
        id=_IDENTIFICADOR,
        id_google="google-paris",
        nome_do_lugar="Paris",
        endereco_completo="Centro",
        cidade="Paris",
        pais="França",
        sigla_do_pais="FR",
        latitude=None,
        longitude=None,
        tipo_busca="busca_de_texto_no_google",
        data_consulta=_INSTANTE,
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


def _cliente(
    servico: AsyncMock,
    monkeypatch,
    *,
    raise_server_exceptions: bool = True,
    autenticar: bool = True,
) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste do endpoint não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_lugar] = lambda: servico
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    cliente = TestClient(aplicacao, raise_server_exceptions=raise_server_exceptions)
    if autenticar:
        token = criar_token_de_acesso(_CONTA, _configuracao())
        cliente.headers["Authorization"] = f"Bearer {token}"
    return cliente


def _servico() -> AsyncMock:
    servico = AsyncMock(spec=LugarServico)
    servico.buscar.return_value = _saida()
    servico.listar.return_value = [_saida()]
    return servico


def test_dependencia_monta_o_servico_com_a_sessao_recebida():
    sessao = AsyncMock()

    servico = obter_servico_de_lugar(sessao)

    assert isinstance(servico, LugarServico)
    assert servico._sessao is sessao


def test_consulta_de_lugar_existente_e_inexistente(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        existente = cliente.get(f"/lugares/{_IDENTIFICADOR}")
        servico.buscar.side_effect = RecursoNaoEncontrado()
        ausente = cliente.get(f"/lugares/{_IDENTIFICADOR}")
        invalido = cliente.get("/lugares/nao-e-uuid")

    assert existente.status_code == 200
    assert existente.json() == _saida().para_json()
    servico.buscar.assert_awaited_with(_IDENTIFICADOR)
    assert ausente.status_code == 404
    assert ausente.json() == {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
    assert invalido.status_code == 422
    assert invalido.json()["campos"][0]["mensagem"] == "formato inválido"


def test_falha_inesperada_nao_revela_o_detalhe(monkeypatch):
    servico = _servico()
    servico.buscar.side_effect = RuntimeError("id_google=google-paris")

    with _cliente(servico, monkeypatch, raise_server_exceptions=False) as cliente:
        resposta = cliente.get(f"/lugares/{_IDENTIFICADOR}")

    assert resposta.status_code == 500
    assert resposta.json() == {"codigo": "erro_interno", "mensagem": MENSAGEM_ERRO_INTERNO}
    assert "google-paris" not in resposta.text


def test_catalogo_exige_token_e_as_duas_contas_leem_o_mesmo_lugar(monkeypatch):
    servico = _servico()
    token_da_outra = criar_token_de_acesso(_OUTRA, _configuracao())

    with _cliente(servico, monkeypatch, autenticar=False) as cliente:
        ausente = cliente.get(f"/lugares/{_IDENTIFICADOR}")
        with _cliente(servico, monkeypatch) as autenticado:
            propria = autenticado.get(f"/lugares/{_IDENTIFICADOR}")
            alheia = autenticado.get(
                f"/lugares/{_IDENTIFICADOR}",
                headers={"Authorization": f"Bearer {token_da_outra}"},
            )
            alteracao = autenticado.patch(
                f"/lugares/{_IDENTIFICADOR}",
                json={"nome_do_lugar": "Outro nome"},
            )

    assert ausente.status_code == 401
    assert ausente.json()["codigo"] == "nao_autenticado"
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert propria.status_code == 200
    assert alheia.status_code == 200
    assert propria.json()["id"] == alheia.json()["id"]
    assert alteracao.status_code == 405
    assert servico.buscar.await_count == 2
    servico.atualizar.assert_not_called()


def test_openapi_do_catalogo_e_somente_leitura(monkeypatch):
    servico = _servico()

    with _cliente(servico, monkeypatch) as cliente:
        documento = cliente.get("/openapi.json").json()

    caminhos = {c for c in documento["paths"] if c.startswith("/lugares")}
    # Pós-entrega da Tarefa 14: `POST /lugares/pesquisa` e `POST /lugares/selecao` foram aposentadas.
    assert caminhos == {"/lugares/{identificador}"}
    assert set(documento["paths"]["/lugares/{identificador}"]) == {"get"}
    item = documento["paths"]["/lugares/{identificador}"]["get"]
    assert item["tags"] == ["Lugar"]
    assert any("HTTPBearer" in esquema for esquema in item["security"])
    assert "CadastroDeLugar" not in documento.get("components", {}).get("schemas", {})


def test_escrita_publica_no_catalogo_nao_existe_com_token_valido(monkeypatch):
    """AUD-01: cadastrar, apagar e listar o catálogo global não têm rota."""

    servico = _servico()
    with _cliente(servico, monkeypatch) as cliente:
        respostas = {
            "post /lugares": cliente.post("/lugares", json=_pedido()),
            "get /lugares": cliente.get("/lugares"),
            "delete /lugares/id": cliente.delete(f"/lugares/{_IDENTIFICADOR}"),
            "patch /lugares/id": cliente.patch(f"/lugares/{_IDENTIFICADOR}", json={"nome_do_lugar": "x"}),
            "put /lugares/id": cliente.put(f"/lugares/{_IDENTIFICADOR}", json=_pedido()),
        }
        token = criar_token_de_acesso(_OUTRA, _configuracao())
        alheia = cliente.delete(
            f"/lugares/{_IDENTIFICADOR}", headers={"Authorization": f"Bearer {token}"}
        )

    for nome, resposta in respostas.items():
        assert resposta.status_code in {404, 405}, nome
    assert alheia.status_code in {404, 405}
    servico.listar.assert_not_called()
    servico.excluir.assert_not_called()
    servico.atualizar.assert_not_called()


def test_pesquisa_e_selecao_de_lugares_nao_existem_mais(monkeypatch):
    """Pós-entrega T14: rotas aposentadas (sem tela e sem consumidor). O catálogo segue só de leitura."""

    with _cliente(_servico(), monkeypatch) as cliente:
        token = criar_token_de_acesso(_OUTRA, _configuracao())
        cabecalho = {"Authorization": f"Bearer {token}"}
        pesquisa = cliente.post("/lugares/pesquisa", json={"texto": "museu"}, headers=cabecalho)
        selecao = cliente.post("/lugares/selecao", json={"id_google": "google-paris"}, headers=cabecalho)

    assert pesquisa.status_code in {404, 405}
    assert selecao.status_code in {404, 405}
