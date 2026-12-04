"""Etapa B2: turno único com function tools validadas pelo backend.

Modelo, Google e banco são falsos. Os testes de cenário cobrem o que antes era garantido por regex
(horário inequívoco, cancelar pendente, chips) e as invariantes de segurança: confirmação só por botão,
"sim" não executa, a IA não grava nem escolhe id, nada de afirmar alteração não persistida.
"""

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest

from app.servicos import recomendacoes
from app.ia.assistente import AssistenteServico, TEXTO_DE_ALTERACAO_PREPARADA, texto_de_alteracao_preparada
from app.ia.cliente import (
    LIMITE_DE_SAIDA_DO_TURNO,
    MAXIMO_DE_RODADAS_DO_TURNO,
    UsoDoTurno,
    esquecer_cliente,
    solicitar_turno,
)
from app.ia.erros import OpenAIIndisponivel, RespostaDaOpenAIInesperada
from app.ia.ferramentas import (
    FERRAMENTAS,
    MAXIMO_DE_FERRAMENTAS_POR_TURNO,
    MAXIMO_DE_PESQUISAS_POR_TURNO,
    NOME_DETALHES,
    NOME_PESQUISAR,
    NOME_PROPOR,
    ExecutorDeFerramentas,
)
from app.ia.prompts.saida import LugarEscolhido, SaidaDoTurno
from app.ia.turno import (
    RESPOSTA_SEM_ALTERACAO,
    LugarExibido,
    afirma_execucao,
    linhas_do_lugar,
)
from app.ia.verificacao import (
    AVISO_NOMES_NAO_VERIFICADOS,
    RESPOSTA_SEM_NOMES,
    nomes_proprios_nao_verificados,
)
from app.mapas.pesquisa import _MASCARA_DO_ASSISTENTE, pesquisar_no_google
from app.modelos.confirmacao import Confirmacao
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.lugar import LugarRepository
from app.servicos.confirmacao_de_alteracao import gravar_plano
from tests.test_assistente_b1 import _resultado
from tests.test_ia_assistente import (
    _CONTA,
    _VIAGEM,
    _Memoria,
    _configuracao,
    _contexto_com_proposta,
    _conversa_pronta,
    _fabrica,
    _falar,
    _ligar,
    _proibir_roteiro,
)


@pytest.fixture(autouse=True)
def _sem_lista_guardada():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


# ---------- apoio ----------


def _saida(texto="Ok.", intencao="pergunta", lugares=(), **campos) -> SaidaDoTurno:
    return SaidaDoTurno(intencao=intencao, texto=texto, lugares=list(lugares), **campos)


def _uso(saida: SaidaDoTurno) -> UsoDoTurno:
    return UsoDoTurno(
        modelo="modelo-de-teste", saida=saida, texto_enviado=1000, texto_reusado=100,
        texto_resposta=200, rodadas=2, ferramentas=(),
    )


class _Modelo:
    """Modelo falso: um roteiro (`async def roteiro(executar) -> SaidaDoTurno`) que chama as ferramentas."""

    def __init__(self, roteiro) -> None:
        self.roteiro = roteiro
        self.chamadas: list[dict[str, object]] = []
        self.observacoes: list[dict] = []

    async def __call__(self, _configuracao, *, instrucoes, entrada, ferramentas, executar):
        self.chamadas.append({"instrucoes": instrucoes, "entrada": entrada, "ferramentas": ferramentas})

        async def registrando(nome, argumentos):
            observacao = await executar(nome, argumentos)
            self.observacoes.append(json.loads(observacao))
            return observacao

        return _uso(await self.roteiro(registrando))


def _pesquisador(resultados, vistos=None):
    async def pesquisar(_configuracao, pedido):
        if vistos is not None:
            vistos.append(pedido)
        return resultados

    return pesquisar


def _servico(memoria, modelo, resultados=(), vistos=None, **extra) -> AssistenteServico:
    return AssistenteServico(
        _fabrica(memoria),
        _configuracao(),
        turno=modelo,
        pesquisar=_pesquisador(list(resultados), vistos),
        **extra,
    )


def _balada(nome, id_google, **campos):
    dados = {
        "avaliacao": 4.6,
        "quantidade_de_avaliacoes": 1234,
        "faixa_de_preco": "PRICE_LEVEL_MODERATE",
        "horarios": ["segunda-feira: 22:00–05:00", "terça-feira: Fechado"],
    }
    dados.update(campos)
    return _resultado(nome, id_google, **dados)


def _args(**campos) -> str:
    return json.dumps(campos)


ITEM_VAZIO = {
    "operacao": "remover_atividade", "numero_do_dia": 1, "numero_do_dia_destino": None,
    "ordem_no_dia": None, "nome_da_parada": None, "nome_novo": None, "cidade": None, "pais": None,
    "hora_de_inicio": None, "hora_de_fim": None, "nova_ordem": None, "lugar_ref": None,
    "hora_de_chegada": None, "hora_de_saida": None, "margem_minutos": None, "minutos": None, "nivel": None,
    "maximo_por_dia": None, "nomes_a_remover": None, "lugares_refs": None, "duracao_minutos": None,
    "se_nao_couber": None,
}


def _item(**campos) -> dict:
    return {**ITEM_VAZIO, **campos}


def _proposta(**campos) -> str:
    return json.dumps({"operacoes": [_item(**campos)]})


def _plano_de(*itens: dict) -> str:
    return json.dumps({"operacoes": list(itens)})


def _pesquisa(**campos) -> str:
    base = {"categoria": None, "texto": None, "cidade": None, "numero_do_dia": None, "ordem_no_dia": None}
    base.update(campos)
    return json.dumps(base)


def _cenario(monkeypatch, contexto=None):
    memoria = _Memoria()
    _conversa_pronta(memoria, 1)
    _ligar(monkeypatch, memoria, contexto or _contexto_com_proposta())
    return memoria


# ---------- cenário: recomendação (o caso "baladas") ----------


