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
from pydantic import ValidationError

from app.ia.cliente import (
    _ENTRADA_DE_VERIFICACAO,
    esquecer_cliente,
    obter_cliente,
    solicitar_geracao,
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
        "viagen_ambiente": "local",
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


def test_envelope_rejeitado_pelo_sdk_ainda_entrega_o_json(monkeypatch):
    corpo = {
        "model": "modelo-de-teste",
        "status": "completed",
        "output_text": (
            '{"texto":"Resumo.","candidato":{"quantidade_de_dias":1,'
            '"quantidade_de_viajantes":1,"data_de_inicio":"2026-12-01",'
            '"data_de_termino":"2026-12-01","moeda":"BRL",'
            '"faixa_de_orcamento":"nao_definido","dias":[{"numero_do_dia":1,'
            '"data_dia":"2026-12-01","titulo_do_dia":"Centro","paradas":[]}],'
            '"avisos":[]},"informacoes_ausentes":[],"avisos":[]}'
        ),
        "usage": {
            "input_tokens": 3,
            "output_tokens": 4,
            "input_tokens_details": {"cached_tokens": 1},
        },
    }

    class _Envelope:
        async def parse(self):
            raise ValidationError.from_exception_data(
                "Response",
                [{"type": "missing", "loc": ("output", 0, "content"), "input": {}}],
            )

        async def json(self):
            return corpo

    class _Bruto:
        async def create(self, **_kwargs):
            return _Envelope()

    class _Respostas:
        with_raw_response = _Bruto()

        async def parse(self, **_kwargs):
            raise AssertionError("o parse direto não deve ser usado")

    cliente = SimpleNamespace(responses=_Respostas())
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _configuracao: cliente)

    uso = asyncio.run(
        solicitar_geracao(
            _configuracao(),
            instrucoes="instruções",
            entrada=[{"role": "user", "content": "pedido"}],
        )
    )

    assert uso.modelo == "modelo-de-teste"
    assert uso.saida.texto == "Resumo."
    assert uso.texto_enviado == 3
    assert uso.texto_reusado == 1
    assert uso.texto_resposta == 4


def test_simbolo_privado_do_sdk_usado_pelo_cliente_continua_existindo():
    # app/ia/cliente.py::_chamar depende deste símbolo privado. Se um upgrade do
    # SDK o mover, a falha aparece aqui e não na primeira geração real.
    from openai.lib._parsing._responses import type_to_text_format_param

    assert callable(type_to_text_format_param)


def test_requirements_trava_a_versao_do_openai():
    from pathlib import Path

    linhas = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text().splitlines()
    assert any(linha.startswith("openai==") for linha in linhas)


def test_json_do_texto_remove_cercas_e_preserva_o_resto():
    from app.ia.cliente import _json_do_texto

    assert _json_do_texto('  {"a": 1}  ') == '{"a": 1}'
    assert _json_do_texto('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert _json_do_texto('```\n{"a": 1}') == '{"a": 1}'
    assert _json_do_texto('{"a": 1}\n```') == '{"a": 1}\n```'
    assert _json_do_texto('```json\n{"a": 1}\n```\n') == '{"a": 1}'
    assert _json_do_texto("Segue: {\"a\": 1}") == 'Segue: {"a": 1}'
    assert _json_do_texto("") == ""


def test_texto_da_saida_prefere_o_texto_direto_e_junta_as_partes():
    from app.ia.cliente import _texto_da_saida

    assert _texto_da_saida({"output_text": "direto", "output": []}) == "direto"
    assert _texto_da_saida({"output_text": "  ", "output": "x"}) == ""
    corpo = {
        "output": [
            "ignorado",
            {"content": "nao-lista"},
            {"content": [1, {"text": "um"}, {"output_text": "dois"}, {"json": "tres"}, {"text": "  "}]},
            {"content": [{"parsed": {"k": 1}}, {"parsed": "texto"}]},
        ]
    }
    assert _texto_da_saida(corpo) == 'umdoistres{"k": 1}'
    assert _texto_da_saida({}) == ""


def test_forma_da_resposta_descreve_sem_vazar_o_texto():
    from app.ia.cliente import _forma_da_resposta

    corpo = {
        "status": "incomplete",
        "output_text": "  ",
        "usage": {"output_tokens": 9},
        "output": [
            "x",
            {"type": "message", "content": [{"type": "output_text", "text": " segredo "}, {"type": "refusal"}, 3]},
            {"type": "reasoning"},
        ],
    }
    forma = _forma_da_resposta(corpo)
    assert forma["status"] == "incomplete"
    assert forma["tem_output_text"] is False
    assert forma["tokens_saida"] == 9
    assert forma["chaves"] == ["output", "output_text", "status", "usage"]
    assert forma["output"] == [
        {
            "tipo": "message",
            "conteudos": [
                {"tipo": "output_text", "texto": "str", "tamanho": 7},
                {"tipo": "refusal", "texto": "NoneType", "tamanho": None},
            ],
        },
        {"tipo": "reasoning", "conteudos": []},
    ]
    assert "segredo" not in str(forma)
    vazia = _forma_da_resposta({"usage": "x"})
    assert vazia["output"] == [] and vazia["tokens_saida"] is None


def test_uso_e_inteiro_toleram_usage_ausente_ou_invalido():
    from app.ia.cliente import _inteiro, _uso

    assert _uso(SimpleNamespace(model=" ", usage=None)) == ("", None, None, None)
    assert _uso(SimpleNamespace()) == ("", None, None, None)
    completo = SimpleNamespace(
        model="modelo-x",
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=4,
            input_tokens_details=SimpleNamespace(cached_tokens=3),
        ),
    )
    assert _uso(completo) == ("modelo-x", 10, 3, 4)
    invalido = SimpleNamespace(
        model=7,
        usage=SimpleNamespace(input_tokens="10", output_tokens=-1, input_tokens_details=None),
    )
    assert _uso(invalido) == ("", None, None, None)
    assert _inteiro(True) is None
    assert _inteiro(1.5) is None
    assert _inteiro(-1) is None
    assert _inteiro(None) is None
    assert _inteiro(0) == 0
