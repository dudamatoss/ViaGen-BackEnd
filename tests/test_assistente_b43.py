"""B4.3 (M-B42): repetir o nome que a pessoa escreveu só vale em frase de busca/negativa/pergunta; nenhum fato do
lugar (nota, avaliações, preço, horário, endereço) pode ser atribuído a nome não verificado."""

import pytest

from app.ia.verificacao import nomes_proprios_nao_verificados
from tests.test_ia_alteracao import _contexto as contexto_de_alteracao

CONTEXTO = contexto_de_alteracao()


def _barrados(texto, mensagem):
    return nomes_proprios_nao_verificados(texto, CONTEXTO, (), mensagem)


@pytest.mark.parametrize(
    "fala",
    [
        "Sim, o Bar Fulano tem nota 4,8.",
        "O Bar Fulano é bom, tem nota 4,8 e mais de 300 avaliações.",
        "O Bar Fulano é ótimo e custa em média R$ 50.",
        "O Bar Fulano abre às 18h e fecha às 2h.",
        "O Bar Fulano fica na Rua das Flores, 120.",
        "O Bar Fulano tem preço médio e bom ambiente.",
        "Sim, o Bar Fulano é muito bom.",
        "Não encontrei o Bar Fulano, mas ele tem nota 4,8.",
        "Vou procurar o Bar Fulano: abre às 18h.",
        "Quer que eu pesquise o Bar Fulano? Ele tem nota 4,8.",
    ],
)
def test_fato_ou_afirmacao_sobre_nome_da_pessoa_sem_verificacao_e_barrado(fala):
    assert any("Bar Fulano" in nome for nome in _barrados(fala, "O Bar Fulano é bom?"))


@pytest.mark.parametrize(
    "fala",
    [
        "Não encontrei o Bar Fulano no mapa. Quer tentar outro nome?",
        "Quer que eu pesquise o Bar Fulano na cidade da viagem?",
        "Posso procurar o Bar Fulano no mapa para conferir a nota e o horário.",
        "Vou procurar o Bar Fulano no mapa.",
        "Ainda não pesquisei o Bar Fulano. Quer que eu faça isso?",
        "Não consegui achar o Bar Fulano.",
    ],
)
def test_frase_de_busca_negativa_ou_pergunta_pode_repetir_o_nome(fala):
    # "conferir a nota e o horário" é oferta de pesquisa, mas cita fato: só é aceita sem número/valor atribuído.
    esperado = ["Bar Fulano"] if "nota" in fala else []
    assert _barrados(fala, "O Bar Fulano é bom?") == esperado


def test_o_mesmo_nome_com_candidato_verificado_pode_receber_fatos():
    from app.servicos.recomendacoes import candidatos_da_pesquisa
    from tests.test_assistente_b2 import _balada

    candidato = candidatos_da_pesquisa([_balada("Bar Fulano", "g1")])[0]

    assert nomes_proprios_nao_verificados("O Bar Fulano é bom.", CONTEXTO, (candidato,), "O Bar Fulano é bom?") == []


def test_sem_verificacao_o_assistente_oferece_pesquisar_em_vez_de_afirmar(monkeypatch):
    from tests.test_assistente_b2 import _cenario, _Modelo, _saida, _servico
    from tests.test_ia_assistente import _falar

    memoria = _cenario(monkeypatch)

    async def roteiro(_e):
        return _saida("Sim, o Bar Fulano tem nota 4,8.", "pergunta")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "O Bar Fulano é bom?")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "4,8" not in fala and "Bar Fulano tem nota" not in fala
    assert "pesquiso" in fala  # a fala do servidor oferece pesquisar lugares reais
