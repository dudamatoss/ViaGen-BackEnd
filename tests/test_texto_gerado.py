"""Verificador leve do texto gerado (Tarefa 9). Sem rede e sem banco."""

import pytest

from app.ia.prompts.saida import ParadaCandidata
from app.ia.texto_gerado import (
    LIMITE_DESCRICAO,
    LIMITE_DESTAQUES,
    Limpeza,
    dado_nao_verificavel,
    limpar_parada,
)


@pytest.mark.parametrize(
    ("texto", "padrao"),
    [
        ("O ingresso custa R$ 30", "valor"),
        ("entrada de 20 reais", "valor"),
        ("cerca de US$ 15 por pessoa", "valor"),
        ("custa 12 euros", "valor"),
        ("Ligue +55 27 99999-8888", "telefone"),
        ("tel: 3333-4444", "telefone"),
        ("(27) 3333-4444", "telefone"),
        ("CEP 29000-000", "cep"),
        ("fica no 29010-120", "cep"),
        ("nota 4,8 no Google", "nota"),
        ("avaliação 4.5", "nota"),
        ("4.5 estrelas", "nota"),
        ("★★★★", "nota"),
        ("www.site.com.br", "url"),
        ("https://museu.org/horarios", "url"),
        ("veja museu.com", "url"),
    ],
)
def test_detecta_dado_que_nao_se_verifica(texto, padrao):
    assert dado_nao_verificavel(texto) == padrao


@pytest.mark.parametrize(
    "texto",
    [
        "Passeie pela orla e prove a moqueca capixaba.",
        "Reserve duas horas para a visita.",
        "Fica a 10 minutos a pé do hotel.",
        "Um café com 5 opções de sobremesa.",
        "Construída no século XVI, a igreja domina o centro.",
        "O dia 2 começa cedo.",
        "",
        None,
    ],
)
def test_texto_comum_passa(texto):
    assert dado_nao_verificavel(texto) is None


def _parada(**campos) -> ParadaCandidata:
    base = {"ordem_no_dia": 1, "nome_da_parada": "X", "cidade": "C", "pais": "P"}
    base.update(campos)
    return ParadaCandidata(**base)


def test_omite_so_o_trecho_com_dado_e_conta():
    limpeza = Limpeza()

    limpa = limpar_parada(
        _parada(
            atividade_principal="Subir ao mirante",
            descricao="Ingresso R$ 40 e vista ampla.",
            destaques=["Vista", "Telefone 3333-4444", "Vista"],
            dicas=["Vá cedo."],
        ),
        limpeza,
    )

    assert limpa.atividade_principal == "Subir ao mirante"
    assert limpa.descricao is None
    assert limpa.destaques == ["Vista"]  # item com telefone cai e o repetido não duplica
    assert limpa.dicas == ["Vá cedo."]
    assert limpeza.omitidos == 2
    assert "não consegue verificar" in limpeza.avisos[0]


def test_nao_toca_no_comentario_nem_no_horario():
    limpa = limpar_parada(
        _parada(comentario="Estimativa de planejamento. Das 9h às 11h, sem funcionamento confirmado."),
        Limpeza(),
    )

    # o horário do PLANO e o aviso de que o funcionamento não foi confirmado continuam
    assert limpa.comentario == "Estimativa de planejamento. Das 9h às 11h, sem funcionamento confirmado."


def test_apara_o_excesso_no_fim_da_frase_e_limita_as_listas():
    longo = ("Frase curta de exemplo. " * 40).strip()
    limpeza = Limpeza()

    limpa = limpar_parada(
        _parada(descricao=longo, destaques=[f"item {n}" for n in range(10)]),
        limpeza,
    )

    assert len(limpa.descricao) <= LIMITE_DESCRICAO and limpa.descricao.endswith(".")
    assert len(limpa.destaques) == LIMITE_DESTAQUES
    assert limpeza.aparados >= 2
    assert limpeza.avisos == ["Alguns textos foram encurtados."]


def test_texto_longo_sem_fim_de_frase_e_descartado_em_vez_de_cortado_no_meio():
    limpeza = Limpeza()

    limpa = limpar_parada(_parada(descricao="palavra " * 200), limpeza)

    assert limpa.descricao is None
    assert limpeza.omitidos == 1


def test_parada_antiga_sem_campos_passa_sem_aviso():
    limpeza = Limpeza()

    limpa = limpar_parada(_parada(), limpeza)

    # M4: sem atividade, cai para o nome da parada em vez de bloquear a geração.
    assert (limpa.atividade_principal, limpa.descricao, limpa.destaques, limpa.dicas) == ("X", None, None, None)
    assert limpeza.avisos == []


