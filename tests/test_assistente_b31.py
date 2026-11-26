"""B3.1: correções da revisão da B2. Sem banco, sem OpenAI, sem Google (o teste com banco é outro arquivo)."""

import asyncio
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import LugarVerificado, OperacaoPlanejada
from app.servicos import recomendacoes
from app.ia.assistente import AssistenteServico, TEXTO_DE_PRAZO_ESGOTADO
from app.ia.cliente import (
    LIMITE_DE_SAIDA_DO_TURNO,
    PRAZO_TOTAL_DO_TURNO,
    esquecer_cliente,
    solicitar_turno,
)
from app.ia.erros import PrazoDaOpenAIEsgotado
from app.ia.ferramentas import FERRAMENTAS, NOME_DETALHES, NOME_PROPOR, ExecutorDeFerramentas
from app.ia.prompts.saida import SaidaDoTurno
from app.ia.turno import afirma_execucao
from app.ia.verificacao import AVISO_NOMES_NAO_VERIFICADOS, RESPOSTA_SEM_NOMES, nomes_proprios_nao_verificados
from app.modelos.lugar import Lugar
from app.repositorios.lugar import LugarRepository
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import (
    _cenario,
    _Modelo,
    _pesquisa,
    _proposta,
    _saida,
    _servico,
)
from tests.test_ia_alteracao import _contexto as contexto_de_alteracao
from tests.test_ia_assistente import _CONTA, _VIAGEM, _Memoria, _configuracao, _contexto_com_proposta, _fabrica, _falar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


# ---------- M1: nome de uma palavra ----------


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("Fulano é a melhor balada.", ["Fulano"]),  # começo de frase
        ("Recomendo: Skye.", ["Skye"]),  # depois de dois-pontos
        ("Sugestões: Fasano, Figueira e Skye.", ["Fasano", "Figueira e Skye"]),
        ("Que tal o Fasano?", ["Fasano"]),
        ("Pesquisei os melhores. Skye é ótimo.", ["Skye"]),
        ("Veja isto; Skye abre às 22h.", ["Skye"]),
    ],
)
def test_nome_de_uma_palavra_nao_passa_nem_no_comeco_de_frase_nem_depois_de_dois_pontos(texto, esperado):
    assert nomes_proprios_nao_verificados(texto, contexto_de_alteracao()) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "Claro! Posso pesquisar bares e baladas. Qual você prefere?",
        "Normalmente abre às 22h. O Mercado abre cedo.",
        "Visite o Mercado e depois o Farol, em Salvador.",
        "Pronto para pesquisar. Diga o tipo de lugar.",
        "Dia 1: Mercado e Farol. Dia 2: Praia.",
    ],
)
def test_texto_comum_continua_passando(texto):
    assert nomes_proprios_nao_verificados(texto, contexto_de_alteracao()) == []


def test_nome_de_uma_palavra_que_veio_da_pesquisa_passa():
    candidatos = recomendacoes.candidatos_da_pesquisa([_resultado("Skye", "g1")])

    assert nomes_proprios_nao_verificados("Recomendo: Skye.", contexto_de_alteracao(), candidatos) == []