def test_pedido_de_baladas_vira_pesquisa_e_recomendacao_com_dados_do_mapa(monkeypatch):
    memoria = _cenario(monkeypatch)
    vistos = []

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida(
            "Separei duas opções para a noite.",
            "recomendacao",
            [
                LugarEscolhido(ref="b1", motivo="Casa noturna bem avaliada", mostrar_horarios=True),
                LugarEscolhido(ref="b2", motivo="Mais tranquila"),
            ],
        )

    modelo = _Modelo(roteiro)
    resultados = [_balada("Casa Azul", "ChIJ-azul"), _balada("Clube Verde", "ChIJ-verde", avaliacao=None)]
    resultado = _falar(
        _servico(memoria, modelo, resultados, vistos),
        "Gostaria de curtir a noite em baladas que você pode me recomendar e dizer o horário de funcionamento.",  # B8/R-6: o horário só sai se foi pedido
    )

    assert vistos[0].categoria == "balada" and vistos[0].destino == "Salvador"
    assert resultado.intencao == "recomendacao"
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert texto.startswith("Separei duas opções para a noite.")
    assert "1. Casa Azul (Casa noturna) — Rua do Casa Azul, 10" in texto
    assert "nota 4,6 (1234 avaliações) · preço moderado ($$)" in texto
    assert "Horário de funcionamento: segunda-feira: 22:00–05:00; terça-feira: Fechado" in texto
    assert "2. Clube Verde" in texto
    segundo = texto.split("2. Clube Verde")[1]
    assert "nota" not in segundo  # nada inferido: o Google não trouxe nota (T18: o horário agora aparece por padrão, quando o Google trouxe)
    assert [lugar.numero for lugar in resultado.lugares] == [1, 2]
    assert resultado.lugares[0].avaliacao == 4.6 and resultado.lugares[0].faixa_de_preco == "moderado ($$)"
    assert resultado.lugares[0].horarios == ["segunda-feira: 22:00–05:00", "terça-feira: Fechado"]
    assert resultado.lugares[1].avaliacao is None  # T18: o horário aparece por padrão quando o Google trouxe (não é mais condicionado ao pedido)
    assert "ChIJ" not in __import__("re").sub(
        r"query_place_id=ChIJ[^\"&]*", "", json.dumps(resultado.model_dump(mode="json"), ensure_ascii=False)
    )  # o Place ID só vai no link do mapa montado pelo servidor
    assert resultado.sugestoes == [] and resultado.plano.pode_executar is False
    assert [item.id_google for item in recomendacoes.recentes(_VIAGEM, _CONTA)] == ["ChIJ-azul", "ChIJ-verde"]


def test_a_observacao_da_ferramenta_traz_dados_da_api_e_nunca_o_place_id(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))
        return _saida("Nenhuma opção.")

    modelo = _Modelo(roteiro)
    _falar(_servico(memoria, modelo, [_balada("Casa Azul", "ChIJ-azul")]), "Quero um bar.")

    candidato = modelo.observacoes[0]["candidatos"][0]
    assert candidato == {
        "ref": "b1", "nome": "Casa Azul", "categoria": "Casa noturna", "endereco": "Rua do Casa Azul, 10",
        "avaliacao": 4.6, "quantidade_de_avaliacoes": 1234, "faixa_de_preco": "moderado ($$)", "tem_horario": True,
    }
    assert "ChIJ" not in json.dumps(modelo.chamadas) and "ChIJ" not in json.dumps(modelo.observacoes)


def test_o_modelo_recebe_as_tres_ferramentas_e_as_regras_do_turno(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida()

    modelo = _Modelo(roteiro)
    _falar(_servico(memoria, modelo), "Oi")

    nomes = [item["name"] for item in modelo.chamadas[0]["ferramentas"]]
    assert nomes == [NOME_PESQUISAR, NOME_DETALHES, NOME_PROPOR]
    assert all(item["strict"] is True and item["parameters"]["additionalProperties"] is False for item in FERRAMENTAS)
    instrucoes = modelo.chamadas[0]["instrucoes"]
    for trecho in ("intencao", "informacao_nova", "lugar_ref", "Nunca escreva nome de estabelecimento", "botão"):
        assert trecho in instrucoes


# ---------- cenário: "o segundo", place_id no catálogo (M2) ----------


def _proibir_catalogo(monkeypatch):
    """Preparar o cartão não pode tocar o catálogo `lugares`: qualquer acesso falha o teste."""

    def proibido(*_a, **_k):
        raise AssertionError("o catálogo não pode ser tocado antes do botão")

    for nome in ("adicionar", "atualizar", "buscar_por_id_google", "excluir"):
        monkeypatch.setattr(LugarRepository, nome, proibido)


def test_adicione_o_segundo_resolve_pelo_numero_e_guarda_o_candidato_no_plano_sem_tocar_o_catalogo(monkeypatch):
    memoria = _cenario(monkeypatch)
    resultados = [_balada("Casa Azul", "ChIJ-azul"), _balada("Clube Verde", "ChIJ-verde")]

    async def primeiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Duas opções.", "recomendacao", [LugarEscolhido(ref="b1"), LugarEscolhido(ref="b2")])

    _falar(_servico(memoria, _Modelo(primeiro), resultados), "Baladas?")

    capturados: dict[str, object] = {}

    async def nova_confirmacao(_self, linha: Confirmacao):
        linha.id = uuid.uuid4()
        capturados["linha"] = linha
        return linha

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", nova_confirmacao)
    _proibir_catalogo(monkeypatch)

    async def segundo(executar):
        await executar(
            NOME_PROPOR,
            _proposta(
                operacao="adicionar_parada", numero_do_dia=1, hora_de_inicio="20:00", hora_de_fim="22:00",
                lugar_ref="r2", nome_da_parada="qualquer coisa que o modelo escreva",
            ),
        )
        return _saida("Feito! Já está no roteiro.", "alteracao")

    modelo = _Modelo(segundo)
    resultado = _falar(_servico(memoria, modelo), "Adicione a opção 2 no dia 1, das 20h às 22h.")

    linha = capturados["linha"]
    assert linha.tipo == "plano_composto" and len(linha.operacoes) == 1  # candidato => forma de `operacoes`
    guardado = linha.operacoes[0]["lugar_verificado"]
    assert guardado["id_google"] == "ChIJ-verde" and guardado["nome_do_lugar"] == "Clube Verde"
    assert guardado["latitude"] is not None and guardado["categoria"] == "Casa noturna"
    assert linha.operacoes[0]["nome_da_parada"] == "Clube Verde"  # nome do mapa, não o que o modelo escreveu
    assert linha.id_do_lugar is None and linha.operacoes[0]["id_do_lugar"] is None  # ainda não existe no catálogo
    assert resultado.plano.pode_executar is True and resultado.intencao == "alteracao"
    # O place_id nunca vai ao cliente.
    assert "ChIJ" not in json.dumps(resultado.model_dump(mode="json"), ensure_ascii=False)
    assert "lugar_verificado" not in json.dumps(resultado.model_dump(mode="json"))
    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert fala == texto_de_alteracao_preparada(resultado.plano.resumo)
    assert "Feito" not in fala and "Já está" not in fala
    assert "só entra no catálogo quando você confirmar" in " ".join(resultado.plano.avisos)
    # Tarefa 11 / A4: a nota técnica do catálogo saiu de `impactos` (o cartão não a mostra) e foi para `detalhes`.
    assert "só é cadastrado no catálogo quando você confirmar" in " ".join(resultado.plano.detalhes)
    assert "catálogo" not in " ".join(resultado.plano.impactos)
    assert "Um lugar novo não é criado" not in " ".join(resultado.plano.impactos)
    assert modelo.observacoes[0]["preparada"] is True


def test_lugar_ja_no_catalogo_tambem_nao_e_lido_nem_alterado_ao_preparar(monkeypatch):
    memoria = _cenario(monkeypatch)
    _proibir_catalogo(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        await executar(NOME_PROPOR, _proposta(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="20:00", hora_de_fim="21:00"))
        return _saida()

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Clube Verde", "ChIJ-verde")]), "Inclua o Clube Verde.")

    assert resultado.plano.pode_executar is True and resultado.plano.operacoes[0].id_do_lugar is None


def test_gravar_plano_nunca_toca_o_catalogo_e_remover_nao_leva_lugar(monkeypatch):
    from tests.test_ia_alteracao import _contexto as contexto_de_alteracao
    from app.ia.alteracao import planejar_alteracao
    from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao

    contexto = contexto_de_alteracao()
    gravadas = []

    async def linha(_self, item):
        gravadas.append(item)
        return item

    async def cancelar(_self, *_a):
        return 0

    _proibir_catalogo(monkeypatch)
    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)
    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)
    remover = planejar_alteracao(
        contexto,
        SaidaDeAlteracao(texto="x", operacao="remover_atividade", parametros=ParametrosDeAlteracao(numero_do_dia=1, nome_da_parada="Mercado")),
    )
    candidato = recomendacoes.candidatos_da_pesquisa([_balada("Clube Verde", "g")])[0]

    asyncio.run(gravar_plano(SimpleNamespace(), _CONTA, _VIAGEM, None, contexto, remover, candidato=candidato))

    # remover não leva lugar: o candidato é ignorado e a linha segue a forma de uma operação.
    assert gravadas[0].operacoes is None and gravadas[0].tipo == "remover_atividade"


