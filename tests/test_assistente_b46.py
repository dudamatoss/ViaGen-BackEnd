"""B4.6: incluir não é substituir. Remover/substituir parada que a pessoa não citou, num pedido só de incluir, é recusado."""

import asyncio
import json

import pytest

from app.servicos import recomendacoes
from app.ia.composto.escopo import guarda_de_troca
from app.ia.composto.tipos import ItemDeOperacao
from app.ia.ferramentas import MAXIMO_DE_FERRAMENTAS_POR_TURNO, NOME_PESQUISAR, NOME_PROPOR, ExecutorDeFerramentas
from tests.test_assistente_b2 import _balada, _item, _pesquisa, _plano_de
from tests.test_assistente_b3 import _ctx, _p, _t
from tests.test_ia_assistente import _configuracao

MENSAGEM_B27 = "inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro"


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _roteiro():
    return _ctx(
        [_p("Mosteiro", 1, _t("09:00"), _t("11:00")), _p("Almoço em Alfama", 2, _t("12:00"), _t("13:00"), "restaurante")],
        [
            _p("Passeio de bairro", 1, _t("09:00"), _t("11:00")),
            _p("Almoço no Mercado", 2, _t("12:00"), _t("13:00"), "restaurante"),
            _p("Castelo de São Jorge", 3, _t("14:00"), _t("16:00")),
        ],
    )


def _itens(*dicts):
    return [ItemDeOperacao.model_validate(_item(**d)) for d in dicts]


