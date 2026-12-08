"""Tarefa 20, bateria do Tester (H-*): hospedagem por destino. Sem banco e sem rede.

A mesma bateria roda no código anterior (59654b2, sem `destinos` em `planejar_dias`) para provar que os casos do bug falham lá.
"""

import inspect
import uuid
from decimal import Decimal
from types import SimpleNamespace

from app.servicos.hospedagem_do_dia import DiaDoPlano, construir_contexto, planejar_dias
from app.servicos.roteiro_completo import _hospedagens

CIDADES = {
    "Roma": (41.90, 12.50, "Itália"),
    "Bruxelles": (50.85, 4.35, "Bélgica"),
    "Bruges": (51.21, 3.22, "Bélgica"),
    "Amsterdam": (52.37, 4.90, "Holanda"),
    "Florença": (43.77, 11.25, "Itália"),
}
V8 = (("Roma", 3), ("Bruxelles", 2), ("Bruges", 1), ("Amsterdam", 2))


def destinos(roteiro=V8, com_dias=True, **troca):
    return [
        SimpleNamespace(
            id=uuid.uuid4(), ordem_do_destino=ordem, nome_destino=cidade, cidade=cidade, pais=CIDADES[cidade][2],
            sigla_do_pais=None, quantidade_de_dias=quantidade if com_dias else None, id_google_cidade=f"g-{cidade}", **troca,
        )
        for ordem, (cidade, quantidade) in enumerate(roteiro, start=1)
    ]


class Mundo:
    def __init__(self):
        self.lugares: dict = {}

    def lugar(self, nome, cidade, desvio=0.0, sem_coordenada=False):
        latitude, longitude, pais = CIDADES[cidade]
        lugar = SimpleNamespace(
            id=uuid.uuid4(), id_google=f"g-{nome}", nome_do_lugar=nome, endereco_completo=f"Rua {nome}",
            latitude=None if sem_coordenada else Decimal(str(round(latitude + desvio, 6))),
            longitude=None if sem_coordenada else Decimal(str(round(longitude + desvio, 6))),
            cidade=cidade, pais=pais,
        )
        self.lugares[lugar.id] = lugar
        return lugar

    def parada(self, ordem, nome, cidade, tipo="atracao", lugar=None, origem=None, pais=None):
        return SimpleNamespace(
            id=uuid.uuid4(), ordem_no_dia=ordem, nome_da_parada=nome, tipo_da_parada=tipo, cidade=cidade,
            pais=pais or CIDADES.get(cidade, (0, 0, "-"))[2], id_lugar=None if lugar is None else lugar.id, origem_da_hospedagem=origem,
        )

    def hotel(self, cidade, nome=None, lugar=None, origem="sugerida"):
        nome = nome or f"Hotel {cidade}"
        return self.parada(1, nome, cidade, "hospedagem", lugar or self.lugar(nome, cidade), origem)

    def dias(self, cidades_por_dia, hoteis=None):
        """Um dia por cidade, com duas atrações localizadas. `hoteis`: {número do dia: parada de hospedagem}."""

        resultado = []
        for numero, cidade in enumerate(cidades_por_dia, start=1):
            paradas = [
                self.parada(ordem, f"Atração {numero}.{ordem}", cidade, lugar=self.lugar(f"A{numero}{ordem}", cidade, ordem / 1000))
                for ordem in (2, 3)
            ]
            if hoteis and numero in hoteis:
                paradas.insert(0, hoteis[numero])
            resultado.append(DiaDoPlano(numero, paradas))
        return resultado


def dias_de(roteiro=V8):
    return [cidade for cidade, quantidade in roteiro for _ in range(quantidade)]


def v8(hoteis_nos_dias=(1, 4, 6, 7)):
    m = Mundo()
    cidades = dias_de()
    return m, m.dias(cidades, {n: m.hotel(cidades[n - 1]) for n in hoteis_nos_dias})


def lista(dias, m, dest):
    return [(h.parada.nome, list(h.dias)) for h in _hospedagens(dias, m.lugares, dest)]


def planos(dias, m, dest, chegada=None, saida=None):
    if "destinos" in inspect.signature(planejar_dias).parameters:
        return planejar_dias(dias, m.lugares, chegada, saida, dest)
    return planejar_dias(dias, m.lugares, chegada, saida)


