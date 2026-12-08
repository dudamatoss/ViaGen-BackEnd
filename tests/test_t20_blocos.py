"""Tarefa 20: hospedagem por bloco de destino (leitura e rota do dia). Puro: sem banco e sem rede."""

import asyncio
import uuid
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.servicos.blocos_de_destino import blocos_sem_hospedagem, calcular_blocos
from app.servicos.hospedagem_do_dia import AVISO_SEM_HOSPEDAGEM, DiaDoPlano, construir_contexto, planejar_dias
from app.servicos.roteiro_completo import _hospedagens
from tests.test_desempenho_consultas import _CONTA, _PROPOSTA, _VIAGEM
from tests.test_desempenho_consultas import _roteiro as _leitura_do_roteiro

COORDENADAS = {
    "Roma": ("41.900000", "12.500000", "Itália"),
    "Bruxelles": ("50.850000", "4.350000", "Bélgica"),
    "Bruges": ("51.210000", "3.220000", "Bélgica"),
    "Amsterdam": ("52.370000", "4.900000", "Países Baixos"),
}
V8 = ["Roma", "Roma", "Roma", "Bruxelles", "Bruxelles", "Bruges", "Amsterdam", "Amsterdam"]


def _destino(ordem, cidade, dias, pais=None):
    return SimpleNamespace(
        id=uuid.uuid4(), ordem_do_destino=ordem, nome_destino=cidade, cidade=cidade, quantidade_de_dias=dias,
        pais=pais if pais is not None else COORDENADAS.get(cidade, (None, None, None))[2], id_google_cidade=None,
    )


def _destinos_v8():
    return [_destino(1, "Roma", 3), _destino(2, "Bruxelles", 2), _destino(3, "Bruges", 1), _destino(4, "Amsterdam", 2)]


def _lugar(nome, cidade, desvio=0.0):
    latitude, longitude, _pais = COORDENADAS[cidade]
    return SimpleNamespace(
        id=uuid.uuid4(), nome_do_lugar=nome, endereco_completo=None, id_google=f"g-{nome}", cidade=cidade, pais=None,
        latitude=Decimal(latitude) + Decimal(str(desvio)), longitude=Decimal(longitude),
    )


def _parada(ordem, nome, cidade, tipo="atracao", lugar=None):
    return SimpleNamespace(
        id=uuid.uuid4(), ordem_no_dia=ordem, nome_da_parada=nome, cidade=cidade, pais=COORDENADAS[cidade][2],
        tipo_da_parada=tipo, id_lugar=None if lugar is None else lugar.id, origem_da_hospedagem=None,
    )


def _roteiro(cidades, hoteis):
    """`hoteis`: {dia: cidade do hotel}. Cada dia tem duas atividades localizadas na cidade dele."""

    lugares, dias = {}, []
    for numero, cidade in enumerate(cidades, start=1):
        paradas = []
        if numero in hoteis:
            hotel = _lugar(f"Hotel {hoteis[numero]}", hoteis[numero], 0.001)
            lugares[hotel.id] = hotel
            paradas.append(_parada(1, hotel.nome_do_lugar, hoteis[numero], "hospedagem", hotel))
        for ordem, desvio in ((2, 0.01), (3, 0.02)):
            lugar = _lugar(f"A{numero}-{ordem}", cidade, desvio)
            lugares[lugar.id] = lugar
            paradas.append(_parada(ordem, lugar.nome_do_lugar, cidade, "atracao", lugar))
        dias.append(DiaDoPlano(numero, paradas))
    return dias, lugares


def _periodos(dias, lugares, destinos):
    return [(h.parada.nome, h.dias) for h in _hospedagens(dias, lugares, destinos)]


def _hoteis_dos_dias(planos):
    return {n: (p.hospedagem.ponto.nome if p.hospedagem else None) for n, p in planos.items()}


def _viagem(chegada=None, saida=None):
    return SimpleNamespace(id_lugar_aeroporto_chegada=chegada, id_lugar_aeroporto_saida=saida)


def test_um_hotel_por_cidade_cada_um_nos_seus_dias():
    dias, lugares = _roteiro(V8, {1: "Roma", 4: "Bruxelles", 6: "Bruges", 7: "Amsterdam"})
    assert _periodos(dias, lugares, _destinos_v8()) == [
        ("Hotel Roma", [1, 2, 3]), ("Hotel Bruxelles", [4, 5]), ("Hotel Bruges", [6]), ("Hotel Amsterdam", [7, 8]),
    ]
    assert [h.destino.cidade for h in _hospedagens(dias, lugares, _destinos_v8())] == ["Roma", "Bruxelles", "Bruges", "Amsterdam"]