def test_resposta_com_um_nome_so_de_uma_palavra_e_reescrita_no_turno(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida("Recomendo: Skye.", "recomendacao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Onde beber?")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == RESPOSTA_SEM_NOMES


# ---------- M2: avisos e lacunas passam pela mesma checagem ----------


def test_avisos_e_informacoes_ausentes_do_modelo_nao_contornam_a_checagem(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida(
            "O Mercado abre cedo.",
            "pergunta",
            avisos=["Vale conhecer também o Bar Fulano.", "Confira o horário no local.", "Já adicionei isso ao roteiro."],
            informacoes_ausentes=["Qual dia você prefere?", "Você conhece o Clube Skye?"],
        )

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Me fale do dia.")

    assert resultado.avisos == ["Confira o horário no local."]
    assert resultado.informacoes_ausentes == ["Qual dia você prefere?"]
    assert "Fulano" not in json.dumps(resultado.model_dump(mode="json"), ensure_ascii=False)


# ---------- B4: afirma_execucao ----------


@pytest.mark.parametrize(
    "texto",
    ["Coloquei a balada no dia 1.", "Pronto, inseri o bar.", "Agendei o jantar.", "Marquei para as 20h.", "Já fiz isso.",
     "Está feito.", "A atividade foi agendada.", "Foi inserido no roteiro.", "Cancelei o passeio.", "Empurrei os horários."],
)
def test_afirmacoes_de_execucao_mais_completas(texto):
    assert afirma_execucao(texto) is True


@pytest.mark.parametrize(
    "texto",
    ["Posso colocar o bar se você quiser.", "Feito de madeira, o deck é bonito.", "Vou agendar quando você confirmar.", "Quer que eu marque?"],
)
def test_texto_sem_afirmacao_continua_livre(texto):
    assert afirma_execucao(texto) is False


# ---------- M6: o modo é explícito ----------


def test_fake_legado_sem_modo_explicito_e_erro():
    async def pedir(*_a, **_k):
        raise AssertionError

    with pytest.raises(ValueError, match="modo='legado'"):
        AssistenteServico(_fabrica(_Memoria()), _configuracao(), solicitar=pedir)
    assert AssistenteServico(_fabrica(_Memoria()), _configuracao(), solicitar=pedir, modo="legado")._legado is True
    with pytest.raises(ValueError):
        AssistenteServico(_fabrica(_Memoria()), _configuracao(), modo="qualquer")


def test_sem_nada_o_modo_e_o_das_ferramentas():
    assert AssistenteServico(_fabrica(_Memoria()), _configuracao())._legado is False


# ---------- B3: exceção inesperada de ferramenta ----------


def test_excecao_inesperada_da_ferramenta_vira_erro_para_o_modelo_e_o_turno_segue(monkeypatch):
    memoria = _cenario(monkeypatch)

    def estoura(*_a, **_k):
        raise RuntimeError("defeito interno com dado sensível")

    monkeypatch.setattr("app.ia.ferramentas.planejar_operacoes", estoura)

    async def roteiro(executar):
        resposta = json.loads(await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")))
        assert "Falha interna" in resposta["erro"] and "sensível" not in resposta["erro"]
        return _saida("Não consegui preparar. Qual atividade você quer remover?", "esclarecimento")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Tira o mercado.")

    assert resultado.geracao.status_geracao == "concluida" and resultado.mensagem_do_assistente is not None


# ---------- M4: prazo total do turno ----------


def _resposta_final(texto="Ok."):
    saida = SaidaDoTurno(intencao="pergunta", texto=texto)
    uso = SimpleNamespace(input_tokens=1, output_tokens=1, input_tokens_details=SimpleNamespace(cached_tokens=0))
    return SimpleNamespace(status="completed", model="m", output=[], output_parsed=saida, usage=uso)


def _resposta_com_ferramenta(i):
    uso = SimpleNamespace(input_tokens=1, output_tokens=1, input_tokens_details=SimpleNamespace(cached_tokens=0))
    chamada = SimpleNamespace(type="function_call", name=NOME_DETALHES, arguments='{"ref":"b1"}', call_id=f"c{i}")
    return SimpleNamespace(status="completed", model="m", output=[chamada], output_parsed=None, usage=uso)


class _Falso:
    def __init__(self, respostas):
        self.respostas, self.pedidos = list(respostas), []
        self.responses = self

    async def parse(self, **pedido):
        self.pedidos.append(pedido)
        return self.respostas.pop(0)

    async def close(self):
        return None


def test_prazo_total_esgotado_forca_a_rodada_final_sem_ferramenta(monkeypatch):
    esquecer_cliente()
    cliente = _Falso([_resposta_com_ferramenta(1), _resposta_final("Resposta final.")])
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)
    relogio = iter([0.0, 0.0, 200.0, 200.0, 200.0])  # a 2ª rodada começa depois dos 90 s

    async def executar(_n, _a):
        return "{}"

    uso = asyncio.run(
        solicitar_turno(
            _configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}],
            ferramentas=FERRAMENTAS, executar=executar, relogio=lambda: next(relogio),
        )
    )

    assert uso.rodadas == 2 and uso.saida.texto == "Resposta final."
    assert [p["tool_choice"] for p in cliente.pedidos] == ["auto", "none"]
    assert all(p["timeout"] >= 10.0 for p in cliente.pedidos)
    assert PRAZO_TOTAL_DO_TURNO == 90.0
    esquecer_cliente()


