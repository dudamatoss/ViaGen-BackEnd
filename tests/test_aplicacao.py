import psycopg
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.erros import MENSAGEM_ERRO_INTERNO
from app.main import criar_aplicacao


def _configuracao(ambiente: str = "local") -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente=ambiente,
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo="" if ambiente == "local" else "a" * 32,
    )


def test_importar_os_modulos_nao_abre_conexao(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a importação não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    import app.main
    import app.persistencia
    import app.registro
    import app.rotas

    assert app.main.criar_aplicacao
    assert app.persistencia.Base
    assert app.registro.configurar_registro
    assert app.rotas.saude


def test_aplicacao_sobe_e_a_rota_de_saude_responde():
    aplicacao = criar_aplicacao(_configuracao())

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/health")

    assert resposta.status_code == 200
    assert resposta.json() == {"status": "ok"}


def test_saude_nao_consulta_o_banco(monkeypatch):
    async def conexao_proibida(**_parametros):
        raise AssertionError("a rota de saúde não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/health")

    assert resposta.status_code == 200


def test_documentacao_aparece_no_ambiente_local():
    aplicacao = criar_aplicacao(_configuracao("local"))

    with TestClient(aplicacao) as cliente:
        assert cliente.get("/docs").status_code == 200
        assert cliente.get("/openapi.json").status_code == 200


def test_cors_so_reflete_a_origem_configurada():
    liberada = _configuracao()
    liberada.viagen_cors_origens = ["http://localhost:3000"]
    with TestClient(criar_aplicacao(liberada)) as cliente:
        permitida = cliente.get("/health", headers={"Origin": "http://localhost:3000"})
        recusada = cliente.get("/health", headers={"Origin": "http://outra.exemplo"})
        previa = cliente.options(
            "/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

    assert permitida.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-origin" not in recusada.headers
    assert previa.status_code == 200
    assert previa.headers["access-control-allow-origin"] == "http://localhost:3000"

    with TestClient(criar_aplicacao(_configuracao())) as cliente:
        resposta = cliente.get("/health", headers={"Origin": "http://localhost:3000"})

    assert "access-control-allow-origin" not in resposta.headers


def test_documentacao_fica_oculta_fora_do_ambiente_local():
    aplicacao = criar_aplicacao(_configuracao("producao"))

    with TestClient(aplicacao) as cliente:
        assert cliente.get("/docs").status_code == 404
        assert cliente.get("/openapi.json").status_code == 404


def test_erro_interno_nao_revela_a_senha():
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.get("/falha-de-teste")
    async def falha() -> None:
        raise RuntimeError("senha=segredo-de-teste")

    with TestClient(aplicacao, raise_server_exceptions=False) as cliente:
        resposta = cliente.get("/falha-de-teste")

    assert resposta.status_code == 500
    assert resposta.json() == {"codigo": "erro_interno", "mensagem": MENSAGEM_ERRO_INTERNO}
    assert "segredo-de-teste" not in resposta.text


def test_documentacao_fica_desligada_sem_a_variavel_de_ambiente(monkeypatch):
    """AUD-19: sem VIAGEN_AMBIENTE o padrão é seguro; só `local` explícito liga a documentação."""

    monkeypatch.delenv("VIAGEN_AMBIENTE", raising=False)
    padrao = Configuracao(
        _env_file=None,
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_jwt_segredo="a" * 32,
    )

    assert padrao.viagen_ambiente != "local"
    with TestClient(criar_aplicacao(padrao)) as cliente:
        for caminho in ("/docs", "/redoc", "/openapi.json"):
            assert cliente.get(caminho).status_code == 404, caminho

    with TestClient(criar_aplicacao(_configuracao("local"))) as cliente:
        for caminho in ("/docs", "/redoc", "/openapi.json"):
            assert cliente.get(caminho).status_code == 200, caminho