def test_caso_relatado_sem_hotel_em_bruxelas_nao_estende_o_de_roma():
    dias, lugares = _roteiro(V8, {1: "Roma", 6: "Bruges", 7: "Amsterdam"})
    destinos = _destinos_v8()
    assert _periodos(dias, lugares, destinos) == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruges", [6]), ("Hotel Amsterdam", [7, 8])]
    contexto = construir_contexto(dias, lugares, _viagem(), destinos)
    assert _hoteis_dos_dias(contexto.planos)[4] is None and _hoteis_dos_dias(contexto.planos)[5] is None
    assert [(b.destino.cidade, b.dias) for b in contexto.sem_hospedagem] == [("Bruxelles", (4, 5))]
    for numero in (4, 5):
        assert contexto.avisos_do_dia(contexto.planos[numero]).count(AVISO_SEM_HOSPEDAGEM) == 1
    assert AVISO_SEM_HOSPEDAGEM not in contexto.avisos_do_dia(contexto.planos[3])


def test_cidade_a_menos_de_100_km_nao_herda_o_hotel():
    dias, lugares = _roteiro(V8, {1: "Roma", 4: "Bruxelles", 7: "Amsterdam"})
    planos = planejar_dias(dias, lugares, destinos=_destinos_v8())
    assert planos[6].hospedagem is None
    assert planos[6].origem.nome == "Hotel Bruxelles"  # sai de onde dormiu
    assert planos[6].destino.tipo == "atividade" and planos[6].retorno is None
    assert _periodos(dias, lugares, _destinos_v8())[1] == ("Hotel Bruxelles", [4, 5])


def test_dia_so_com_deslocamento_nunca_mostra_o_hotel_da_cidade_anterior():
    dias, lugares = _roteiro(V8, {1: "Roma"})
    dias[3] = DiaDoPlano(4, [_parada(1, "Deslocamento até Bruxelles", "Bruxelles", "deslocamento")])
    assert planejar_dias(dias, lugares, destinos=_destinos_v8())[4].hospedagem is None


def test_dia_de_troca_sai_do_antigo_e_termina_no_novo():
    dias, lugares = _roteiro(V8, {1: "Roma", 4: "Bruxelles", 6: "Bruges", 7: "Amsterdam"})
    planos = planejar_dias(dias, lugares, destinos=_destinos_v8())
    assert planos[6].origem.nome == "Hotel Bruxelles" and planos[6].destino.nome == "Hotel Bruges"
    assert planos[6].fim_motivo == "termina_na_hospedagem"


def test_check_in_gravado_na_vespera_pertence_a_cidade_seguinte():
    dias, lugares = _roteiro(V8, {1: "Roma", 3: "Bruxelles", 6: "Bruges", 7: "Amsterdam"})
    destinos = _destinos_v8()
    assert _periodos(dias, lugares, destinos)[:2] == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruxelles", [4, 5])]
    assert _hoteis_dos_dias(planejar_dias(dias, lugares, destinos=destinos))[3] == "Hotel Roma"


def test_sem_quantidade_de_dias_o_bloco_vem_da_cidade_das_paradas():
    dias, lugares = _roteiro(V8, {1: "Roma", 6: "Bruges", 7: "Amsterdam"})
    destinos = _destinos_v8()
    for destino in destinos:
        destino.quantidade_de_dias = None
    assert _periodos(dias, lugares, destinos)[0] == ("Hotel Roma", [1, 2, 3])


def test_destino_gravado_como_pais_usa_a_ordem_e_os_dias():
    dias, lugares = _roteiro(V8[:5], {1: "Roma", 4: "Bruxelles"})
    belgica = SimpleNamespace(
        id=uuid.uuid4(), ordem_do_destino=2, nome_destino="Bélgica", cidade=None, quantidade_de_dias=2, pais="Bélgica", id_google_cidade=None
    )
    itens = _hospedagens(dias, lugares, [_destino(1, "Roma", 3), belgica])
    assert [(h.parada.nome, h.dias) for h in itens] == [("Hotel Roma", [1, 2, 3]), ("Hotel Bruxelles", [4, 5])]
    assert itens[1].destino.nome_destino == "Bélgica"


