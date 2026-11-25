"""B4.2 (D-7): busca do Places sem resultado devolve `{}`; zero resultado não é falha do mapa."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.servicos import recomendacoes
from app.ia.ferramentas import NOME_PESQUISAR, NOME_PROPOR, ExecutorDeFerramentas
from app.ia.prompts.saida import LugarEscolhido
from app.ia.turno import AVISO_SEM_RESULTADO, RESPOSTA_SEM_NOMES, RESPOSTA_SEM_RESULTADO
from app.ia.verificacao import nomes_citados_pela_pessoa, nomes_proprios_nao_verificados
from app.mapas.erros import RespostaDoGoogleMapsInesperada
from app.mapas.pesquisa import ler_busca, pesquisar_no_google
from app.esquemas.pesquisa_lugar import PedidoDePesquisa
from app.servicos.pesquisa_lugar import PesquisaLugarServico
from tests.test_assistente_b1 import _com_coordenadas
from tests.test_assistente_b2 import _balada, _cenario, _item, _Modelo, _pesquisa, _plano_de, _saida, _servico
from tests.test_ia_alteracao import _contexto as contexto_de_alteracao
from tests.test_ia_assistente import _configuracao, _contexto_com_proposta, _falar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


# ---------- o leitor ----------


def test_corpo_vazio_do_google_e_zero_resultado_e_nao_erro():
    assert ler_busca({}) == []  # o corpo real de uma busca sem resultado
    assert ler_busca({"places": None}) == []
    assert ler_busca({"places": []}) == []
    assert ler_busca({"outra": "coisa"}) == []


@pytest.mark.parametrize("corpo", [[], "texto", None, 3, [{"id": "x"}], {"places": "x"}, {"places": {}}, {"places": 7}])
def test_formato_realmente_invalido_continua_sendo_erro(corpo):
    with pytest.raises(RespostaDoGoogleMapsInesperada):
        ler_busca(corpo)


class _RespostaHttp:
    status_code = 200

    def __init__(self, corpo):
        self._corpo = corpo

    def json(self):
        return self._corpo

    def raise_for_status(self):
        return None


def _com_google_que_responde(monkeypatch, corpo):
    pedidos = []

    class _Cliente:
        async def post(self, url, headers=None, json=None):
            pedidos.append(json)
            return _RespostaHttp(corpo)

    monkeypatch.setattr("app.mapas.pesquisa.obter_cliente", lambda _c: _Cliente())
    return pedidos


@pytest.mark.parametrize("para", [{}, {"para_assistente": True}, {"para_identificacao": True}])
def test_busca_sem_resultado_devolve_lista_vazia_em_todas_as_mascaras(monkeypatch, para):
    _com_google_que_responde(monkeypatch, {})

    resultados = asyncio.run(pesquisar_no_google(_configuracao(), PedidoDePesquisa(texto="Museu do Azulejo", destino="Lisboa"), **para))

    assert resultados == []


def test_pesquisa_de_lugar_da_api_responde_lista_vazia_e_nao_502(monkeypatch):
    _com_google_que_responde(monkeypatch, {})
    servico = PesquisaLugarServico(AsyncMock())
    servico._lugares = AsyncMock()
    servico._lugares.ids_google_existentes.return_value = set()

    resultados = asyncio.run(servico.pesquisar(_configuracao(), PedidoDePesquisa(texto="zzzxxy", destino="Lisboa")))

    assert resultados == []


# ---------- o assistente ----------


def _executor(pesquisar, contexto=None):
    return ExecutorDeFerramentas(configuracao=_configuracao(), contexto=contexto or _contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=pesquisar)


def _roda(executor, **args):
    return json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, _pesquisa(**args))))


def test_zero_resultado_nao_e_falha_e_manda_dizer_que_nao_encontrou():
    async def pesquisar(_c, _p):
        return []

    executor = _executor(pesquisar)

    resposta = _roda(executor, texto="Museu do Azulejo", cidade="Salvador")

    assert resposta["candidatos"] == [] and "erro" not in resposta
    assert "NÃO é falha do mapa" in resposta["instrucao"] and "não encontrou" in resposta["instrucao"]
    assert executor.sem_resultado is True and executor.pesquisas == 1


def test_zero_resultado_por_proximidade_tenta_a_cidade_uma_vez_e_avisa():
    pedidos = []

    async def pesquisar(_c, pedido):
        pedidos.append(pedido)
        return [] if pedido.latitude is not None else [_balada("Casa Azul", "g1")]

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))

    resposta = _roda(executor, categoria="bar", numero_do_dia=1)

    assert [p.latitude is not None for p in pedidos] == [True, False]
    assert resposta["candidatos"][0]["nome"] == "Casa Azul" and "cidade inteira" in resposta["aviso"]
    assert "Não achei nada perto do ponto pedido; os lugares listados são da cidade inteira." in executor.avisos_do_servidor
    assert executor.pesquisas == 2 and executor.sem_resultado is False


def test_zero_resultado_na_proximidade_e_na_cidade_e_sem_resultado_sem_falha():
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        return []

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))

    resposta = _roda(executor, categoria="museu", numero_do_dia=1)

    assert len(chamadas) == 2 and resposta["candidatos"] == [] and "erro" not in resposta and executor.sem_resultado is True


def test_zero_resultado_sem_orcamento_de_buscas_nao_repete():
    chamadas = []

    async def pesquisar(_c, pedido):
        chamadas.append(pedido)
        return []

    executor = _executor(pesquisar, _com_coordenadas(_contexto_com_proposta(), 1, "Salvador", [("-12.97", "-38.50")]))
    executor.pesquisas = 1

    _roda(executor, categoria="bar", numero_do_dia=1)

    assert len(chamadas) == 1 and executor.pesquisas == 2


def test_formato_invalido_do_google_continua_falha_do_mapa_e_nao_zero_resultado():
    async def pesquisar(_c, _p):
        return ler_busca({"places": "formato quebrado"})

    executor = _executor(pesquisar)

    resposta = _roda(executor, categoria="bar")

    assert "A consulta ao mapa falhou" in resposta["erro"] and executor.sem_resultado is False


# ---------- B27: o lugar nomeado não existe no mapa ----------


def test_b27_museu_nao_encontrado_diz_que_nao_encontrou_com_o_nome_da_pessoa_e_pergunta(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        r1 = json.loads(await executar(NOME_PROPOR, _plano_de(
            _item(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Museu do Azulejo", lugar_ref="b1", hora_de_inicio="09:00", hora_de_fim="10:30"))))
        assert r1["codigo"] == "lugar_desconhecido"
        r2 = json.loads(await executar(NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador")))
        assert r2["candidatos"] == [] and "erro" not in r2
        return _saida("Não encontrei o Museu do Azulejo no mapa. Quer tentar outro nome ou me dizer a cidade?", "esclarecimento")

    async def nada(_c, _p):
        return ler_busca({})  # o corpo real

    from app.ia.assistente import AssistenteServico

    servico = AssistenteServico(_fabrica_de(memoria), _configuracao(), turno=_Modelo(roteiro), pesquisar=nada)

    resultado = _falar(servico, "inclui o Museu do Azulejo no dia 2 de manhã")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert fala == "Não encontrei o Museu do Azulejo no mapa. Quer tentar outro nome ou me dizer a cidade?"
    assert RESPOSTA_SEM_NOMES not in fala and "falhou" not in fala and resultado.plano.pode_executar is False
    assert AVISO_SEM_RESULTADO in resultado.avisos


def test_se_o_modelo_nao_disser_que_nao_encontrou_o_servidor_diz(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))
        return _saida("Posso seguir com o dia 2 quando você quiser.", "esclarecimento")

    async def nada(_c, _p):
        return []

    from app.ia.assistente import AssistenteServico

    servico = AssistenteServico(_fabrica_de(memoria), _configuracao(), turno=_Modelo(roteiro), pesquisar=nada)

    resultado = _falar(servico, "inclui o Museu do Azulejo no dia 2")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert fala == f"Posso seguir com o dia 2 quando você quiser. {RESPOSTA_SEM_RESULTADO}"
    assert "outro nome ou grafia, outra categoria ou outra região" in fala


def _fabrica_de(memoria):
    from tests.test_ia_assistente import _fabrica

    return _fabrica(memoria)


# ---------- repetir o nome que a pessoa escreveu ----------


def test_nomes_que_a_pessoa_escreveu_podem_ser_repetidos_mas_so_eles():
    contexto = contexto_de_alteracao()
    mensagem = "inclui o Museu do Azulejo no dia 2"

    assert nomes_citados_pela_pessoa(mensagem) == {("museu", "do", "azulejo")}
    assert nomes_proprios_nao_verificados("Não encontrei o Museu do Azulejo no mapa.", contexto, (), mensagem) == []
    # Outro nome, que a pessoa não escreveu, continua barrado.
    assert nomes_proprios_nao_verificados("Que tal o Bar Salvador Noite?", contexto, (), mensagem) == ["Bar Salvador Noite"]
    # Sem a mensagem (ex.: o nome só estava num turno anterior), o nome não é conhecido.
    assert nomes_proprios_nao_verificados("Não encontrei o Museu do Azulejo no mapa.", contexto, (), "e agora?") == ["Museu do Azulejo"]


def test_repetir_o_nome_da_pessoa_nao_abre_brecha_para_estabelecimento_inventado():
    contexto = contexto_de_alteracao()

    # Um nome novo junto do que a pessoa escreveu continua barrado.
    assert nomes_proprios_nao_verificados("Não encontrei o Skye. Que tal o Clube Zé?", contexto, (), "quero ir ao Skye") == ["Clube Zé"]