REMOVE_PASSEIO = dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Passeio de bairro")
TROCA_CASTELO_B27C = dict(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", nome_novo="Museu do Azulejo", lugar_ref="b1")
ADICIONA_MUSEU = dict(operacao="adicionar_parada", numero_do_dia=2, nome_da_parada="Museu do Azulejo", lugar_ref="b1", hora_de_inicio="09:00", hora_de_fim="10:30")


def _guarda(mensagem, *dicts, anteriores=()):
    return guarda_de_troca(_roteiro(), _itens(*dicts), mensagem, anteriores)


# ---------- o caso exato do B27c ----------


def test_b27c_remocao_do_passeio_pedida_passa_e_a_troca_do_castelo_nao_citado_e_recusada():
    bloqueio = _guarda(MENSAGEM_B27, REMOVE_PASSEIO, TROCA_CASTELO_B27C)

    assert bloqueio is not None and bloqueio.posicao == 2 and bloqueio.total == 2
    plano = bloqueio.plano
    assert plano.codigo == "troca_nao_pedida" and plano.pode_executar is False
    assert "Castelo de São Jorge" in plano.pergunta and "encaixar" in plano.pergunta and "Museu do Azulejo" in plano.pergunta
    assert any("Trocar Castelo de São Jorge" == opcao for opcao in plano.opcoes)


def test_a_remocao_citada_sozinha_nao_e_bloqueada():
    assert _guarda(MENSAGEM_B27, REMOVE_PASSEIO, ADICIONA_MUSEU) is None


def test_ordem_invertida_tambem_bloqueia_o_castelo():
    bloqueio = _guarda(MENSAGEM_B27, TROCA_CASTELO_B27C, REMOVE_PASSEIO)

    assert bloqueio is not None and bloqueio.posicao == 1


@pytest.mark.parametrize(
    "mensagem",
    [
        "inclui o Museu do Azulejo no dia 2 de manhã",
        "adiciona o Museu do Azulejo antes do almoço no dia 2",
        "encaixa o Museu do Azulejo no dia 2",
        "quero ir ao Museu do Azulejo no dia 2 de manhã",
    ],
)
def test_pedido_so_de_incluir_nao_pode_trocar_parada_nenhuma(mensagem):
    assert _guarda(mensagem, TROCA_CASTELO_B27C) is not None
    assert _guarda(mensagem, dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Castelo de São Jorge")) is not None


# ---------- falsos positivos que NÃO podem bloquear ----------


@pytest.mark.parametrize(
    "mensagem",
    [
        "troca o castelo pelo museu do azulejo",
        "inclui o Museu do Azulejo no lugar do castelo",
        "no lugar do castelo coloca o museu",
        "tira o castelo e põe o museu do azulejo",
        "bota o Museu do Azulejo e remove o Castelo de São Jorge",
        "substitui o Castelo de São Jorge pelo Museu do Azulejo",
    ],
)
def test_troca_com_o_castelo_citado_passa(mensagem):
    assert _guarda(mensagem, TROCA_CASTELO_B27C) is None


@pytest.mark.parametrize(
    "mensagem",
    ["troca a terceira parada do dia 2 pelo museu", "inclui o museu no lugar da última parada", "põe o museu no lugar da parada 3"],
)
def test_ordinal_conta_como_citacao(mensagem):
    item = dict(operacao="substituir_lugar", numero_do_dia=2, ordem_no_dia=3, nome_novo="Museu do Azulejo", lugar_ref="b1")

    assert _guarda(mensagem, item) is None


def test_ordinal_de_dia_nao_conta_como_citacao_de_parada():
    assert _guarda("inclui o museu no segundo dia de manhã", TROCA_CASTELO_B27C) is not None


def test_pendencia_anterior_que_nomeou_o_castelo_com_verbo_de_troca_passa():
    anteriores = ("Você quer trocar Castelo de São Jorge ou encaixar o Museu do Azulejo antes ou depois dele?",)

    assert _guarda("pode trocar, inclui o museu", TROCA_CASTELO_B27C, anteriores=anteriores) is None
    # sem verbo de troca/remoção na resposta, a pendência sozinha não licencia
    assert _guarda("inclui o museu de manhã", TROCA_CASTELO_B27C, anteriores=anteriores) is not None


@pytest.mark.parametrize(
    "mensagem",
    [
        "chego tarde, só às 14h; inclui o museu quando der",
        "tá corrido demais, inclui o museu e deixa mais leve",
        "meu voo atrasou, inclui o museu depois",
    ],
)
def test_pedido_de_ritmo_ou_chegada_nao_desliga_mais_a_guarda(mensagem):
    # Tarefa 11 / D2: antes, falar de chegada/ritmo desligava a guarda e o modelo podia trocar o Castelo sem a pessoa
    # citá-lo. Agora a guarda segue ativa nos itens de remover/trocar (as retiradas das instruções `ajustar_*` não
    # passam por ela: são do servidor, com motivo).
    assert _guarda(mensagem, TROCA_CASTELO_B27C) is not None


@pytest.mark.parametrize("operacao", [dict(operacao="ajustar_ritmo", nivel="tranquilo", maximo_por_dia=2, nomes_a_remover=["Castelo de São Jorge"]), dict(operacao="ajustar_chegada", hora_de_chegada="14:00", numero_do_dia=2)])
def test_instrucao_de_ritmo_ou_chegada_no_plano_licencia_as_retiradas_por_regra(operacao):
    assert _guarda(MENSAGEM_B27, operacao, TROCA_CASTELO_B27C) is None


def test_escopo_amplo_e_mensagem_sem_verbo_de_incluir_nao_bloqueiam():
    assert _guarda("inclui o museu e refaz o dia 2 do zero", TROCA_CASTELO_B27C) is None
    assert _guarda("tira o que for preciso do dia 2", TROCA_CASTELO_B27C) is None  # sem verbo de incluir: segue como antes
    assert _guarda("quero outra coisa no dia 2", TROCA_CASTELO_B27C) is None


def test_remocao_por_tipo_licenciada_pelo_verbo_inclui_x_e_tira_o_almoco():
    remove_almoco = dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Almoço no Mercado")

    assert _guarda("inclui o Museu do Azulejo de manhã e tira o almoço", ADICIONA_MUSEU, remove_almoco) is None
    # mas um segundo item sem citação e sem verbo sobrando ainda bloqueia
    assert _guarda("inclui o Museu do Azulejo de manhã e tira o almoço", remove_almoco, TROCA_CASTELO_B27C) is not None


def test_alvo_inexistente_fica_para_o_planejador_recusar():
    item = dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Lugar que não existe")

    assert _guarda("inclui o museu", item) is None


# ---------- executor: recusa, orientação, nada executado, demais operações mantidas ----------


def _executor(mensagem=MENSAGEM_B27, anteriores=()):
    async def pesquisar(_c, _p):
        return [_balada("Museu do Azulejo", "g1")]

    return ExecutorDeFerramentas(configuracao=_configuracao(), contexto=_roteiro(), mensagem=mensagem, recentes=(), pesquisar=pesquisar, anteriores=anteriores)


def _chama(executor, nome, argumentos):
    return json.loads(asyncio.run(executor.executar(nome, argumentos)))


def test_executor_recusa_orienta_o_modelo_e_o_plano_corrigido_passa_com_a_remocao_do_passeio():
    executor = _executor()
    _chama(executor, NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))

    recusa = _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)]))

    assert recusa["preparada"] is False and recusa["codigo"] == "troca_nao_pedida" and executor.plano is None
    assert "adicionar_parada" in recusa["instrucao"] and "remoção que ela citou" in recusa["instrucao"]
    assert "Castelo de São Jorge" in recusa["pergunta"] and recusa["opcoes"]
    assert executor.plano_recusado is not None and executor.pedido_recusado is not None  # a pergunta fica guardada

    ok = _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, ADICIONA_MUSEU)]))

    assert ok["preparada"] is True and executor.plano is not None and executor.plano_recusado is None
    ops = " ".join(ok["operacoes"])
    assert "Passeio de bairro" in ops and "Museu do Azulejo" in ops and "Castelo" not in ops  # o Castelo continua no roteiro