def test_ida_e_volta_gera_tres_periodos():
    cidades = ["Roma", "Bruxelles", "Roma"]
    dias, lugares = _roteiro(cidades, {1: "Roma", 2: "Bruxelles", 3: "Roma"})
    destinos = [_destino(i + 1, c, 1) for i, c in enumerate(cidades)]
    assert [dias_ for _n, dias_ in _periodos(dias, lugares, destinos)] == [[1], [2], [3]]


def test_mesmo_hotel_com_parada_em_dois_blocos_contiguos_e_um_item_so():
    dias, lugares = _roteiro(["Bruxelles", "Bruxelles", "Bruges", "Bruges"], {1: "Bruxelles"})
    original = dias[0].paradas[0]
    repetida = _parada(1, original.nome_da_parada, "Bruxelles", "hospedagem")
    repetida.id_lugar = original.id_lugar
    dias[2] = DiaDoPlano(3, [repetida, *dias[2].paradas])
    destinos = [_destino(1, "Bruxelles", 2), _destino(2, "Bruges", 2)]
    assert _periodos(dias, lugares, destinos) == [("Hotel Bruxelles", [1, 2, 3, 4])]


def test_hotel_so_no_primeiro_de_dois_destinos_contiguos_o_segundo_fica_sem():
    dias, lugares = _roteiro(["Bruxelles", "Bruxelles", "Bruges", "Bruges"], {1: "Bruxelles"})
    destinos = [_destino(1, "Bruxelles", 2), _destino(2, "Bruges", 2)]
    assert _periodos(dias, lugares, destinos) == [("Hotel Bruxelles", [1, 2])]
    assert [b.dias for b in blocos_sem_hospedagem(dias, calcular_blocos(dias, destinos))] == [(3, 4)]


def test_ultimo_bloco_sem_pernoite_nao_conta_como_sem_hotel():
    dias, lugares = _roteiro(["Roma", "Roma", "Amsterdam"], {1: "Roma"})
    destinos = [_destino(1, "Roma", 2), _destino(2, "Amsterdam", 1)]
    assert blocos_sem_hospedagem(dias, calcular_blocos(dias, destinos)) == []
    assert planejar_dias(dias, lugares, destinos=destinos)[3].hospedagem is None


def test_cidade_unica_com_hotel_no_dia_1_vale_todos_os_dias():
    dias, lugares = _roteiro(["Roma"] * 4, {1: "Roma"})
    assert _periodos(dias, lugares, [_destino(1, "Roma", 4)]) == [("Hotel Roma", [1, 2, 3, 4])]
    assert set(_hoteis_dos_dias(planejar_dias(dias, lugares, destinos=[_destino(1, "Roma", 4)])).values()) == {"Hotel Roma"}


@pytest.mark.parametrize("cidade_do_aeroporto, longe", [("Amsterdam", False), ("Roma", True)])
def test_aeroporto_de_saida_so_e_ponta_quando_perto(cidade_do_aeroporto, longe):
    dias, lugares = _roteiro(["Amsterdam", "Amsterdam"], {1: "Amsterdam"})
    aeroporto = _lugar("Aeroporto", cidade_do_aeroporto, 0.05)
    lugares[aeroporto.id] = aeroporto
    contexto = construir_contexto(dias, lugares, _viagem(saida=aeroporto.id), [_destino(1, "Amsterdam", 2)])
    ultimo = contexto.planos[2]
    assert ultimo.saida_distante is longe
    assert ultimo.destino.tipo == ("hospedagem" if longe else "aeroporto_de_saida")
    assert any("longe" in aviso for aviso in contexto.avisos_do_dia(ultimo)) is longe


@pytest.mark.parametrize("cidade, vira_outro_bloco", [("Bruxelas", True), ("Tivoli", False)])
def test_sem_soma_grafia_proxima_e_outro_destino_mas_bate_volta_nao(cidade, vira_outro_bloco):
    dias, lugares = _roteiro(["Roma", "Roma", "Bruxelles"], {1: "Roma"})
    for parada in dias[2].paradas:
        parada.cidade = cidade
        parada.pais = "Bélgica" if vira_outro_bloco else "Itália"
    destinos = [_destino(1, "Roma", None), _destino(2, "Bruxelles", None)]
    assert len(calcular_blocos(dias, destinos).blocos) == (2 if vira_outro_bloco else 1)


def test_contagem_de_dias_prevalece_sobre_atividade_levada_para_outra_cidade():
    dias, lugares = _roteiro(["Bruxelles", "Bruges"], {1: "Bruxelles"})
    assert _periodos(dias, lugares, [_destino(1, "Bruxelles", 2)]) == [("Hotel Bruxelles", [1, 2])]