def test_teto_de_saida_por_rodada_e_razoavel():
    assert 2048 <= LIMITE_DE_SAIDA_DO_TURNO <= 8192


def test_prazo_esgotado_sem_plano_responde_honesto_e_nao_afirma_nada(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        raise PrazoDaOpenAIEsgotado()

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Quero baladas.")

    assert resultado.geracao.status_geracao == "falhou" and resultado.geracao.codigo_erro == "prazo_esgotado"
    # T14-50: nada é gravado na conversa; o texto honesto vem em `avisos`.
    assert resultado.mensagem_do_assistente is None and resultado.fala_descartada is True
    assert resultado.avisos[0] == TEXTO_DE_PRAZO_ESGOTADO
    assert "Nenhuma alteração foi feita" in TEXTO_DE_PRAZO_ESGOTADO and "alterei" not in TEXTO_DE_PRAZO_ESGOTADO.casefold()
    assert all(m.texto_da_mensagem not in ("Quero baladas.", TEXTO_DE_PRAZO_ESGOTADO) for m in memoria.mensagens)


def test_prazo_esgotado_depois_de_decidir_o_plano_ainda_entrega_o_cartao(monkeypatch):
    from app.repositorios.confirmacao import ConfirmacaoRepository

    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"))
        raise PrazoDaOpenAIEsgotado()

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Remova o Mercado.")

    assert resultado.geracao.status_geracao == "concluida"
    assert resultado.plano.pode_executar is True and resultado.chamada is None


# ---------- M3: caminho cru, reenvio de todos os itens ----------


class _Envelope:
    def __init__(self, corpo):
        self._corpo = corpo

    def json(self):
        return self._corpo


class _ClienteCru:
    """Imita `client.responses.with_raw_response.create(...)`, o caminho real de produção."""

    def __init__(self, corpos):
        self.corpos, self.pedidos = list(corpos), []
        self.responses = SimpleNamespace(with_raw_response=self)

    async def create(self, **pedido):
        self.pedidos.append(json.loads(json.dumps(pedido, default=str)))
        return _Envelope(self.corpos.pop(0))

    async def close(self):
        return None


_USO = {"input_tokens": 100, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 5}}
_RACIOCINIO = {"type": "reasoning", "id": "rs_1", "encrypted_content": "CIFRADO", "summary": []}
_CHAMADA = {
    "type": "function_call", "id": "fc_1", "call_id": "call_1", "status": "completed",
    "name": NOME_DETALHES, "arguments": '{"ref":"b1"}',
}


def test_envelope_cru_reenvia_raciocinio_e_chamada_com_id_antes_da_observacao(monkeypatch):
    esquecer_cliente()
    final = {
        "status": "completed", "model": "gpt-teste", "usage": _USO,
        "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({"intencao": "pergunta", "texto": "Ok.", "lugares": [], "informacoes_ausentes": [], "avisos": []})}]}],
    }
    cliente = _ClienteCru([{"status": "completed", "model": "gpt-teste", "usage": _USO, "output": [_RACIOCINIO, _CHAMADA]}, final])
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)
    vistas = []

    async def executar(nome, argumentos):
        vistas.append((nome, argumentos))
        return '{"ok":true}'

    uso = asyncio.run(
        solicitar_turno(
            _configuracao(), instrucoes="regras", entrada=[{"role": "user", "content": "dados"}],
            ferramentas=FERRAMENTAS, executar=executar,
        )
    )

    assert vistas == [(NOME_DETALHES, '{"ref":"b1"}')]
    assert uso.rodadas == 2 and uso.saida.texto == "Ok." and uso.modelo == "gpt-teste"
    assert (uso.texto_enviado, uso.texto_reusado, uso.texto_resposta) == (200, 10, 20)
    primeiro, segundo = cliente.pedidos
    assert primeiro["include"] == ["reasoning.encrypted_content"] and primeiro["store"] is False
    assert primeiro["tools"][0]["name"] == FERRAMENTAS[0]["name"] and primeiro["tool_choice"] == "auto"
    assert "text_format" not in primeiro and primeiro["text"]["format"]["type"] == "json_schema"
    assert segundo["input"][1:] == [_RACIOCINIO, _CHAMADA, {"type": "function_call_output", "call_id": "call_1", "output": '{"ok":true}'}]
    esquecer_cliente()