def hotel_do_dia(plano):
    return None if plano.hospedagem is None else plano.hospedagem.parada.nome_da_parada


def faltantes(dias, dest):
    from app.servicos.blocos_de_destino import blocos_sem_hospedagem, calcular_blocos

    return [(b.destino.cidade, list(b.dias)) for b in blocos_sem_hospedagem(dias, calcular_blocos(dias, dest))]


def test_H01_um_hotel_por_cidade():
    m, dias = v8()
    assert lista(dias, m, destinos()) == [
        ("Hotel Roma", [1, 2, 3]), ("Hotel Bruxelles", [4, 5]), ("Hotel Bruges", [6]), ("Hotel Amsterdam", [7, 8])
    ]
    assert [h.destino.cidade for h in _hospedagens(dias, m.lugares, destinos())] == ["Roma", "Bruxelles", "Bruges", "Amsterdam"]


def test_H02_viagem_real_sem_hotel_em_bruxelles():
    m, dias = v8((1, 6, 7))
    assert lista(dias, m, destinos()) == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruges", [6]), ("Hotel Amsterdam", [7, 8])]
    p = planos(dias, m, destinos())
    assert [hotel_do_dia(p[n]) for n in range(1, 9)] == ["Hotel Roma"] * 3 + [None, None, "Hotel Bruges"] + ["Hotel Amsterdam"] * 2


def test_H03_so_o_hotel_de_roma():
    m, dias = v8((1,))
    assert lista(dias, m, destinos()) == [("Hotel Roma", [1, 2, 3])]
    assert [hotel_do_dia(planos(dias, m, destinos())[n]) for n in range(4, 9)] == [None] * 5


def test_H04_bruges_nao_herda_bruxelles_mesmo_a_menos_de_100km():
    m, dias = v8((1, 4, 7))
    p = planos(dias, m, destinos())
    assert lista(dias, m, destinos())[1] == ("Hotel Bruxelles", [4, 5])
    assert hotel_do_dia(p[6]) is None and p[6].retorno is None


def test_H05_dia_so_de_deslocamento_nunca_mostra_o_hotel_anterior():
    m, dias = v8((1,))
    dias[3] = DiaDoPlano(4, [m.parada(1, "Deslocamento até Bruxelles", "Bruxelles", "deslocamento")])
    assert hotel_do_dia(planos(dias, m, destinos())[4]) is None


def test_H06_D2_mesmo_hotel_em_destinos_contiguos_e_um_item():
    m = Mundo()
    cidades = ["Bruxelles", "Bruxelles", "Bruges", "Amsterdam"]
    unico = m.lugar("Hotel Unico", "Bruxelles")
    dias = m.dias(cidades, {1: m.hotel("Bruxelles", "Hotel Unico", unico), 3: m.hotel("Bruges", "Hotel Unico", unico)})
    dest = destinos((("Bruxelles", 2), ("Bruges", 1), ("Amsterdam", 1)))
    assert lista(dias, m, dest) == [("Hotel Unico", [1, 2, 3])]


def test_H07_mesmo_nome_sem_lugar_em_cidades_diferentes_nao_une():
    m = Mundo()
    dias = m.dias(["Bruxelles", "Bruges"], {
        1: m.parada(1, "Ibis", "Bruxelles", "hospedagem"), 2: m.parada(1, "Ibis", "Bruges", "hospedagem"),
    })
    assert [d for _, d in lista(dias, m, destinos((("Bruxelles", 1), ("Bruges", 1))))] == [[1], [2]]


def test_H08_mesmo_hotel_repetido_no_bloco_e_um_item():
    m = Mundo()
    unico = m.lugar("Hotel Roma", "Roma")
    dias = m.dias(["Roma"] * 3, {n: m.hotel("Roma", lugar=unico) for n in (1, 2, 3)})
    assert lista(dias, m, destinos((("Roma", 3),))) == [("Hotel Roma", [1, 2, 3])]