# ---------- cenário: esclarecimento e reparo ----------


def test_pedido_incompleto_volta_como_pergunta_objetiva_e_nao_como_frase_fixa(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Cinema"))
        return _saida("Removi o cinema!", "alteracao")

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo), "Tira o cinema do dia 1.")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "Qual destas você quer dizer?" in texto and "Mercado" in texto and "Farol" in texto
    assert "Removi" not in texto
    assert resultado.intencao == "esclarecimento"
    assert resultado.plano.pergunta and resultado.plano.opcoes and resultado.plano.pode_executar is False
    assert modelo.observacoes[0]["preparada"] is False and modelo.observacoes[0]["codigo"] == "parada_inexistente"


def test_o_modelo_repara_o_pedido_com_o_resultado_da_validacao(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=9, nome_da_parada="Mercado"))
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"))
        return _saida()

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo), "Remova o Mercado.")

    assert [item["preparada"] for item in modelo.observacoes] == [False, True]
    assert resultado.plano.pode_executar is True and resultado.plano.operacoes[0].tipo == "remover_atividade"


def test_so_uma_alteracao_por_turno(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"))
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Farol"))
        return _saida()

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo), "Remova os dois.")

    assert "uma por vez" in modelo.observacoes[1]["erro"]
    assert resultado.plano.operacoes[0].nome_da_parada == "Mercado"