def test_raciocinio_cifrado_pode_ser_desligado_para_modelo_que_nao_raciocina(monkeypatch):
    esquecer_cliente()
    final = {"status": "completed", "model": "m", "usage": _USO, "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({"intencao": "pergunta", "texto": "Ok.", "lugares": [], "informacoes_ausentes": [], "avisos": []})}]}]}
    cliente = _ClienteCru([final])
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)

    async def executar(_n, _a):
        return "{}"

    asyncio.run(
        solicitar_turno(_configuracao(openai_raciocinio_cifrado=False), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar)
    )

    assert "include" not in cliente.pedidos[0]
    esquecer_cliente()


# ---------- A1: execução cria o lugar; corrida no id_google ----------


class _SessaoComSavepoint:
    def __init__(self):
        self.savepoints = 0

    def begin_nested(self):
        sessao = self

        class _Ponto:
            async def __aenter__(self):
                sessao.savepoints += 1

            async def __aexit__(self, tipo, *_a):
                return False

        return _Ponto()


def _operacao_com_lugar(tipo="adicionar_parada"):
    return OperacaoPlanejada(
        referencia="x", tipo=tipo, entidade="parada", id_do_dia=uuid.uuid4(), numero_do_dia=1, ordem_no_dia=1,
        nome_da_parada="Clube Verde", nome_novo="Clube Verde", cidade="Salvador", pais="Brasil",
        explicacao="Incluir.", valida=True,
        lugar_verificado=LugarVerificado(
            id_google="ChIJ-verde", nome_do_lugar="Clube Verde", endereco_completo="Rua 1", cidade="Salvador",
            pais="Brasil", latitude=Decimal("-12.97"), longitude=Decimal("-38.5"), categoria="Casa noturna",
        ),
    )


def _servico_de_execucao():
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

    return ExecucaoDeAlteracao(lambda: None, _configuracao())


def test_execucao_cria_o_lugar_com_savepoint_e_devolve_o_id(monkeypatch):
    criados = []

    async def achar(_self, _g):
        return None

    async def adicionar(_self, lugar: Lugar):
        lugar.id = uuid.uuid4()
        criados.append(lugar)
        return lugar

    monkeypatch.setattr(LugarRepository, "buscar_por_id_google", achar)
    monkeypatch.setattr(LugarRepository, "adicionar", adicionar)
    sessao = _SessaoComSavepoint()

    operacao = asyncio.run(_servico_de_execucao()._com_lugar_do_candidato(sessao, _operacao_com_lugar()))

    assert sessao.savepoints == 1 and len(criados) == 1
    assert operacao.id_do_lugar == criados[0].id and criados[0].id_google == "ChIJ-verde"
    assert criados[0].tipo_busca == "busca_de_texto_no_google" and criados[0].latitude == Decimal("-12.97")