def test_H09_ida_e_volta_gera_tres_periodos():
    m = Mundo()
    unico = m.lugar("Hotel Roma", "Roma")
    roteiro = (("Roma", 2), ("Bruxelles", 2), ("Roma", 2))
    dias = m.dias(dias_de(roteiro), {1: m.hotel("Roma", lugar=unico), 3: m.hotel("Bruxelles"), 5: m.hotel("Roma", lugar=unico)})
    assert lista(dias, m, destinos(roteiro)) == [("Hotel Roma", [1, 2]), ("Hotel Bruxelles", [3, 4]), ("Hotel Roma", [5, 6])]


def test_H10_cidade_unica_hotel_no_primeiro_dia_vale_para_todos():
    m = Mundo()
    dias = m.dias(["Roma"] * 4, {1: m.hotel("Roma")})
    assert lista(dias, m, destinos((("Roma", 4),))) == [("Hotel Roma", [1, 2, 3, 4])]
    p = planos(dias, m, destinos((("Roma", 4),)))
    assert [hotel_do_dia(p[n]) for n in range(1, 5)] == ["Hotel Roma"] * 4


def test_H10b_sem_destinos_mantem_a_heranca_antiga():
    m = Mundo()
    dias = m.dias(["Roma"] * 3, {1: m.hotel("Roma")})
    assert lista(dias, m, []) == [("Hotel Roma", [1, 2, 3])]


def test_H11_bate_volta_no_mesmo_bloco_mantem_o_hotel_na_lista():
    m = Mundo()
    dias = m.dias(["Roma", "Florença", "Roma"], {1: m.hotel("Roma")})
    dest = destinos((("Roma", 3),))
    assert lista(dias, m, dest) == [("Hotel Roma", [1, 2, 3])]
    p = planos(dias, m, dest)
    assert p[2].hospedagem_distante and hotel_do_dia(p[3]) == "Hotel Roma"
    assert faltantes(dias, dest) == []


def test_H12_sem_quantidade_de_dias_usa_a_cidade_das_paradas():
    m, dias = v8((1, 6, 7))
    dest = destinos(com_dias=False)
    assert lista(dias, m, dest) == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruges", [6]), ("Hotel Amsterdam", [7, 8])]
    assert faltantes(dias, dest) == [("Bruxelles", [4, 5])]


def test_H13a_destino_gravado_como_pais_com_soma_que_fecha():
    m, dias = v8((1, 6, 7))
    dest = destinos()
    dest[1].cidade, dest[1].nome_destino = None, "Bélgica"
    assert lista(dias, m, dest)[0] == ("Hotel Roma", [1, 2, 3])
    assert [hotel_do_dia(planos(dias, m, dest)[n]) for n in (4, 5)] == [None, None]


def test_H13b_grafia_diferente_com_soma_que_fecha():
    m, dias = v8()
    for dia in dias[3:5]:
        for parada in dia.paradas:
            parada.cidade = "Bruxelas"
    assert lista(dias, m, destinos())[1] == ("Hotel Bruxelles", [4, 5])
    assert faltantes(dias, destinos()) == []


def test_H13c_grafia_diferente_e_soma_que_nao_fecha():
    """Caminho 2 (cidade das paradas): paradas em "Bruxelas" com destino "Bruxelles" não podem herdar o hotel de Roma."""

    m, dias = v8((1, 6, 7))
    for dia in dias[3:5]:
        for parada in dia.paradas:
            parada.cidade = "Bruxelas"
    p = planos(dias, m, destinos(com_dias=False))
    assert lista(dias, m, destinos(com_dias=False))[0] == ("Hotel Roma", [1, 2, 3])
    assert [hotel_do_dia(p[n]) for n in (4, 5)] == [None, None]


def test_H14_dia_de_troca_sai_do_antigo_e_termina_no_novo():
    m, dias = v8()
    p = planos(dias, m, destinos())
    assert p[6].origem.nome == "Hotel Bruxelles" and p[6].destino.nome == "Hotel Bruges"
    assert p[6].fim_motivo == "termina_na_hospedagem"