def test_GET_do_roteiro_com_destino_sem_hotel_nao_grava_nem_chama_o_google(monkeypatch):
    """B1: o serviço real da leitura. Qualquer saída HTTP ou escrita na sessão ou nos repositórios falha."""

    saidas = []

    async def sem_rede(*_a, **_k):
        saidas.append(1)
        raise AssertionError("o GET nao pode sair para a rede")

    monkeypatch.setattr(httpx.AsyncClient, "send", sem_rede)
    servico, repositorios = _leitura_do_roteiro(4)
    base = servico._destinos.listar.return_value[0]
    destinos = [_destino(1, base.cidade or base.nome_destino, 2), _destino(2, "Bruxelles", 2)]
    for destino in destinos:
        destino.sigla_do_pais = None
    servico._destinos.listar.return_value = destinos

    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    assert roteiro.destinos_sem_hospedagem and saidas == []
    for repositorio in repositorios:
        chamados = {nome.split(".")[0] for nome, _a, _k in repositorio.mock_calls}
        assert not chamados & {"adicionar", "atualizar", "excluir", "gravar", "remover"}
    for escrita in ("add", "commit", "flush", "delete"):
        assert not getattr(servico._sessao, escrita).called


@pytest.mark.parametrize("grafia", ["Bruxelles", "Bruxelas", "Brussel"])
@pytest.mark.parametrize("soma_fecha", [True, False])
def test_check_in_da_vespera_em_outra_grafia_pertence_a_bruxelas(grafia, soma_fecha):
    """Revisão B1: "Brussel" não passa pela grafia; a coordenada decide."""

    dias, lugares = _roteiro(V8, {1: "Roma", 3: "Bruxelles", 6: "Bruges", 7: "Amsterdam"})
    hotel = next(p for p in dias[2].paradas if p.tipo_da_parada == "hospedagem")
    hotel.cidade, hotel.nome_da_parada = grafia, "Hotel Bxl"
    destinos = _destinos_v8()
    if not soma_fecha:
        for destino in destinos:
            destino.quantidade_de_dias = None
    contexto = construir_contexto(dias, lugares, _viagem(), destinos)
    assert _periodos(dias, lugares, destinos)[:2] == [("Hotel Roma", [1, 2, 3]), ("Hotel Bxl", [4, 5])]
    assert contexto.sem_hospedagem == ()
    assert _hoteis_dos_dias(contexto.planos)[3] == "Hotel Roma"
    assert _hoteis_dos_dias(contexto.planos)[4] == "Hotel Bxl"


def test_hotel_vizinho_no_ultimo_dia_do_bloco_continua_no_bloco_atual():
    """A coordenada só muda o bloco quando o hotel está longe do atual E perto do seguinte."""

    dias, lugares = _roteiro(["Roma", "Roma", "Bruxelles"], {2: "Roma"})
    hotel = next(p for p in dias[1].paradas if p.tipo_da_parada == "hospedagem")
    hotel.cidade = "Fiumicino"
    destinos = [_destino(1, "Roma", 2), _destino(2, "Bruxelles", 1)]
    assert _periodos(dias, lugares, destinos) == [("Hotel Roma", [1, 2])]


@pytest.mark.parametrize("ancorado", [True, False])
def test_candidato_da_geracao_leva_a_coordenada_das_paradas_ancoradas(ancorado):
    """T3: na geração a coordenada vem das âncoras; "Brussel" na véspera pertence a Bruxelas quando há coordenada."""

    from app.ia.hospedagem_da_geracao import _com_lugar
    from app.mapas.texto import normalizar

    dias, lugares = _roteiro(V8[:5], {1: "Roma", 3: "Bruxelles"})
    hotel = next(p for p in dias[2].paradas if p.tipo_da_parada == "hospedagem")
    hotel.cidade = "Brussel"
    ancoradas = {
        (d.numero_do_dia, normalizar(p.nome_da_parada)): lugares[p.id_lugar]
        for d in dias
        for p in d.paradas
        if ancorado
    }
    localizados = _com_lugar(dias, ancoradas)
    blocos = calcular_blocos(localizados, [_destino(1, "Roma", 3), _destino(2, "Bruxelles", 2)])
    parada = next(p for p in localizados[2].paradas if p.tipo_da_parada == "hospedagem")
    assert blocos.da_hospedagem(parada, 3) == (1 if ancorado else 0)