def test_corrida_no_id_google_reaproveita_o_lugar_vencedor_sem_derrubar_a_execucao(monkeypatch):
    vencedor = Lugar(id=uuid.uuid4(), id_google="ChIJ-verde", nome_do_lugar="Clube Verde", tipo_busca="busca_de_texto_no_google")
    leituras = []

    async def achar(_self, _g):
        leituras.append(1)
        return None if len(leituras) == 1 else vencedor  # a 2ª leitura já vê o lugar da outra transação

    async def adicionar(_self, _lugar):
        raise IntegrityError("insert", {}, Exception("duplicate key value violates unique constraint"))

    monkeypatch.setattr(LugarRepository, "buscar_por_id_google", achar)
    monkeypatch.setattr(LugarRepository, "adicionar", adicionar)

    operacao = asyncio.run(_servico_de_execucao()._com_lugar_do_candidato(_SessaoComSavepoint(), _operacao_com_lugar()))

    assert operacao.id_do_lugar == vencedor.id and len(leituras) == 2


def test_se_o_lugar_some_depois_da_corrida_a_execucao_recusa_com_motivo_lugar(monkeypatch):
    async def achar(_self, _g):
        return None

    async def adicionar(_self, _lugar):
        raise IntegrityError("insert", {}, Exception("x"))

    monkeypatch.setattr(LugarRepository, "buscar_por_id_google", achar)
    monkeypatch.setattr(LugarRepository, "adicionar", adicionar)

    with pytest.raises(ExecucaoRecusada) as erro:
        asyncio.run(_servico_de_execucao()._com_lugar_do_candidato(_SessaoComSavepoint(), _operacao_com_lugar()))

    assert erro.value.motivo == "lugar"


def test_operacao_sem_candidato_ou_de_outro_tipo_nao_toca_o_catalogo(monkeypatch):
    def proibido(*_a, **_k):
        raise AssertionError("catálogo")

    monkeypatch.setattr(LugarRepository, "buscar_por_id_google", proibido)
    sem = _operacao_com_lugar().model_copy(update={"lugar_verificado": None})
    remover = _operacao_com_lugar("remover_atividade")

    assert asyncio.run(_servico_de_execucao()._com_lugar_do_candidato(object(), sem)) is sem
    assert asyncio.run(_servico_de_execucao()._com_lugar_do_candidato(object(), remover)) is remover


def test_lugar_verificado_nao_sai_na_api_mas_sobrevive_ao_json_do_plano():
    from app.servicos.confirmacao_de_alteracao import operacao_para_json

    operacao = _operacao_com_lugar()

    assert "lugar_verificado" not in operacao.model_dump(mode="json")
    assert operacao_para_json(operacao)["lugar_verificado"]["id_google"] == "ChIJ-verde"
    voltou = OperacaoPlanejada.model_validate({**operacao_para_json(operacao), "valida": True})
    assert voltou.lugar_verificado.id_google == "ChIJ-verde"


# ---------- baixo: troca de parada sem lugar por um lugar verificado ----------


def test_trocar_parada_livre_por_lugar_verificado_preserva_o_lugar():
    dia = uuid.uuid4()
    parada = ParadaAlvo(
        id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=1, nome_da_parada="Tempo livre", cidade="Salvador", pais="Brasil",
        id_lugar=None, hora_de_inicio=None, hora_de_fim=None, tipo_da_parada="livre",
    )
    lugar = uuid.uuid4()
    operacao = OperacaoPlanejada(
        referencia="s", tipo="substituir_lugar", entidade="parada", id_do_dia=dia, id_da_parada=parada.id,
        id_do_lugar=lugar, nome_novo="Clube Verde", cidade="Salvador", pais="Brasil", explicacao="Trocar.", valida=True,
    )
    sem_lugar = operacao.model_copy(update={"id_do_lugar": None})
    dias = [DiaAlvo(id=dia, numero_do_dia=1, data_dia=__import__("datetime").date(2026, 12, 1), paradas=[parada])]

    com = aplicar(operacao, dias).dias[0].paradas[0]
    sem = aplicar(sem_lugar, dias).dias[0].paradas[0]

    assert com.id_lugar == lugar and com.tipo_da_parada is None  # o place_id não se perde
    assert sem.id_lugar is None and sem.tipo_da_parada == "livre"  # sem lugar verificado, o comportamento de sempre