def test_H15_ultimo_dia_em_outra_cidade_nao_usa_o_hotel_anterior():
    m = Mundo()
    dias = m.dias(["Bruxelles", "Bruxelles", "Bruges"], {1: m.hotel("Bruxelles")})
    dest = destinos((("Bruxelles", 2), ("Bruges", 1)))
    assert hotel_do_dia(planos(dias, m, dest)[3]) is None
    assert lista(dias, m, dest) == [("Hotel Bruxelles", [1, 2])]
    assert faltantes(dias, dest) == []  # sem pernoite no último dia: não é "falta"


def test_H15b_aviso_do_ultimo_dia_sem_pernoite():
    """O último dia em outra cidade não tem pernoite: pedir "inclua o hotel" ali seria um aviso errado."""

    m = Mundo()
    dias = m.dias(["Roma", "Roma", "Amsterdam"], {1: m.hotel("Roma")})
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None, antecedencia_da_saida_em_minutos=None)
    dest = destinos((("Roma", 2), ("Amsterdam", 1)))
    contexto = construir_contexto(dias, m.lugares, viagem, dest)
    assert not any("Sem hospedagem" in aviso for aviso in contexto.avisos_do_dia(contexto.planos[3]))


def test_H16_aeroporto_de_saida_perto_continua_sendo_o_destino():
    m, dias = v8()
    p = planos(dias, m, destinos(), saida=m.lugar("Schiphol", "Amsterdam", -0.05))
    assert p[8].fim_motivo == "termina_no_aeroporto" and p[8].origem.nome == "Hotel Amsterdam"


def test_H17_aeroporto_de_saida_longe_nao_vira_ponta():
    m, dias = v8()
    p = planos(dias, m, destinos(), saida=m.lugar("Fiumicino", "Roma"))
    assert p[8].fim_motivo != "termina_no_aeroporto" and p[8].destino.nome == "Hotel Amsterdam" and p[8].saida_distante


def test_H18_hotel_sem_coordenada_nao_recorre_a_outro_bloco():
    m = Mundo()
    sem = m.lugar("Hotel Fantasma", "Bruxelles", sem_coordenada=True)
    dias = m.dias(["Roma", "Bruxelles", "Bruxelles"], {1: m.hotel("Roma"), 2: m.hotel("Bruxelles", "Hotel Fantasma", sem)})
    dest = destinos((("Roma", 1), ("Bruxelles", 2)))
    p = planos(dias, m, dest)
    assert [hotel_do_dia(p[n]) for n in (2, 3)] == [None, None]
    assert lista(dias, m, dest) == [("Hotel Roma", [1]), ("Hotel Fantasma", [2, 3])]
    assert faltantes(dias, dest) == []


def test_H19_lista_e_dia_a_dia_concordam():
    for hoteis in ((1, 4, 6, 7), (1, 6, 7), (1,), (4,), (7,), ()):
        m, dias = v8(hoteis)
        por_dia = {n: nome for nome, numeros in lista(dias, m, destinos()) for n in numeros}
        p = planos(dias, m, destinos())
        assert {n: hotel_do_dia(p[n]) for n in range(1, 9)} == {n: por_dia.get(n) for n in range(1, 9)}, hoteis


def test_H20_hotel_so_no_segundo_dia_do_bloco_vale_desde_o_inicio():
    m = Mundo()
    dias = m.dias(["Roma", "Bruxelles", "Bruxelles"], {1: m.hotel("Roma"), 3: m.hotel("Bruxelles")})
    dest = destinos((("Roma", 1), ("Bruxelles", 2)))
    assert lista(dias, m, dest) == [("Hotel Roma", [1]), ("Hotel Bruxelles", [2, 3])]


def test_H21_blocos_sem_hospedagem():
    m, dias = v8((1, 6, 7))
    assert faltantes(dias, destinos()) == [("Bruxelles", [4, 5])]
    assert faltantes(v8()[1], destinos()) == []


def test_H22_check_in_deslocado_para_a_vespera_pertence_ao_destino_seguinte():
    m, dias = v8((1, 6, 7))
    dias[2].paradas.append(m.hotel("Bruxelles"))
    dias[2].paradas[-1].ordem_no_dia = 9
    assert lista(dias, m, destinos())[:2] == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruxelles", [4, 5])]
    assert hotel_do_dia(planos(dias, m, destinos())[3]) == "Hotel Roma"
    assert faltantes(dias, destinos()) == []