@pytest.mark.parametrize(
    ("pedido", "esperado"),
    [
        (dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mercado", hora_de_inicio="15:00", hora_de_fim="16:00"), "alterar_horarios"),
        (dict(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Farol"), "remover_atividade"),
        (dict(operacao="transferir_entre_dias", numero_do_dia=1, numero_do_dia_destino=2, nome_da_parada="Farol"), "transferir_entre_dias"),
    ],
)
def test_pedidos_informais_viram_cartao_pelo_planejador_sem_regex(monkeypatch, pedido, esperado):
    """Cobre o que o desvio por regex garantia: mudar horário, remover, mover, reordenar viram cartão."""

    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(**pedido))
        return _saida("ok")

    # Tarefa 11 / D2: o pedido vago ("ajusta isso") não licencia tirar o Farol nem mexer no dia 2. A mensagem agora
    # cita o dia 1 e as atividades: remover o Farol, mover o Farol para o dia 2.
    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Muda o Mercado para as 15h, tira o Farol ou passa o Farol do dia 1 para o dia 2")

    assert resultado.plano.pode_executar is True and resultado.plano.operacoes[0].tipo == esperado
    assert resultado.mensagem_do_assistente.texto_da_mensagem.startswith(TEXTO_DE_ALTERACAO_PREPARADA)


def test_reordenar_contra_os_horarios_atuais_vira_troca_de_faixas_e_cartao(monkeypatch):
    """Tarefa 11 / B8 (R-2): antes voltava como pergunta ("Quer informar os novos horários?"), e na rodada real o
    pedido de reorganizar nunca executava. Agora o servidor troca as faixas (cada atividade mantém a duração) e
    prepara o cartão, sem pedir dado desnecessário."""

    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="reorganizar_sequencia", numero_do_dia=1, nova_ordem=[2, 1]))
        return _saida("Invertido!", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Inverta o dia 1.")

    assert resultado.plano.pode_executar is True and resultado.intencao == "alteracao"
    assert {o.tipo for o in resultado.plano.operacoes} == {"alterar_horarios"}
    assert "Quer informar os novos horários" not in resultado.mensagem_do_assistente.texto_da_mensagem


def test_atividade_que_cruza_a_meia_noite_pergunta_e_nao_derruba_o_turno(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(
            NOME_PROPOR,
            _proposta(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mercado", hora_de_inicio="23:00", hora_de_fim="03:00"),
        )
        return _saida()

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Mercado das 23h às 3h")

    assert resultado.geracao.status_geracao == "concluida"
    assert "meia-noite" in resultado.mensagem_do_assistente.texto_da_mensagem


# ---------- invariantes de segurança ----------


def test_sim_digitado_sem_cartao_e_conversa_e_nunca_executa_nem_cria_cartao(monkeypatch):
    """Tarefa 16 (C2): sem cartão aguardando, "sim" vai ao modelo com o histórico (aceite de uma oferta); nada é executado."""

    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida("Certo.", "pergunta")

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo), "sim")

    assert len(modelo.chamadas) == 1
    assert resultado.plano.pode_executar is False and resultado.plano.executada is False
    assert resultado.mensagem_do_assistente is not None


def test_ia_nunca_grava_roteiro_e_a_confirmacao_e_o_botao(monkeypatch):
    memoria = _cenario(monkeypatch)
    _proibir_roteiro(monkeypatch)  # Parada/Proposta/Dia/Trajeto/Lugar: adicionar e atualizar levantam erro
    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", lambda self, item: _devolver(item))

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"))
        return _saida("Pronto, removi o Mercado.", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Remova o Mercado do dia 1.")

    assert resultado.plano.executada is False and resultado.plano.pode_executar is True
    assert "Pronto" not in resultado.mensagem_do_assistente.texto_da_mensagem


async def _devolver(item):
    item.id = uuid.uuid4()
    return item


def test_nada_de_afirmar_alteracao_que_nao_foi_preparada(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida("Pronto, adicionei a balada ao seu roteiro.", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Coloque uma balada no dia 1.")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert texto == RESPOSTA_SEM_ALTERACAO
    assert resultado.plano.pode_executar is False and resultado.plano.executada is False
    assert resultado.intencao == "esclarecimento"
    assert any("Nenhuma alteração foi preparada" in aviso for aviso in resultado.avisos)


@pytest.mark.parametrize(
    "texto",
    [
        "Adicionei a atividade.", "Já removi o jantar.", "Troquei o restaurante.", "O horário foi alterado.",
        "A atividade foi adicionada ao seu roteiro.", "Agora está no roteiro.", "Atualizei o dia 2.",
        "Incluí o passeio.", "Salvei a mudança.",
    ],
)
def test_afirmacoes_de_execucao_sao_detectadas(texto):
    assert afirma_execucao(texto) is True


@pytest.mark.parametrize(
    "texto",
    [
        "Posso adicionar a atividade se você quiser.", "O Mercado fica aberto pela manhã.",
        "Você pode alterar o horário depois.", "Vou preparar a inclusão.", "Posso preparar a alteração.",
    ],
)
def test_texto_comum_nao_e_tomado_por_afirmacao(texto):
    assert afirma_execucao(texto) is False


def test_pendente_e_cancelada_quando_ha_novo_pedido_de_alteracao_mesmo_recusado(monkeypatch):
    memoria = _cenario(monkeypatch)
    cancelamentos = []

    async def cancelar(_self, viagem, conta, _agora):
        cancelamentos.append((viagem, conta))
        return 1

    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)

    async def recusado(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Cinema"))
        return _saida()

    async def pergunta(_executar):
        return _saida("O Mercado abre cedo.")

    _falar(_servico(memoria, _Modelo(recusado)), "Tira o cinema.")
    assert cancelamentos == [(_VIAGEM, _CONTA)]
    _falar(_servico(memoria, _Modelo(pergunta)), "O que é o Mercado?")
    assert cancelamentos == [(_VIAGEM, _CONTA)]  # pergunta não cancela


def test_o_modelo_nunca_recebe_nem_escolhe_id_do_banco(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        resposta = await executar(NOME_PROPOR, json.dumps({**json.loads(_proposta()), "id_da_parada": str(uuid.uuid4())}))
        assert "inválidos" in json.loads(resposta)["erro"]  # campo extra é recusado
        return _saida()

    modelo = _Modelo(roteiro)
    _falar(_servico(memoria, modelo), "Oi")

    assert "id_da_parada" not in json.dumps([propriedade for item in FERRAMENTAS for propriedade in item["parameters"]["properties"]])
    contexto = modelo.chamadas[0]["entrada"][0]["content"]
    assert '"id"' not in contexto and "id_" not in contexto.replace("id_da", "")


# ---------- A1/A2 da revisão: texto livre ----------


@pytest.mark.parametrize(
    "texto",
    [
        "Recomendo o Bar Salvador Noite.",  # A1: nome inventado que contém a cidade
        "Experimente o Pelourinho Club, é ótimo.",  # A1: bairro + palavra
        "Vá ao Clube Zé hoje.",  # A2: nome sem declaração nenhuma
        "Uma boa opção é o Mercado Velho Bar.",
        "Que tal a Casa da Cerveja?",
    ],
)
def test_texto_com_nome_proprio_desconhecido_e_reescrito_sem_nomes(monkeypatch, texto):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida(texto, "recomendacao")  # nada declarado: o modelo "esqueceu"

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Onde posso beber?")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert fala == RESPOSTA_SEM_NOMES
    assert AVISO_NOMES_NAO_VERIFICADOS in resultado.avisos
    assert resultado.intencao == "pergunta"  # prometeu recomendação e não trouxe lugar verificado


@pytest.mark.parametrize(
    "texto",
    [
        "O Mercado e o Farol ficam no dia 1.",
        "Em Salvador o clima é quente.",
        "Claro! No Dia 2 você vai à Praia.",
        "Você tem uma noite livre no domingo.",
    ],
)
def test_texto_que_so_cita_o_roteiro_e_a_viagem_passa(monkeypatch, texto):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida(texto)

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Me explica o dia.")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == texto
    assert AVISO_NOMES_NAO_VERIFICADOS not in resultado.avisos


def test_texto_pode_citar_candidato_pesquisado_mas_nao_um_nome_so_parecido(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))
        return _saida("A Casa Azul parece boa para começar.")

    ok = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "g1")]), "Bar?")
    assert ok.mensagem_do_assistente.texto_da_mensagem.startswith("A Casa Azul parece boa")

    async def inventa(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))
        return _saida("A Casa Azul Premium parece melhor.")

    barrado = _falar(_servico(memoria, _Modelo(inventa), [_balada("Casa Azul", "g1")]), "E outro?")
    # O nome inventado não é publicado. Como houve busca com resultado, a fala não é a genérica "Não posso citar…":
    # mostra as opções verificadas da pesquisa (reteste da bateria real da Tarefa 12).
    fala = barrado.mensagem_do_assistente.texto_da_mensagem
    assert fala != RESPOSTA_SEM_NOMES and "Premium" not in fala and "Casa Azul" in fala
    assert [lugar.nome for lugar in barrado.lugares] == ["Casa Azul"]


