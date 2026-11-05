import asyncio
from types import SimpleNamespace

import httpx2
import pytest
from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
)

from app.configuracao import Configuracao
from app.erros import tratar_integracao_ia
from app.ia.cliente import (
    _ENTRADA_DE_VERIFICACAO,
    esquecer_cliente,
    obter_cliente,
    verificar_comunicacao,
)
from app.ia.erros import (
    ChaveDaOpenAIAusente,
    CredenciaisDaOpenAIInvalidas,
    LimiteDaOpenAIExcedido,
    ModeloDaOpenAIAusente,
    OpenAIIndisponivel,
    PrazoDaOpenAIEsgotado,
    RespostaDaOpenAIInesperada,
)

_CHAVE = "chave-de-teste"


@pytest.fixture(autouse=True)
def _isola_o_cliente():
    esquecer_cliente()
    yield
    esquecer_cliente()


def _configuracao(**alteracoes) -> Configuracao:
    dados = {
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "openai_api_key": _CHAVE,
        "openai_model": "modelo-de-teste",
        "openai_timeout": 30,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


class _ClienteFalso:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.responses = self
        self.chamadas = []
        self.erro = None
        self.resposta = SimpleNamespace(output_text="ok")
        self.fechado = False

    async def create(self, **kwargs):
        self.chamadas.append(kwargs)
        if self.erro is not None:
            raise self.erro
        return self.resposta

    async def close(self):
        self.fechado = True


def _instalar(monkeypatch):
    criados = []

    def fabrica(**kwargs):
        cliente = _ClienteFalso(**kwargs)
        criados.append(cliente)
        return cliente

    monkeypatch.setattr("app.ia.cliente.AsyncOpenAI", fabrica)
    return criados


def _pedido():
    return httpx2.Request("POST", "https://api.openai.com/v1/responses")


def _resposta(status: int):
    pedido = _pedido()
    return httpx2.Response(status, request=pedido, headers={"x-request-id": "req-teste"})


def test_chave_ausente_nao_cria_cliente(monkeypatch):
    criados = _instalar(monkeypatch)

    with pytest.raises(ChaveDaOpenAIAusente):
        asyncio.run(verificar_comunicacao(_configuracao(openai_api_key="  ")))

    assert criados == []


def test_modelo_ausente_nao_cria_cliente(monkeypatch):
    criados = _instalar(monkeypatch)

    with pytest.raises(ModeloDaOpenAIAusente):
        asyncio.run(verificar_comunicacao(_configuracao(openai_model="")))

    assert criados == []


def test_cliente_e_reutilizado_e_recebe_o_prazo(monkeypatch):
    criados = _instalar(monkeypatch)
    configuracao = _configuracao(openai_timeout=12.5)

    primeiro = obter_cliente(configuracao)
    segundo = obter_cliente(configuracao)

    assert primeiro is segundo
    assert len(criados) == 1
    assert criados[0].kwargs["api_key"] == _CHAVE
    assert criados[0].kwargs["timeout"] == 12.5
    assert criados[0].kwargs["max_retries"] == 0


def test_prazo_ou_chave_diferentes_trocam_o_cliente(monkeypatch):
    criados = _instalar(monkeypatch)

    async def cenario():
        primeiro = obter_cliente(_configuracao(openai_api_key="chave-um", openai_timeout=10))
        segundo = obter_cliente(_configuracao(openai_api_key="chave-dois", openai_timeout=10))
        terceiro = obter_cliente(_configuracao(openai_api_key="chave-dois", openai_timeout=20))
        await asyncio.sleep(0)
        return primeiro, segundo, terceiro

    primeiro, segundo, terceiro = asyncio.run(cenario())

    assert primeiro is not segundo
    assert segundo is not terceiro
    assert primeiro.fechado is True
    assert segundo.fechado is True
    assert [item.kwargs["timeout"] for item in criados] == [10.0, 10.0, 20.0]


def test_verificacao_devolve_o_texto_sem_gravar(monkeypatch):
    criados = _instalar(monkeypatch)

    texto = asyncio.run(verificar_comunicacao(_configuracao()))

    assert texto == "ok"
    chamada = criados[0].chamadas[0]
    assert chamada["model"] == "modelo-de-teste"
    assert chamada["input"] == _ENTRADA_DE_VERIFICACAO
    assert chamada["store"] is False
    assert chamada["max_output_tokens"] == 16
    assert "timeout" not in chamada


@pytest.mark.parametrize(
    ("erro", "esperado"),
    [
        (
            lambda: AuthenticationError(
                _CHAVE,
                response=_resposta(401),
                body={"error": _CHAVE},
            ),
            CredenciaisDaOpenAIInvalidas,
        ),
        (
            lambda: PermissionDeniedError(
                _CHAVE,
                response=_resposta(403),
                body=None,
            ),
            CredenciaisDaOpenAIInvalidas,
        ),
        (lambda: APITimeoutError(_pedido()), PrazoDaOpenAIEsgotado),
        (
            lambda: RateLimitError(_CHAVE, response=_resposta(429), body=None),
            LimiteDaOpenAIExcedido,
        ),
        (
            lambda: APIConnectionError(message=_CHAVE, request=_pedido()),
            OpenAIIndisponivel,
        ),
        (
            lambda: InternalServerError(_CHAVE, response=_resposta(503), body=None),
            OpenAIIndisponivel,
        ),
        (
            lambda: BadRequestError(_CHAVE, response=_resposta(400), body={"eco": _CHAVE}),
            RespostaDaOpenAIInesperada,
        ),
        (lambda: RuntimeError(_CHAVE), RespostaDaOpenAIInesperada),
    ],
)
def test_erros_do_provedor_viram_falhas_sem_a_chave(monkeypatch, caplog, erro, esperado):
    criados = _instalar(monkeypatch)
    criados_holder = criados

    async def executar():
        cliente = obter_cliente(_configuracao())
        cliente.erro = erro()
        return await verificar_comunicacao(_configuracao())

    with caplog.at_level("WARNING"), pytest.raises(esperado) as falha:
        asyncio.run(executar())

    assert _CHAVE not in str(falha.value)
    assert _CHAVE not in caplog.text
    assert criados_holder[0].chamadas


@pytest.mark.parametrize("resposta", [SimpleNamespace(output_text=""), SimpleNamespace(), SimpleNamespace(output_text=None)])
def test_resposta_vazia_ou_sem_texto_e_inesperada(monkeypatch, resposta):
    criados = _instalar(monkeypatch)

    async def executar():
        cliente = obter_cliente(_configuracao())
        cliente.resposta = resposta
        return await verificar_comunicacao(_configuracao())

    with pytest.raises(RespostaDaOpenAIInesperada) as falha:
        asyncio.run(executar())

    assert _CHAVE not in str(falha.value)
    assert criados[0].chamadas


def test_comando_manual_nao_imprime_o_texto_do_modelo(monkeypatch, capsys):
    async def confirmada(_configuracao):
        return "texto-do-modelo"

    monkeypatch.setattr("app.ia.verificar.carregar_configuracao", lambda: _configuracao())
    monkeypatch.setattr("app.ia.verificar.verificar_comunicacao", confirmada)
    from app.ia.verificar import main

    assert main() == 0
    assert capsys.readouterr().out.strip() == "comunicação confirmada"


def test_comando_manual_informa_chave_ausente(monkeypatch, capsys):
    monkeypatch.setattr(
        "app.ia.verificar.carregar_configuracao",
        lambda: _configuracao(openai_api_key=""),
    )
    from app.ia.verificar import main

    assert main() == 1
    saida = capsys.readouterr().out
    assert "não está configurada" in saida
    assert _CHAVE not in saida


def test_tratador_responde_503_sem_detalhe_da_chave():
    resposta = asyncio.run(tratar_integracao_ia(None, CredenciaisDaOpenAIInvalidas()))

    assert resposta.status_code == 503
    assert resposta.body
    corpo = resposta.body.decode()
    assert "integracao_indisponivel" in corpo
    assert _CHAVE not in corpo
    assert "As credenciais da integração com a IA foram recusadas." in corpo