# ---------- rodada final (B1 da revisão de código): check-in deslocado em outra grafia ----------

import pytest


def _check_in_na_vespera(grafia, sem_coordenada=False, com_dias=True):
    m, dias = v8((1, 6, 7))
    lugar = m.lugar(f"Hotel {grafia}", "Bruxelles", sem_coordenada=sem_coordenada)
    dias[2].paradas.append(m.parada(9, f"Hotel {grafia}", grafia, "hospedagem", lugar, "sugerida", pais="Bélgica"))
    return m, dias, destinos(com_dias=com_dias)


@pytest.mark.parametrize("grafia", ["Bruxelles", "Bruxelas", "Brussel"])
def test_H23_check_in_na_vespera_pertence_a_bruxelles(grafia):
    m, dias, dest = _check_in_na_vespera(grafia)
    assert lista(dias, m, dest)[:2] == [("Hotel Roma", [1, 2, 3]), (f"Hotel {grafia}", [4, 5])]
    p = planos(dias, m, dest)
    assert [hotel_do_dia(p[n]) for n in (3, 4, 5)] == ["Hotel Roma", f"Hotel {grafia}", f"Hotel {grafia}"]
    from app.servicos.blocos_de_destino import blocos_sem_hospedagem, calcular_blocos

    assert blocos_sem_hospedagem(dias, calcular_blocos(dias, dest, m.lugares)) == []


def test_H24_municipio_vizinho_no_ultimo_dia_do_bloco_fica_em_roma():
    m, dias = v8((6, 7))
    lugar = m.lugar("Hotel Fiumicino", "Roma", desvio=-0.15)
    dias[2].paradas.append(m.parada(9, "Hotel Fiumicino", "Fiumicino", "hospedagem", lugar, "sugerida", pais="Itália"))
    assert lista(dias, m, destinos())[0] == ("Hotel Fiumicino", [1, 2, 3])


# ---------- troca de hotel pelo assistente (H-20) ----------


def _troca_pelo_assistente(variante, grafia="Bruxelles", dia=None):
    from app.ia.composto import hospedagem as composto

    m, dias = v8((1, 4, 6, 7) if variante == "com_hotel_em_bruxelles" else (1, 6, 7))
    if variante == "check_in_na_vespera":
        dias[2].paradas.append(m.parada(9, "Hotel Bxl", grafia, "hospedagem", m.lugar("Hotel Bxl", "Bruxelles"), "informada", pais="Bélgica"))
    else:
        dias[2].paradas.append(m.parada(9, "Jantar", "Bruxelles", "alimentacao", m.lugar("Jantar", "Bruxelles"), pais="Bélgica"))
    estado = SimpleNamespace(
        destinos=destinos(),
        aeroportos=(),
        proposta=SimpleNamespace(dias=[
            SimpleNamespace(id=uuid.uuid4(), numero_do_dia=d.numero_do_dia, paradas=[
                SimpleNamespace(**vars(p), lugar=m.lugares.get(p.id_lugar), hora_de_inicio=None, hora_de_fim=None) for p in d.paradas
            ])
            for d in dias
        ]),
    )
    candidato = SimpleNamespace(nome="Hotel Novo", cidade="Bruxelles", pais="Bélgica", latitude=50.85, longitude=4.35, id_google="g-novo")
    resultado = composto._planejar_hospedagem(estado, SimpleNamespace(numero_do_dia=dia, categoria="hotel"), candidato)
    operacao = resultado[0][0] if isinstance(resultado[0], (list, tuple)) else resultado[0]
    return operacao.nome_da_parada  # parada que seria trocada (None = hotel novo)


@pytest.mark.parametrize("variante", ["check_in_na_vespera", "atividade_na_vespera", "com_hotel_em_bruxelles"])
def test_H25_pedido_de_hotel_em_bruxelles_nunca_troca_o_de_roma(variante):
    assert _troca_pelo_assistente(variante) != "Hotel Roma"


@pytest.mark.parametrize("grafia", ["Bruxelles", "Brussel"])
def test_H26_troca_no_dia_4_atinge_o_hotel_do_check_in_da_vespera(grafia):
    assert _troca_pelo_assistente("check_in_na_vespera", grafia, dia=4) == "Hotel Bxl"