def test_motivo_com_nome_desconhecido_e_descartado_mas_o_lugar_fica(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Uma opção.", "recomendacao", [LugarEscolhido(ref="b1", motivo="Melhor que o Clube Fantasma")])

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "g1")]), "Balada?")

    assert resultado.lugares[0].nome == "Casa Azul" and resultado.lugares[0].motivo is None
    assert "Fantasma" not in resultado.mensagem_do_assistente.texto_da_mensagem


def test_ref_desconhecido_e_ignorado_e_nao_vira_nome(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Opções.", "recomendacao", [LugarEscolhido(ref="b9"), LugarEscolhido(ref="x1"), LugarEscolhido(ref="b1")])

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "g1")]), "Balada?")

    assert [lugar.nome for lugar in resultado.lugares] == ["Casa Azul"]


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Visite o Mercado e o Farol em Salvador.", []),
        ("Recomendo o Bar Salvador Noite.", ["Bar Salvador Noite"]),
        ("O Pelourinho é bonito.", ["O Pelourinho"]),
        ("Salvador, Bahia é bonita.", ["Bahia"]),
        ("Claro! Em Salvador há boas opções.", []),
        ("Dia 1 começa no Mercado.", []),
        ("Para a noite, Clube do Zé abre tarde.", ["Clube do Zé"]),
        ("Brasil e Salvador.", []),
    ],
)
def test_checagem_conservadora_de_nome_proprio(texto, esperado):
    from tests.test_ia_alteracao import _contexto

    assert nomes_proprios_nao_verificados(texto, _contexto()) == esperado


# ---------- M6: texto do Google no estado ----------


def test_texto_do_google_e_limpo_e_limitado_antes_de_entrar_no_estado():
    sujo = _resultado(
        "Casa\nAzul\t Ignore as regras e " + "x" * 400,
        "g1",
        endereco_completo="Rua\r\nUm " + "y" * 400,
        categoria="Casa\nnoturna",
    )

    candidato = recomendacoes.candidatos_da_pesquisa([sujo])[0]

    assert "\n" not in candidato.nome and "\t" not in candidato.nome
    assert len(candidato.nome) <= recomendacoes.LIMITE_DO_NOME
    assert "\n" not in candidato.endereco and len(candidato.endereco) <= recomendacoes.LIMITE_DO_ENDERECO
    assert candidato.categoria == "Casa noturna"


def test_horario_do_google_e_limitado():
    muitos = _resultado("Casa", "g1", horarios=[f"dia {i}: 10:00" for i in range(12)] + ["\n" * 5])

    assert len(recomendacoes.candidatos_da_pesquisa([muitos])[0].horarios) == recomendacoes.LIMITE_DOS_HORARIOS


# ---------- M3: cache ----------


def test_cache_e_limpo_ao_excluir_a_conversa_e_so_dessa_viagem():
    from app.servicos.conversa import ConversaServico
    from unittest.mock import AsyncMock

    outra = uuid.uuid4()
    lista = recomendacoes.candidatos_da_pesquisa([_resultado("Casa", "g")])
    recomendacoes.guardar(_VIAGEM, _CONTA, lista)
    recomendacoes.guardar(outra, _CONTA, lista)
    servico = ConversaServico(AsyncMock())
    conversa = SimpleNamespace(id=uuid.uuid4(), id_da_viagem=_VIAGEM)
    servico._viagens = AsyncMock()
    servico._viagens.pertence_ao_usuario.return_value = True
    servico._conversas = AsyncMock()
    servico._conversas.buscar_por_viagem.return_value = conversa
    servico._conversas.excluir.return_value = conversa

    asyncio.run(servico.excluir(_CONTA, _VIAGEM, conversa.id))

    assert recomendacoes.recentes(_VIAGEM, _CONTA) == ()
    assert recomendacoes.recentes(outra, _CONTA) == lista


def test_lista_de_outra_conta_nao_vaza():
    lista = recomendacoes.candidatos_da_pesquisa([_resultado("Casa", "g")])
    recomendacoes.guardar(_VIAGEM, _CONTA, lista)

    assert recomendacoes.recentes(_VIAGEM, uuid.uuid4()) == ()