# --- M2: horário de funcionamento, ano/data e preço sem número ---------------------------------------


@pytest.mark.parametrize(
    ("texto", "padrao"),
    [
        ("Aberto das 11h às 23h todos os dias.", "funcionamento"),
        ("Funciona até meia-noite.", "funcionamento"),
        ("O museu abre às 10h.", "funcionamento"),
        ("Atendimento 24 horas.", "funcionamento"),
        ("Visite das 9h às 17h.", "horario"),
        ("Fica aberto até a meia-noite.", "funcionamento"),
        ("Construído em 1910 por um arquiteto local.", "ano"),
        ("Inaugurada em 1998.", "ano"),
        ("Festa em 12 de março.", "ano"),
        ("Foi criado (1875) como mercado.", "ano"),
        ("Pratos a partir de cinquenta reais.", "valor"),
        ("Preço acessível para famílias.", "preco"),
        ("O parque é gratuito.", "preco"),
        ("Opção barata no centro.", "preco"),
        ("Entrada franca aos domingos.", "preco"),
    ],
)
def test_cobre_horario_ano_e_preco_sem_numero(texto, padrao):
    assert dado_nao_verificavel(texto) == padrao


@pytest.mark.parametrize(
    "texto",
    [
        "Os horários de funcionamento não foram verificados.",
        "Preços e horários não estão disponíveis.",
        "Sem informação de funcionamento.",
        "Reserve 2h para a visita.",
        "Fica a 1500 metros do hotel.",
        "Do século XVI, a igreja guarda azulejos.",
        "Caminhe 15 minutos até o mirante.",
        "Peça o prato do dia.",
        "Vá pela manhã para evitar filas.",
    ],
)
def test_nao_gera_falso_positivo_em_texto_comum_nem_em_aviso_de_nao_verificado(texto):
    assert dado_nao_verificavel(texto) is None


# --- M3: comentário também é verificado --------------------------------------------------------------


def test_comentario_com_dado_vira_so_o_marcador_e_o_horario_do_plano_passa():
    limpeza = Limpeza()

    limpa = limpar_parada(
        _parada(
            atividade_principal="Almoçar",
            comentario="Estimativa de planejamento. Almoço das 12h às 13h30. Prato por R$ 80, tel 3333-4444.",
        ),
        limpeza,
    )

    assert limpa.comentario == "Estimativa de planejamento."
    assert limpeza.omitidos == 1
    ok = limpar_parada(
        _parada(atividade_principal="Almoçar", comentario="Estimativa de planejamento. Das 12h às 13h30, funcionamento não confirmado."),
        Limpeza(),
    )
    assert ok.comentario == "Estimativa de planejamento. Das 12h às 13h30, funcionamento não confirmado."


# --- M4: atividade sem dado nem frase final não some ---------------------------------------------------


def test_atividade_longa_sem_ponto_e_cortada_na_palavra_e_com_dado_cai_para_o_nome():
    longa = "Passear devagar pelo bairro histórico " * 8
    limpa = limpar_parada(_parada(nome_da_parada="Bairro Alto", atividade_principal=longa), Limpeza())
    assert limpa.atividade_principal and len(limpa.atividade_principal) <= 160
    assert not limpa.atividade_principal.endswith(" ")

    com_dado = limpar_parada(
        _parada(nome_da_parada="Bairro Alto", atividade_principal="Jantar com nota 4,5"), Limpeza()
    )
    assert com_dado.atividade_principal == "Bairro Alto"


# --- R5: dias de funcionamento sem número ----------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        "Abre às segundas e fecha às terças.",
        "Fecha aos domingos.",
        "Aberto de terça a sábado.",
        "Funciona nos fins de semana e feriados.",
        "O mercado abre aos sábados pela manhã.",
        "Atende em dias úteis.",
    ],
)
def test_pega_dias_de_funcionamento_expressos_sem_numero(texto):
    assert dado_nao_verificavel(texto) == "funcionamento"
    assert dado_nao_verificavel(texto, comentario=True) == "funcionamento"


@pytest.mark.parametrize(
    "texto",
    [
        "Estimativa de planejamento. Visita no sábado pela manhã.",
        "Estimativa de planejamento. Almoço no domingo, depois do passeio.",
        "No segundo dia, siga para o centro.",
        "Estimativa de planejamento. Dia de semana tranquilo para caminhar.",
        "Não confirmamos se abre aos domingos.",
        "Os dias de funcionamento não foram verificados.",
        "Boa opção para o fim de semana.",
    ],
)
def test_frase_do_plano_ou_aviso_de_nao_verificado_com_dia_da_semana_passa(texto):
    assert dado_nao_verificavel(texto, comentario=True) is None
    assert dado_nao_verificavel(texto) is None