def test_sem_correcao_a_pergunta_do_servidor_e_a_resposta_e_nada_e_preparado():
    executor = _executor()
    _chama(executor, NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))
    _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)]))

    assert executor.plano is None
    assert "Você quer trocar Castelo de São Jorge" in executor.plano_recusado.pergunta
    assert executor.pedido_recusado.posicao == 2 and executor.pedido_recusado.total == 2
    assert len(executor.pedido_recusado.itens) == 2  # a remoção do Passeio não se perde


def test_pedido_normal_de_troca_continua_funcionando_no_executor():
    executor = _executor("troca o castelo pelo Museu do Azulejo")
    _chama(executor, NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))

    ok = _chama(executor, NOME_PROPOR, _plano_de(_item(**TROCA_CASTELO_B27C)))

    assert ok["preparada"] is True and executor.plano is not None


# ---------- tetos e rodada forçada ----------


def test_a_recusa_conta_nas_chamadas_do_turno_e_nao_gasta_busca():
    executor = _executor()
    for _ in range(MAXIMO_DE_FERRAMENTAS_POR_TURNO):
        _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)]))
    ultima = _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, ADICIONA_MUSEU)]))

    assert executor.pesquisas == 0 and executor.plano is None
    assert "erro" in ultima or ultima.get("preparada") is False


def test_na_rodada_forcada_a_recusa_da_guarda_nao_cancela_a_pendente():
    executor = _executor()
    executor.rodada_forcada = True

    recusa = _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)]))

    assert recusa["codigo"] == "troca_nao_pedida" and executor.houve_proposta is False


def test_fora_da_rodada_forcada_o_pedido_recusado_pela_guarda_conta_como_novo_pedido():
    executor = _executor()

    _chama(executor, NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)]))

    assert executor.houve_proposta is True


# ---------- prompt e descrição ----------


def test_prompt_e_descricao_da_ferramenta_dizem_que_incluir_e_adicionar():
    from app.ia.ferramentas import FERRAMENTAS
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    descricao = next(f for f in FERRAMENTAS if f["name"] == NOME_PROPOR)["description"]
    assert "Incluir é adicionar_parada" in descricao and "só para a parada que a pessoa citou" in descricao
    assert "Incluir é adicionar_parada" in INSTRUCOES_DO_TURNO and "Nunca troque nem tire uma parada que ela não citou" in INSTRUCOES_DO_TURNO


def test_verbo_de_tirar_licencia_uma_retirada_pelo_tipo_sem_o_nome():
    contexto = _ctx([_p("Mosteiro", 1, _t("09:00"), _t("11:00"))], [_p("Cantina Sabor", 1, _t("12:00"), _t("13:00"), "restaurante"), _p("Castelo de São Jorge", 2, _t("14:00"), _t("16:00"))])
    remove_cantina = _itens(dict(operacao="remover_atividade", numero_do_dia=2, nome_da_parada="Cantina Sabor"))
    troca_castelo = _itens(dict(operacao="substituir_lugar", numero_do_dia=2, nome_da_parada="Castelo de São Jorge", nome_novo="Museu do Azulejo", lugar_ref="b1"))

    assert guarda_de_troca(contexto, remove_cantina, "inclui o Museu do Azulejo de manhã e tira o almoço", ()) is None  # 1 verbo, 1 retirada
    assert guarda_de_troca(contexto, remove_cantina + troca_castelo, "inclui o Museu do Azulejo de manhã e tira o almoço", ()) is not None  # 2 retiradas, 1 verbo


def test_servico_o_b27c_termina_na_pergunta_do_servidor_sem_cartao(monkeypatch):
    from app.ia.cliente import esquecer_cliente
    from tests.test_assistente_b2 import _cenario
    from tests.test_assistente_b4 import _resposta, _servico_real
    from tests.test_ia_assistente import _falar

    memoria = _cenario(monkeypatch, _roteiro())
    servico, cliente = _servico_real(
        memoria, monkeypatch,
        [
            _resposta(chamada=(NOME_PESQUISAR, _pesquisa(texto="Museu do Azulejo", cidade="Salvador"))),
            _resposta(chamada=(NOME_PROPOR, _plano_de(*[_item(**d) for d in (REMOVE_PASSEIO, TROCA_CASTELO_B27C)])), ident="c2"),
            _resposta(texto="Não preparei nada ainda. Você prefere trocar o Castelo ou encaixar o museu?"),
        ],
        resultados=[_balada("Museu do Azulejo", "g1")],
    )

    resultado = _falar(servico, MENSAGEM_B27)

    assert resultado.plano.pode_executar is False and resultado.plano.pergunta
    assert "Castelo de São Jorge" in resultado.plano.pergunta
    esquecer_cliente()