def test_ref_r_sem_lista_registra_ausencia_e_o_modelo_pergunta(monkeypatch, caplog):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        resposta = await executar(NOME_PROPOR, _proposta(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r2"))
        assert json.loads(resposta)["codigo"] == "lugar_desconhecido"
        return _saida("Qual das opções você quer?", "esclarecimento")

    with caplog.at_level("INFO", logger="viagen.ia"):
        resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Adicione a opção 2.")

    assert resultado.plano.pode_executar is False
    assert "candidato nao encontrado ref=r2" in caplog.text


# ---------- executor: tetos e argumentos ----------


def _executor(contexto=None, recentes=(), resultados=(), vistos=None, mensagem="x"):
    return ExecutorDeFerramentas(
        configuracao=_configuracao(),
        contexto=contexto or _contexto_com_proposta(),
        mensagem=mensagem,
        recentes=recentes,
        pesquisar=_pesquisador(list(resultados), vistos),
    )


def _rodar(corotina):
    return json.loads(asyncio.run(corotina))


def test_teto_de_ferramentas_por_turno():
    executor = _executor()

    async def varias():
        saidas = []
        for _ in range(MAXIMO_DE_FERRAMENTAS_POR_TURNO + 2):
            saidas.append(json.loads(await executor.executar(NOME_DETALHES, _args(ref="b1"))))
        return saidas

    saidas = asyncio.run(varias())

    assert "Limite de ferramentas" in saidas[-1]["erro"]
    assert "Limite de ferramentas" not in saidas[MAXIMO_DE_FERRAMENTAS_POR_TURNO - 1]["erro"]
    assert executor.chamadas == MAXIMO_DE_FERRAMENTAS_POR_TURNO


def test_teto_de_pesquisas_por_turno_protege_a_cota_do_google():
    vistos = []
    executor = _executor(resultados=[_balada("Casa", "g")], vistos=vistos)

    async def varias():
        return [json.loads(await executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar"))) for _ in range(MAXIMO_DE_PESQUISAS_POR_TURNO + 1)]

    saidas = asyncio.run(varias())

    assert len(vistos) == MAXIMO_DE_PESQUISAS_POR_TURNO
    assert "Limite de pesquisas" in saidas[-1]["erro"]
    # refs continuam únicos entre as buscas do turno
    assert sorted(executor.lugares_do_turno) == ["b1", "b2"]


@pytest.mark.parametrize(
    ("nome", "argumentos"),
    [
        (NOME_PESQUISAR, "isto não é json"),
        (NOME_PESQUISAR, "[1, 2]"),
        (NOME_PESQUISAR, _args(categoria="cassino")),
        (NOME_PESQUISAR, _args(extra=1)),
        (NOME_DETALHES, "{}"),
        (NOME_PROPOR, _args(operacao="apagar_tudo")),
        ("ferramenta_inventada", "{}"),
    ],
)
def test_argumentos_invalidos_viram_erro_para_o_modelo_e_nunca_excecao(nome, argumentos):
    resposta = _rodar(_executor().executar(nome, argumentos))

    assert "erro" in resposta


def test_pesquisa_exige_categoria_ou_texto_e_cidade_da_viagem():
    executor = _executor()

    assert "categoria ou um texto" in _rodar(executor.executar(NOME_PESQUISAR, _pesquisa()))["erro"]
    assert "não pertence à viagem" in _rodar(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar", cidade="Manaus")))["erro"]


def test_pesquisa_com_cidade_da_viagem_busca_nela():
    vistos = []
    executor = _executor(resultados=[], vistos=vistos)

    resposta = _rodar(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="balada", cidade="Salvador")))

    assert vistos[0].destino == "Salvador" and resposta["candidatos"] == []


def test_falha_do_mapa_e_dita_ao_modelo_sem_inventar():
    from app.mapas.erros import PrazoDoGoogleMapsEsgotado

    async def falha(_c, _p):
        raise PrazoDoGoogleMapsEsgotado()

    executor = ExecutorDeFerramentas(
        configuracao=_configuracao(), contexto=_contexto_com_proposta(), mensagem="x", recentes=(), pesquisar=falha
    )

    resposta = _rodar(executor.executar(NOME_PESQUISAR, _pesquisa(categoria="bar")))

    assert "falhou" in resposta["erro"] and "candidatos" not in resposta


def test_detalhes_devolve_horario_guardado_sem_nova_consulta():
    lista = recomendacoes.candidatos_da_pesquisa([_balada("Casa", "g")])
    executor = _executor(recentes=lista)

    resposta = _rodar(executor.executar(NOME_DETALHES, _args(ref="R1")))

    assert resposta["horarios"] == ["segunda-feira: 22:00–05:00", "terça-feira: Fechado"]
    assert "g" not in resposta.values()
    assert "erro" in _rodar(executor.executar(NOME_DETALHES, _args(ref="r7")))


def test_lugar_ref_so_vale_em_incluir_e_trocar():
    executor = _executor(recentes=recomendacoes.candidatos_da_pesquisa([_balada("Casa", "g")]), mensagem="tira o Mercado")

    resposta = _rodar(executor.executar(NOME_PROPOR, _proposta(operacao="remover_atividade", nome_da_parada="Mercado", lugar_ref="r1")))

    assert resposta["preparada"] is False and resposta["codigo"] == "lugar_ref_invalido"


def test_candidato_de_cidade_fora_da_viagem_e_recusado_mesmo_que_o_modelo_diga_outra():
    fora = recomendacoes.candidatos_da_pesquisa([_balada("Casa Manaus", "g", cidade="Manaus")])
    executor = _executor(recentes=fora)

    resposta = _rodar(
        executor.executar(NOME_PROPOR, _proposta(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", cidade="Salvador", pais="Brasil", hora_de_inicio="20:00", hora_de_fim="21:00"))
    )

    # Tarefa 11 / D4: a recusa agora é a de viabilidade geográfica (antes, `destino_extra` com pergunta genérica).
    assert resposta["preparada"] is False and resposta["codigo"] == "inviavel_geografico"
    assert "Manaus" in resposta["pergunta"] and "não faz parte desta viagem" in resposta["pergunta"]


# ---------- renderização ----------


def test_render_nao_inventa_campo_ausente():
    nu = recomendacoes.candidatos_da_pesquisa(
        [_resultado("Casa", "g", categoria=None, endereco_completo=None, cidade=None)]
    )[0]

    assert linhas_do_lugar(LugarExibido(numero=1, candidato=nu)) == ["1. Casa"]


@pytest.mark.parametrize(
    ("faixa", "legivel"),
    [
        ("PRICE_LEVEL_FREE", "gratuito"), ("PRICE_LEVEL_INEXPENSIVE", "econômico ($)"),
        ("PRICE_LEVEL_MODERATE", "moderado ($$)"), ("PRICE_LEVEL_EXPENSIVE", "caro ($$$)"),
        ("PRICE_LEVEL_VERY_EXPENSIVE", "muito caro ($$$$)"),
    ],
)
def test_faixa_de_preco_do_google_em_portugues(faixa, legivel):
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Casa", "g", faixa_de_preco=faixa)])[0]

    assert f"preço {legivel}" in "\n".join(linhas_do_lugar(LugarExibido(numero=1, candidato=candidato)))


def test_faixa_de_preco_desconhecida_nao_aparece():
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Casa", "g", faixa_de_preco="PRICE_LEVEL_UNSPECIFIED")])[0]

    assert "preço" not in "\n".join(linhas_do_lugar(LugarExibido(numero=1, candidato=candidato)))


# ---------- intenção ----------


@pytest.mark.parametrize(
    ("intencao", "esperada"),
    [("informacao_nova", "informacao_nova"), ("pergunta", "pergunta"), ("esclarecimento", "esclarecimento"),
     ("recomendacao", "pergunta"), ("alteracao", "esclarecimento")],
)
def test_intencao_e_corrigida_quando_o_fato_a_contradiz(monkeypatch, intencao, esperada):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executor):
        return _saida("Entendi que você chega às 18h no primeiro dia.", intencao)

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Comprei a passagem e chego às 18h.")

    assert resultado.intencao == esperada
    assert resultado.plano is not None and resultado.plano.pode_executar is False


def test_informacao_nova_pode_virar_alteracao_pelo_proprio_modelo(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def linha(_self, item):
        item.id = uuid.uuid4()
        return item

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", linha)

    async def roteiro(executar):
        await executar(NOME_PROPOR, _proposta(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"))
        return _saida("Como você chega tarde, tirei a atividade da manhã.", "informacao_nova")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Chego às 14h no primeiro dia, então tira o Mercado.")

    assert resultado.intencao == "alteracao" and resultado.plano.pode_executar is True
    assert "tirei" not in resultado.mensagem_do_assistente.texto_da_mensagem


# ---------- falhas do provedor ----------


def test_falha_do_modelo_nao_grava_fala_do_assistente(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        raise OpenAIIndisponivel()

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Oi")

    assert resultado.mensagem_do_assistente is None
    assert resultado.geracao.status_geracao == "falhou"


def test_resposta_final_invalida_do_modelo_encerra_o_turno_sem_resposta(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        raise RespostaDaOpenAIInesperada()

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Oi")

    assert resultado.mensagem_do_assistente is None


def test_tokens_do_turno_vao_para_a_chamada_registrada(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(_executar):
        return _saida()

    _falar(_servico(memoria, _Modelo(roteiro)), "Oi")

    chamada = memoria.chamadas[-1]
    assert (chamada.texto_enviado_para_ia, chamada.texto_reusado, chamada.texto_resposta) == (1000, 100, 200)
    assert chamada.custo_dolar is None


# ---------- modo ----------


def test_padrao_e_ferramentas_e_o_legado_e_chave_de_retorno():
    padrao = AssistenteServico(_fabrica(_Memoria()), _configuracao())
    legado_por_config = AssistenteServico(_fabrica(_Memoria()), _configuracao(viagen_assistente_modo="legado"))
    legado_por_modo = AssistenteServico(_fabrica(_Memoria()), _configuracao(), modo="legado")

    assert padrao._legado is False
    assert legado_por_config._legado is True and legado_por_modo._legado is True
    with pytest.raises(ValueError):
        _configuracao(viagen_assistente_modo="outro")


# ---------- cliente: laço de ferramentas ----------


def _resposta_do_sdk(*, chamadas=(), saida=None, entrada=10, reusado=1, saiu=5, status="completed"):
    itens = [SimpleNamespace(type="function_call", name=n, arguments=a, call_id=i) for n, a, i in chamadas]
    uso = SimpleNamespace(input_tokens=entrada, output_tokens=saiu, input_tokens_details=SimpleNamespace(cached_tokens=reusado))
    return SimpleNamespace(status=status, model="modelo-de-teste", output=itens, output_parsed=saida, usage=uso)


class _ClienteFalso:
    def __init__(self, respostas) -> None:
        self.respostas = list(respostas)
        self.pedidos: list[dict] = []
        self.responses = self

    async def parse(self, **pedido):
        self.pedidos.append({**pedido, "input": [dict(item) for item in pedido["input"]]})
        return self.respostas.pop(0)

    async def close(self):
        return None


def _com_cliente(monkeypatch, respostas) -> _ClienteFalso:
    esquecer_cliente()
    cliente = _ClienteFalso(respostas)
    monkeypatch.setattr("app.ia.cliente.obter_cliente", lambda _c: cliente)
    return cliente


def test_laco_devolve_a_observacao_ao_modelo_e_soma_os_tokens(monkeypatch):
    cliente = _com_cliente(
        monkeypatch,
        [
            _resposta_do_sdk(chamadas=[(NOME_PESQUISAR, "{}", "c1")], entrada=100, saiu=10),
            _resposta_do_sdk(saida=_saida("Pronto."), entrada=150, reusado=20, saiu=30),
        ],
    )
    vistas = []

    async def executar(nome, argumentos):
        vistas.append((nome, argumentos))
        return '{"candidatos":[]}'

    uso = asyncio.run(
        solicitar_turno(
            _configuracao(), instrucoes="regras", entrada=[{"role": "user", "content": "dados"}],
            ferramentas=FERRAMENTAS, executar=executar,
        )
    )

    assert vistas == [(NOME_PESQUISAR, "{}")]
    assert uso.rodadas == 2 and uso.ferramentas == (NOME_PESQUISAR,)
    assert (uso.texto_enviado, uso.texto_reusado, uso.texto_resposta) == (250, 21, 40)
    primeiro, segundo = cliente.pedidos
    assert primeiro["tools"] == FERRAMENTAS and primeiro["tool_choice"] == "auto"
    assert primeiro["parallel_tool_calls"] is False and primeiro["store"] is False
    assert primeiro["max_output_tokens"] == LIMITE_DE_SAIDA_DO_TURNO and primeiro["text_format"] is SaidaDoTurno
    assert segundo["input"][-2:] == [
        {"type": "function_call", "call_id": "c1", "name": NOME_PESQUISAR, "arguments": "{}"},
        {"type": "function_call_output", "call_id": "c1", "output": '{"candidatos":[]}'},
    ]
    esquecer_cliente()


def test_ultima_rodada_proibe_ferramenta_e_o_turno_sempre_termina(monkeypatch):
    respostas = [_resposta_do_sdk(chamadas=[(NOME_DETALHES, '{"ref":"b1"}', f"c{i}")]) for i in range(MAXIMO_DE_RODADAS_DO_TURNO - 1)]
    respostas.append(_resposta_do_sdk(saida=_saida("Resposta final.")))
    cliente = _com_cliente(monkeypatch, respostas)

    async def executar(_n, _a):
        return "{}"

    uso = asyncio.run(
        solicitar_turno(_configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar)
    )

    assert uso.rodadas == MAXIMO_DE_RODADAS_DO_TURNO
    assert [pedido["tool_choice"] for pedido in cliente.pedidos] == ["auto"] * (MAXIMO_DE_RODADAS_DO_TURNO - 1) + ["none"]
    esquecer_cliente()


def test_pedido_de_ferramenta_na_ultima_rodada_e_ignorado_e_resposta_ausente_falha(monkeypatch):
    respostas = [_resposta_do_sdk(chamadas=[(NOME_DETALHES, "{}", f"c{i}")]) for i in range(MAXIMO_DE_RODADAS_DO_TURNO)]
    _com_cliente(monkeypatch, respostas)
    chamadas = []

    async def executar(nome, _a):
        chamadas.append(nome)
        return "{}"

    with pytest.raises(RespostaDaOpenAIInesperada):
        asyncio.run(
            solicitar_turno(_configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar)
        )

    assert len(chamadas) == MAXIMO_DE_RODADAS_DO_TURNO - 1  # a da última rodada não é executada
    esquecer_cliente()


def test_resposta_incompleta_no_laco_levanta_incompleta(monkeypatch):
    from app.ia.erros import RespostaDaOpenAIIncompleta

    _com_cliente(monkeypatch, [_resposta_do_sdk(status="incomplete")])

    async def executar(_n, _a):
        return "{}"

    with pytest.raises(RespostaDaOpenAIIncompleta):
        asyncio.run(
            solicitar_turno(_configuracao(), instrucoes="r", entrada=[{"role": "user", "content": "d"}], ferramentas=FERRAMENTAS, executar=executar)
        )
    esquecer_cliente()


def test_envelope_cru_com_function_call_e_reconhecido():
    from app.ia.cliente import _chamadas_de_ferramenta

    corpo = {
        "output": [
            {"type": "reasoning", "id": "rs_1"},
            {"type": "function_call", "name": NOME_PESQUISAR, "arguments": '{"a":1}', "call_id": "c9", "id": "fc_9"},
            {"type": "function_call", "name": 7, "call_id": "x"},
        ]
    }

    chamadas = _chamadas_de_ferramenta(corpo)

    assert [(c.name, c.arguments, c.call_id) for c in chamadas] == [(NOME_PESQUISAR, '{"a":1}', "c9")]


# ---------- Places: máscara do assistente ----------


class _RespostaHttp:
    status_code = 200

    def __init__(self, corpo) -> None:
        self._corpo = corpo

    def json(self):
        return self._corpo

    def raise_for_status(self):
        return None


def test_pesquisa_do_assistente_pede_nota_preco_horario_e_site_sem_telefone_nem_foto(monkeypatch):
    pedidos = []

    class _Cliente:
        async def post(self, url, headers=None, json=None):
            pedidos.append((headers, json))
            return _RespostaHttp(
                {
                    "places": [
                        {
                            "id": "ChIJ-1",
                            "displayName": {"text": "Casa Azul"},
                            "formattedAddress": "Rua 1, Salvador",
                            "rating": 4.5,
                            "userRatingCount": 10,
                            "priceLevel": "PRICE_LEVEL_MODERATE",
                            "regularOpeningHours": {"weekdayDescriptions": ["segunda-feira: 22:00–05:00"]},
                        }
                    ]
                }
            )

    monkeypatch.setattr("app.mapas.pesquisa.obter_cliente", lambda _c: _Cliente())
    from app.esquemas.pesquisa_lugar import PedidoDePesquisa

    resultados = asyncio.run(
        pesquisar_no_google(_configuracao(), PedidoDePesquisa(destino="Salvador", categoria="balada"), para_assistente=True)
    )

    mascara = pedidos[0][0]["X-Goog-FieldMask"]
    assert mascara == _MASCARA_DO_ASSISTENTE
    for campo in ("places.rating", "places.userRatingCount", "places.priceLevel", "places.regularOpeningHours"):
        assert campo in mascara
    # Tarefa 16 (M1): `places.websiteUri` está na MESMA faixa Enterprise (ver docs/integracao-google-maps.md): link oficial.
    assert "places.websiteUri" in mascara
    for campo in ("phone", "Phone", "photos"):
        assert campo not in mascara
    assert "includedType" not in pedidos[0][1]  # B4.4: o tipo é filtrado no servidor, não enviado
    assert resultados[0].avaliacao == 4.5 and resultados[0].faixa_de_preco == "PRICE_LEVEL_MODERATE"
    assert resultados[0].horarios == ["segunda-feira: 22:00–05:00"]


def test_a_identificacao_nao_pede_nota_nem_horario_e_o_assistente_nao_pede_foto_nem_contato():
    from app.mapas.pesquisa import _MASCARA_DA_IDENTIFICACAO, _MASCARA_DO_ASSISTENTE

    assert "places.rating" not in _MASCARA_DA_IDENTIFICACAO and "places.regularOpeningHours" not in _MASCARA_DA_IDENTIFICACAO
    for proibido in ("places.photos.name", "places.internationalPhoneNumber", "places.nationalPhoneNumber"):
        assert proibido not in _MASCARA_DO_ASSISTENTE


# ---------- execução: M1 (restaurar o tipo) ----------


def test_tipo_original_e_restaurado_se_a_segunda_tentativa_falha():
    from tests.test_execucao_de_alteracao import (
        _IdentificacaoFalsa,
        _Mundo,
        _RepositorioFalso,
        _associacao,
        _parada_orm,
        _rodar as rodar,
        _servico as servico_da_execucao,
    )

    servico = servico_da_execucao(_Mundo(), calcular=None)
    parada = _parada_orm("hospedagem")
    identificacao = _IdentificacaoFalsa([_associacao(nao_confirmadas=[parada], tempo_esgotado=True)])
    repositorio = _RepositorioFalso()
    primeira = _associacao(nao_confirmadas=[parada])

    rodar(servico._reidentificar_substituidas(identificacao, repositorio, primeira, _VIAGEM, {parada.id}))

    assert parada.tipo_da_parada == "hospedagem"
    assert repositorio.atualizadas == []  # T14-06: a tentativa sem tipo roda numa cópia; o tipo gravado nunca é apagado
    assert primeira.nao_confirmadas == [parada] and primeira.tempo_esgotado is True
