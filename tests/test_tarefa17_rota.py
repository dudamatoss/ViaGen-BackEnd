"""Tarefa 17, BE-1: hotel único (`mesmo_hotel`), aeroporto de chegada como ponta do dia 1, assinatura da rota, leitura segura
(`calculado`/`sem_dados`/`desatualizado`), dias afetados e recálculo só do que mudou.

Tudo sem banco e com o Google MOCKADO (as chamadas são contadas). Nenhuma chamada paga.
"""

import asyncio
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.erros import AcaoIndisponivel, CalculoDeRotaRecusado, ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.esquemas.deslocamento import PedidoDoDia
from app.mapas.deslocamento import TrechoMedido
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao
from app.servicos.hospedagem_do_dia import (
    DiaDoPlano,
    assinatura_do_trecho,
    construir_contexto,
    mesmo_hotel,
    normalizar_nome,
    planejar_dias,
)
from app.servicos.roteiro_completo import _dia, _hospedagens
from app.servicos.situacao_do_roteiro import (
    situacao_do_extra,
    situacao_dos_deslocamentos_entre_paradas,
)
from tests.test_deslocamento import _CONTA, _PROPOSTA, _VIAGEM, _configuracao
from tests.test_deslocamento import _servico as _servico_de_deslocamento
from tests.test_tarefa12_hospedagem_aeroportos import (
    _lugar,
    _lugar_orm,
    _mapa,
    _medir_com,
    _parada,
    _parada_orm,
)


def _hotel_paris(dia, ordem, lugar=None, nome="Hôtel Regina Louvre"):
    return _parada(ordem, nome, "hospedagem", lugar, cidade="Paris", origem="sugerida")


# ---------- hotel único: uma regra nas três camadas ----------


def test_paris_hotel_com_lugar_nos_dias_1_a_3_e_sem_lugar_no_dia_4_vira_uma_entrada():
    """Caso real: id_lugar nos dias 1-3 e nulo no dia 4, mesmo nome. Antes saíam duas linhas ("Dias 1 a 3" e "Dia 4")."""

    regina = _lugar("Hôtel Regina Louvre", "48.8636", "2.3318", cidade="Paris")
    a = _lugar("A", "48.86", "2.33", cidade="Paris")
    dias = [DiaDoPlano(n, [_hotel_paris(n, 1, regina), _parada(2, "A", lugar=a, cidade="Paris")]) for n in (1, 2, 3)]
    dias.append(DiaDoPlano(4, [_hotel_paris(4, 1, None), _parada(2, "A", lugar=a, cidade="Paris")]))

    itens = _hospedagens(dias, _mapa(regina, a), [])

    assert [(i.parada.nome, i.dias) for i in itens] == [("Hôtel Regina Louvre", [1, 2, 3, 4])]
    assert itens[0].lugar is not None  # a 1ª ocorrência (com lugar) representa o período
    # nada é fundido nem apagado: as 4 paradas de hospedagem continuam existindo
    assert sum(1 for d in dias for p in d.paradas if p.tipo_da_parada == "hospedagem") == 4


def test_mesmo_hotel_com_acento_diferente_sem_lugar_e_o_mesmo():
    a, b = _parada(1, "Hôtel Regina Louvre", "hospedagem", cidade="Paris"), _parada(1, "Hotel  Regina-Louvre", "hospedagem", cidade="Paris")
    assert normalizar_nome("Hôtel  Regina-Louvre!") == "hotel regina louvre"
    assert mesmo_hotel(a, b)


def test_dois_lugares_diferentes_com_o_mesmo_nome_nao_sao_o_mesmo_hotel():
    h1, h2 = _lugar("Ibis Paris", "48.80", "2.30", cidade="Paris"), _lugar("Ibis Paris", "48.90", "2.40", cidade="Paris")
    assert not mesmo_hotel(_parada(1, "Ibis Paris", "hospedagem", h1, cidade="Paris"), _parada(1, "Ibis Paris", "hospedagem", h2, cidade="Paris"))


def test_sem_lugar_com_mesmo_nome_em_cidades_diferentes_nao_junta():
    assert not mesmo_hotel(_parada(1, "Hotel Central", "hospedagem", cidade="Paris"), _parada(1, "Hotel Central", "hospedagem", cidade="Lyon"))


def test_hotel_a_b_a_continua_em_tres_periodos_com_a_regra_mista():
    h1, h2 = _lugar("Hotel 1", "48.80", "2.30", cidade="Paris"), _lugar("Hotel 2", "48.90", "2.40", cidade="Paris")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1, cidade="Paris")]),
            DiaDoPlano(2, [_parada(1, "Hotel 2", "hospedagem", h2, cidade="Paris")]),
            DiaDoPlano(3, [_parada(1, "Hotel 1", "hospedagem", None, cidade="Paris")])]
    assert [(i.parada.nome, i.dias) for i in _hospedagens(dias, _mapa(h1, h2), [])] == [("Hotel 1", [1]), ("Hotel 2", [2]), ("Hotel 1", [3])]


def test_troca_de_hotel_pelo_assistente_troca_as_duas_paradas_do_mesmo_hotel():
    """A troca usa a MESMA regra: o dia 4 (sem lugar) também troca; o hotel antigo não reaparece."""

    dia_1, dia_4 = uuid.uuid4(), uuid.uuid4()
    regina = uuid.uuid4()

    def alvo(dia, ordem, lugar):
        return ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=ordem, nome_da_parada="Hôtel Regina Louvre", cidade="Paris",
                          pais="França", id_lugar=lugar, hora_de_inicio=None, hora_de_fim=None, tipo_da_parada="hospedagem")

    p1, p4 = alvo(dia_1, 1, regina), alvo(dia_4, 1, None)
    dias = [DiaAlvo(dia_1, 1, date(2026, 12, 1), [p1]), DiaAlvo(dia_4, 4, date(2026, 12, 4), [p4])]
    operacao = OperacaoPlanejada(referencia="x", tipo="definir_hospedagem", entidade="dia", id_do_dia=dia_1, id_da_parada=p1.id, numero_do_dia=1,
                                 nome_novo="Hotel Novo", cidade="Paris", pais="França", id_do_lugar=uuid.uuid4(), explicacao="e", valida=True)

    efeito = aplicar(operacao, dias)

    assert {parada.nome_da_parada for dia in efeito.dias for parada in dia.paradas} == {"Hotel Novo"}
    assert set(efeito.afetados) == {dia_1, dia_4}


# ---------- aeroporto de chegada como ponta do dia 1 ----------


def _rio_com_chegada(*, hotel=True, galeao_coord=True, primeiro_dia_sem_atividade=False):
    galeao = _lugar("Galeão", "-22.81", "-43.25" if galeao_coord else None) if galeao_coord else _lugar("Galeão", None, None)
    hotel_l = _lugar("Hotel Arpoador", "-22.99", "-43.19")
    a, b, c = _lugar("A", "-22.91", "-43.21"), _lugar("B", "-22.95", "-43.21"), _lugar("C", "-22.90", "-43.17")
    paradas1 = ([_parada(1, "Hotel Arpoador", "hospedagem", hotel_l)] if hotel else []) + ([] if primeiro_dia_sem_atividade else [_parada(2, "A", lugar=a), _parada(3, "B", lugar=b)])
    dias = [DiaDoPlano(1, paradas1), DiaDoPlano(2, [_parada(1, "C", lugar=c), _parada(2, "B", lugar=b)])]
    return dias, _mapa(galeao, hotel_l, a, b, c), galeao, hotel_l


def test_dia1_com_chegada_e_hotel_e_aeroporto_hotel_atividades_hotel():
    dias, lugares, galeao, hotel = _rio_com_chegada()
    plano = planejar_dias(dias, lugares, galeao, None)[1]

    assert plano.origem.tipo == "aeroporto_de_chegada" and plano.inicio_motivo == "chega_pelo_aeroporto"
    assert plano.trechos_extras == ["chegada", "ida", "retorno"]
    assert plano.chegada.id_lugar == galeao.id and plano.chegada_hotel.id_lugar == hotel.id
    assert plano.ida.tipo == "hospedagem" and plano.ponto_da_primeira.nome == "A"
    assert plano.fim_motivo == "retorna_a_hospedagem"


def test_dia1_com_chegada_sem_hotel_vai_do_aeroporto_a_primeira_atividade():
    dias, lugares, galeao, _hotel = _rio_com_chegada(hotel=False)
    plano = planejar_dias(dias, lugares, galeao, None)[1]

    assert plano.origem.tipo == "aeroporto_de_chegada" and plano.ida.tipo == "aeroporto_de_chegada"
    assert plano.chegada is None and plano.trechos_extras == ["ida"]


def test_so_o_dia_1_usa_o_aeroporto_de_chegada_e_os_outros_dias_nao_mudam():
    dias, lugares, galeao, _hotel = _rio_com_chegada()
    com, sem = planejar_dias(dias, lugares, galeao, None), planejar_dias(dias, lugares, None, None)

    assert com[2].origem.tipo == "hospedagem" and com[2].trechos_extras == ["ida", "retorno"]
    assert com[2].assinatura == sem[2].assinatura


def test_chegada_sem_coordenada_nao_vira_ponta_e_avisa():
    dias, lugares, _galeao, _hotel = _rio_com_chegada()
    galeao_sem = _lugar("Galeão", None, None)
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=galeao_sem.id, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto(dias, {**lugares, galeao_sem.id: galeao_sem}, viagem)

    assert contexto.planos[1].origem.tipo == "hospedagem" and contexto.planos[1].trechos_extras == ["ida", "retorno"]
    assert contexto.avisos_do_dia(contexto.planos[1]) == ["O aeroporto de chegada não tem local confirmado; o dia 1 começa no hotel."]


def test_chegada_em_outra_cidade_nao_vira_ponta():
    dias, lugares, _galeao, _hotel = _rio_com_chegada()
    longe = _lugar("Aeroporto de Brasília", "-15.87", "-47.92")
    plano = planejar_dias(dias, {**lugares, longe.id: longe}, longe, None)[1]
    assert plano.origem.tipo == "hospedagem" and plano.chegada is None and plano.chegada_distante


def test_dia1_so_com_check_in_mede_aeroporto_hotel():
    """A3: o dia típico de chegada só tem o check-in: ainda assim aeroporto → hotel é planejado."""

    dias, lugares, galeao, hotel = _rio_com_chegada(primeiro_dia_sem_atividade=True)
    plano = planejar_dias(dias, lugares, galeao, None)[1]

    assert plano.origem.tipo == "aeroporto_de_chegada" and plano.destino.tipo == "hospedagem"
    assert plano.trechos_extras == ["chegada"] and plano.inicio_motivo == "chega_pelo_aeroporto" and plano.fim_motivo == "termina_na_hospedagem"
    assert plano.assinatura is not None
    sem_hotel = planejar_dias(_rio_com_chegada(hotel=False, primeiro_dia_sem_atividade=True)[0], lugares, galeao, None)[1]
    assert sem_hotel.origem is None and sem_hotel.assinatura is None  # sem hotel e sem atividade: nada a medir


def test_viagem_de_um_dia_com_os_dois_aeroportos():
    dias, lugares, galeao, _hotel = _rio_com_chegada()
    saida = _lugar("Santos Dumont", "-22.91", "-43.16")
    plano = planejar_dias(dias[:1], {**lugares, saida.id: saida}, galeao, saida)[1]

    assert plano.origem.tipo == "aeroporto_de_chegada" and plano.destino.tipo == "aeroporto_de_saida"
    assert plano.trechos_extras == ["chegada", "ida", "retorno"]


def test_aviso_do_aeroporto_de_saida_diz_onde_o_ultimo_dia_termina_de_verdade_B1():
    dias, lugares, _galeao, hotel = _rio_com_chegada()
    sem_local = _lugar("Saída", None, None)
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=sem_local.id)
    ctx = construir_contexto(dias, {**lugares, sem_local.id: sem_local}, viagem)
    assert ctx.avisos_do_dia(ctx.planos[2]) == ["O aeroporto de saída não tem local confirmado; o último dia termina no hotel."]
    ctx_sem_hotel = construir_contexto([DiaDoPlano(1, [dias[1].paradas[0], dias[1].paradas[1]])], {**lugares, sem_local.id: sem_local}, viagem)
    assert ctx_sem_hotel.avisos_do_dia(ctx_sem_hotel.planos[1]) == ["O aeroporto de saída não tem local confirmado; o último dia termina na última atividade."]


# ---------- assinatura ----------


def test_assinatura_muda_com_coordenada_ordem_e_ponta_e_nao_muda_com_hora():
    dias, lugares, galeao, _hotel = _rio_com_chegada()
    base = planejar_dias(dias, lugares, galeao, None)[1].assinatura
    assert base == planejar_dias(dias, lugares, galeao, None)[1].assinatura
    assert base != planejar_dias(dias, lugares, None, None)[1].assinatura  # chegada entrou
    b_lugar = next(l for l in lugares.values() if l.nome_do_lugar == "B")
    b_lugar.latitude = Decimal("-22.9501")  # o lugar continua o mesmo, a coordenada mudou
    assert planejar_dias(dias, lugares, galeao, None)[1].assinatura != base
    b_lugar.latitude = Decimal("-22.95")
    dias[0].paradas[1].ordem_no_dia, dias[0].paradas[2].ordem_no_dia = 3, 2  # ordem trocada
    assert planejar_dias(dias, lugares, galeao, None)[1].assinatura != base
    assert assinatura_do_trecho("a", "b") != assinatura_do_trecho("b", "a")


# ---------- leitura segura ----------


def _trajeto(saida, chegada, assinatura=None):
    return SimpleNamespace(id=uuid.uuid4(), id_saida=saida.id, id_chegada=chegada.id, transporte="carro", distancia_em_metros=1000,
                           tempo_em_segundos=100, assinatura=assinatura, data_calculo=None)


def _dia_do_rio():
    dia = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1), titulo_do_dia=None)
    a, b, c = _lugar_orm(uuid.uuid4(), "-22.91", "-43.21", "A"), _lugar_orm(uuid.uuid4(), "-22.95", "-43.21", "B"), _lugar_orm(uuid.uuid4(), "-22.90", "-43.17", "C")
    pa, pb, pc = (_parada_orm(dia.id, n, l.id, nome, "atracao") for n, l, nome in ((1, a, "A"), (2, b, "B"), (3, c, "C")))
    return dia, (pa, pb, pc), {l.id: l for l in (a, b, c)}


def _ler(dia, paradas, lugares, trajetos, gravados=None):
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto([DiaDoPlano(dia.numero_do_dia, paradas)], lugares, viagem)
    return _dia(dia, list(paradas), lugares, {t.id_saida: t for t in trajetos}, contexto.planos[dia.numero_do_dia], gravados or {}, contexto)


def test_trajeto_antigo_sem_assinatura_que_bate_pelos_ids_vale_calculado():
    dia, (pa, pb, pc), lugares = _dia_do_rio()
    lido = _ler(dia, (pa, pb, pc), lugares, [_trajeto(pa, pb), _trajeto(pb, pc)])

    assert [p.deslocamento.distancia_em_metros for p in lido.paradas[:2]] == [1000, 1000]
    assert [p.situacao_do_deslocamento.situacao for p in lido.paradas[:2]] == ["calculado", "calculado"]


def test_trecho_previsto_e_nunca_medido_vem_como_sem_dados_e_nao_como_deslocamento():
    dia, (pa, pb, pc), lugares = _dia_do_rio()
    lido = _ler(dia, (pa, pb, pc), lugares, [_trajeto(pa, pb)])

    assert lido.paradas[1].deslocamento is None  # `deslocamento` só existe medido (o FE atual não muda)
    assert lido.paradas[1].situacao_do_deslocamento.model_dump() == {"id_chegada": pc.id, "situacao": "sem_dados", "motivo": "nao_calculado"}
    assert lido.paradas[2].situacao_do_deslocamento is None  # a última atividade não abre trecho
    assert lido.situacao_dos_deslocamentos == "sem_dados"


def test_reordenar_deixa_o_trajeto_antigo_desatualizado_sem_valor():
    dia, (pa, pb, pc), lugares = _dia_do_rio()
    trajetos = [_trajeto(pa, pb), _trajeto(pb, pc)]
    pb.ordem_no_dia, pc.ordem_no_dia = 3, 2  # A, C, B: o trajeto A→B não é mais consecutivo
    lido = _ler(dia, (pa, pb, pc), lugares, trajetos)

    primeiro = lido.paradas[0]
    assert primeiro.deslocamento is None and primeiro.situacao_do_deslocamento.situacao == "desatualizado"
    assert primeiro.situacao_do_deslocamento.motivo == "ordem_mudou" and primeiro.situacao_do_deslocamento.id_chegada == pc.id
    assert lido.situacao_dos_deslocamentos == "desatualizado" and lido.recalculavel


def test_coordenada_do_mesmo_lugar_atualizada_deixa_o_trecho_gravado_com_assinatura_desatualizado():
    dia, (pa, pb, pc), lugares = _dia_do_rio()
    assinatura_antiga = assinatura_do_trecho(*[
        f"{l.id}@{float(l.latitude):.6f},{float(l.longitude):.6f}" for l in (lugares[pa.id_lugar], lugares[pb.id_lugar])
    ])
    trajetos = [_trajeto(pa, pb, assinatura_antiga), _trajeto(pb, pc, None)]
    assert _ler(dia, (pa, pb, pc), lugares, trajetos).paradas[0].deslocamento is not None
    lugares[pb.id_lugar].latitude = Decimal("-22.96")  # M2: a coordenada do lugar foi regravada
    lido = _ler(dia, (pa, pb, pc), lugares, trajetos)

    assert lido.paradas[0].deslocamento is None and lido.paradas[0].situacao_do_deslocamento.motivo == "pontos_mudaram"


def test_trecho_extra_ausente_e_sem_dados_e_o_gravado_que_nao_bate_e_desatualizado():
    dias, lugares, galeao, hotel = _rio_com_chegada()
    plano = planejar_dias(dias, lugares, galeao, None)[1]

    assert situacao_do_extra("ida", None, plano).situacao == "sem_dados"
    antigo = SimpleNamespace(id_parada=uuid.uuid4(), id_lugar=hotel.id, tipo_do_ponto="hospedagem", assinatura=None)
    assert situacao_do_extra("ida", antigo, plano).situacao == "desatualizado"
    assert situacao_do_extra("chegada", None, plano).situacao == "sem_dados"
    sem_chegada = planejar_dias(dias, lugares, None, None)[1]
    assert situacao_do_extra("chegada", None, sem_chegada) is None  # o plano não prevê


def test_dia_sem_trecho_previsto_tem_situacao_nula_e_nao_e_recalculavel():
    dia = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1), titulo_do_dia=None)
    unica = _parada_orm(dia.id, 1, None, "Passeio", "atracao")
    lido = _ler(dia, (unica,), {}, [])
    assert lido.situacao_dos_deslocamentos is None and lido.recalculavel is False and lido.assinatura_da_rota is None


# ---------- cálculo (Google mockado, chamadas contadas) ----------


def _cenario_com_chegada(*, atividades=True):
    servico, _sessao = _servico_de_deslocamento()
    dia1 = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1))
    ids = {n: uuid.uuid4() for n in ("hotel", "a", "b", "galeao")}
    lugares = [_lugar_orm(ids["hotel"], "-22.99", "-43.19", "Hotel"), _lugar_orm(ids["a"], "-22.91", "-43.21"),
               _lugar_orm(ids["b"], "-22.95", "-43.21"), _lugar_orm(ids["galeao"], "-22.81", "-43.25", "Galeão")]
    hotel = _parada_orm(dia1.id, 1, ids["hotel"], "Hotel", "hospedagem")
    a = _parada_orm(dia1.id, 2, ids["a"], "A", "atracao")
    b = _parada_orm(dia1.id, 3, ids["b"], "B", "atracao")
    paradas = [hotel, a, b] if atividades else [hotel]
    servico._dias.listar.return_value = [dia1]
    servico._dias.buscar_da_proposta.return_value = dia1
    servico._paradas.listar.side_effect = lambda dia, **_k: paradas
    servico._lugares.buscar_por_ids.return_value = lugares
    servico._viagens.buscar_do_usuario.return_value = SimpleNamespace(
        meio_de_locomocao=None, evitar_pedagios=False, id_lugar_aeroporto_chegada=ids["galeao"], id_lugar_aeroporto_saida=None,
        hora_de_chegada=None, hora_de_saida=None, antecedencia_da_saida_em_minutos=None,
    )
    from unittest.mock import AsyncMock

    servico._trechos_da_hospedagem = AsyncMock()
    return servico, dia1.id, (hotel, a, b), ids


def test_calculo_do_dia1_com_chegada_mede_aeroporto_hotel_atividades_hotel_em_uma_chamada(monkeypatch):
    servico, id_do_dia, (hotel, a, b), ids = _cenario_com_chegada()
    chamadas = _medir_com(monkeypatch, [TrechoMedido(21000, 1900, "ae-ho"), TrechoMedido(6000, 900, "ho-a"), TrechoMedido(4000, 600, "a-b"),
                                        TrechoMedido(7000, 1000, "b-ho")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1  # o hotel é waypoint da MESMA chamada
    _cfg, origem, destino, intermediarios = chamadas[0][0][:4]
    assert origem.latitude == Decimal("-22.81") and destino.latitude == Decimal("-22.99")  # aeroporto → ... → hotel
    assert [p.latitude for p in intermediarios] == [Decimal("-22.99"), Decimal("-22.91"), Decimal("-22.95")]  # hotel, A, B
    assert resultado.trecho_de_chegada.origem.tipo == "aeroporto_de_chegada" and resultado.trecho_de_chegada.destino.tipo == "hospedagem"
    assert resultado.trecho_de_chegada.distancia_em_metros == 21000 and resultado.trecho_de_ida.destino.nome == "A"
    assert resultado.inicio_do_dia_motivo == "chega_pelo_aeroporto" and resultado.origem_do_dia.tipo == "aeroporto_de_chegada"
    assert resultado.assinatura_da_rota and resultado.situacao_dos_deslocamentos == "calculado"
    _dia_, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    por_papel = {t.papel: t for t in novos}
    assert set(por_papel) == {"chegada", "ida", "retorno"}
    assert por_papel["chegada"].id_parada == hotel.id and por_papel["chegada"].id_lugar == ids["galeao"]
    assert por_papel["chegada"].tipo_do_ponto == "aeroporto_de_chegada" and all(t.assinatura for t in novos)


def test_calculo_do_dia1_so_com_check_in_mede_apenas_aeroporto_hotel(monkeypatch):
    servico, id_do_dia, (hotel, _a, _b), ids = _cenario_com_chegada(atividades=False)
    chamadas = _medir_com(monkeypatch, [TrechoMedido(21000, 1900, "ae-ho")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1 and chamadas[0][0][3] == []  # sem intermediários
    assert resultado.trechos == [] and resultado.trecho_de_chegada.distancia_em_metros == 21000
    assert resultado.trecho_de_ida is None and resultado.fim_do_dia_motivo == "termina_na_hospedagem"
    _dia_, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    assert [(t.papel, t.id_parada) for t in novos] == [("chegada", hotel.id)]


def test_hotel_ou_aeroporto_trocado_durante_o_google_da_409_e_nao_grava(monkeypatch):
    """M3: a assinatura do plano depois do lock difere da medida: 409 roteiro_mudou, nada gravado."""

    servico, id_do_dia, _paradas, ids = _cenario_com_chegada()
    _medir_com(monkeypatch, [TrechoMedido(21000, 1900, "x"), TrechoMedido(6000, 900, "y"), TrechoMedido(4000, 600, "z"), TrechoMedido(7000, 1000, "w")])
    original = servico._contexto_do_plano
    contagem = {"n": 0}

    async def contexto_que_muda(*args):
        contagem["n"] += 1
        if contagem["n"] >= 3:  # prévia, plano do cálculo, plano depois do lock
            servico._viagens.buscar_do_usuario.return_value.id_lugar_aeroporto_chegada = None  # a chegada foi removida no meio
        return await original(*args)

    servico._contexto_do_plano = contexto_que_muda

    with pytest.raises(ExecucaoRecusada) as erro:
        asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert erro.value.motivo == "roteiro_mudou"
    servico._trechos_da_hospedagem.substituir_do_dia.assert_not_awaited()


# ---------- aeroporto força o dia certo ----------


def test_aeroporto_de_chegada_afeta_sempre_o_dia_1_e_o_de_saida_o_ultimo_dia():
    dias = [DiaAlvo(uuid.uuid4(), n, date(2026, 12, n), []) for n in (1, 2, 3)]
    chegada = OperacaoPlanejada(referencia="c", tipo="definir_aeroporto_chegada", entidade="roteiro", id_do_dia=dias[2].id, nome_novo="Galeão", cidade="Rio",
                                pais="Brasil", id_do_lugar=uuid.uuid4(), explicacao="e", valida=True)
    saida = OperacaoPlanejada(referencia="s", tipo="definir_aeroporto_saida", entidade="roteiro", id_do_dia=dias[0].id, nome_novo="Galeão", cidade="Rio",
                              pais="Brasil", id_do_lugar=uuid.uuid4(), explicacao="e", valida=True)

    assert aplicar(chegada, dias).afetados == [dias[0].id]
    assert aplicar(saida, dias).afetados == [dias[2].id]


# ---------- recálculo da execução: só o que mudou, sem falha repetida ----------


def _execucao(calcular):
    execucao = ExecucaoDeAlteracao.__new__(ExecucaoDeAlteracao)
    execucao._calcular = calcular
    return execucao


def _rodar(execucao, dias, retirar=True):
    return asyncio.run(execucao._medir_dias(_CONTA, uuid.uuid4(), uuid.uuid4(), dias, retirar))


def test_sem_dia_alterado_nenhuma_chamada_ao_google():
    chamadas = []

    async def calcular(*args):
        chamadas.append(args)

    medicao = _rodar(_execucao(calcular), [])
    assert chamadas == [] and medicao.estado == "preservados" and medicao.recalculados == []


def test_so_os_dias_que_mudaram_sao_medidos_uma_vez_cada():
    dias = [uuid.uuid4(), uuid.uuid4()]
    chamadas = []

    async def calcular(_c, _v, _p, id_do_dia):
        chamadas.append(id_do_dia)

    medicao = _rodar(_execucao(calcular), dias)
    assert chamadas == dias and medicao.estado == "calculados" and medicao.recalculados == dias and medicao.desatualizados == []


def test_dia_sem_o_que_medir_nao_e_falha_nem_dia_desatualizado_e_nao_derruba_os_outros():
    sem_o_que_medir, medido = uuid.uuid4(), uuid.uuid4()
    chamadas = []

    async def calcular(_c, _v, _p, id_do_dia):
        chamadas.append(id_do_dia)
        if id_do_dia == sem_o_que_medir:
            raise AcaoIndisponivel("sem trecho", "sem_trecho_localizavel", [])

    medicao = _rodar(_execucao(calcular), [sem_o_que_medir, medido])
    assert medicao.recalculados == [medido] and medicao.desatualizados == [] and medicao.com_falha == [] and medicao.estado == "calculados"


def test_falha_do_google_fica_em_dias_desatualizados_e_com_falha_sem_inventar_valor():
    ruim, bom = uuid.uuid4(), uuid.uuid4()

    async def calcular(_c, _v, _p, id_do_dia):
        if id_do_dia == ruim:
            raise CalculoDeRotaRecusado("O Google recusou.")

    medicao = _rodar(_execucao(calcular), [ruim, bom])
    assert medicao.estado == "removidos" and medicao.desatualizados == [ruim] and medicao.com_falha == [ruim] and medicao.recalculados == [bom]


def test_teto_de_cinco_dias_por_execucao_o_resto_fica_desatualizado_sem_chamar_o_google():
    dias = [uuid.uuid4() for _ in range(7)]
    chamadas = []

    async def calcular(_c, _v, _p, id_do_dia):
        chamadas.append(id_do_dia)

    medicao = _rodar(_execucao(calcular), dias)
    assert chamadas == dias[:5] and medicao.desatualizados == dias[5:] and medicao.com_falha == []


def test_so_horario_alterado_preserva_e_nao_chama_o_google():
    chamadas = []

    async def calcular(*args):
        chamadas.append(args)

    medicao = _rodar(_execucao(calcular), [uuid.uuid4()], retirar=False)
    assert chamadas == [] and medicao.estado == "preservados"


# ---------- assinaturas por dia (o diff que decide quais dias recalcular) ----------


@pytest.mark.assinaturas_reais
def test_assinaturas_dos_dias_mudam_so_nos_dias_cuja_rota_mudou():
    servico, _sessao = _servico_de_deslocamento()
    dia1, dia2 = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1), SimpleNamespace(id=uuid.uuid4(), numero_do_dia=2)
    ids = {n: uuid.uuid4() for n in ("hotel", "a", "b", "c", "d", "galeao")}
    lugares = [_lugar_orm(ids["hotel"], "-22.99", "-43.19", "Hotel"), _lugar_orm(ids["a"], "-22.91", "-43.21"), _lugar_orm(ids["b"], "-22.95", "-43.21"),
               _lugar_orm(ids["c"], "-22.90", "-43.17"), _lugar_orm(ids["d"], "-22.93", "-43.20"), _lugar_orm(ids["galeao"], "-22.81", "-43.25", "Galeão")]
    hotel = _parada_orm(dia1.id, 1, ids["hotel"], "Hotel", "hospedagem")
    por_dia = {dia1.id: [hotel, _parada_orm(dia1.id, 2, ids["a"], "A", "atracao"), _parada_orm(dia1.id, 3, ids["b"], "B", "atracao")],
               dia2.id: [_parada_orm(dia2.id, 1, ids["c"], "C", "atracao"), _parada_orm(dia2.id, 2, ids["d"], "D", "atracao")]}
    servico._dias.listar.return_value = [dia1, dia2]
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._lugares.buscar_por_ids.return_value = lugares
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    servico._viagens.buscar_do_usuario.return_value = viagem

    antes = asyncio.run(servico.assinaturas_dos_dias(_CONTA, _VIAGEM, _PROPOSTA))
    igual = asyncio.run(servico.assinaturas_dos_dias(_CONTA, _VIAGEM, _PROPOSTA))
    assert antes == igual and list(antes) == [dia1.id, dia2.id] and all(antes.values())  # sem mudança: nada a recalcular

    viagem.id_lugar_aeroporto_chegada = ids["galeao"]  # só o dia 1 muda de rota (aeroporto de chegada)
    depois = asyncio.run(servico.assinaturas_dos_dias(_CONTA, _VIAGEM, _PROPOSTA))
    assert [i for i in antes if antes[i] != depois[i]] == [dia1.id]


# ---------- revisão de código 1: M1, M3 e B4 ----------


def _ibis(ordem, lugar, cidade="Paris"):
    return _parada(ordem, "ibis Paris", "hospedagem", lugar, cidade=cidade)


def test_M3_lugar_X_sem_lugar_lugar_Y_do_mesmo_nome_sao_dois_periodos():
    """`mesmo_hotel` não é transitivo (X~sem lugar~Y): a faixa não pode juntar dois lugares diferentes."""

    x, y = _lugar("ibis Paris", "48.80", "2.30", cidade="Paris"), _lugar("ibis Paris", "48.90", "2.40", cidade="Paris")
    dias = [DiaDoPlano(1, [_ibis(1, x)]), DiaDoPlano(2, [_ibis(1, None)]), DiaDoPlano(3, [_ibis(1, y)])]

    itens = _hospedagens(dias, _mapa(x, y), [])

    assert [(i.dias, i.lugar.id_google if i.lugar else None) for i in itens] == [([1, 2], x.id_google), ([3], y.id_google)]


def test_M3_o_hotel_do_dia_usa_a_faixa_sem_conflito_de_lugar():
    x, y = _lugar("ibis Paris", "48.80", "2.30", cidade="Paris"), _lugar("ibis Paris", "48.90", "2.40", cidade="Paris")
    a = _lugar("A", "48.81", "2.31", cidade="Paris")
    dias = [DiaDoPlano(n, [_ibis(1, lugar), _parada(2, "A", lugar=a, cidade="Paris")]) for n, lugar in ((1, x), (2, None), (3, y), (4, y))]
    planos = planejar_dias(dias, _mapa(x, y, a), None, None)

    assert planos[1].hospedagem.lugar.id == x.id
    assert planos[3].hospedagem.lugar.id == y.id  # Y não é a faixa de X: o dia 3 dorme em Y
    assert planos[4].origem.nome == "ibis Paris" and planos[4].ida.id_lugar == y.id  # e o dia 4 sai de Y, não de X


def test_M3_troca_de_hotel_na_unidade_X_nao_troca_a_unidade_Y():
    dia_1, dia_2, dia_3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    x, y = uuid.uuid4(), uuid.uuid4()

    def alvo(dia, lugar):
        return ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=1, nome_da_parada="ibis Paris", cidade="Paris", pais="França",
                          id_lugar=lugar, hora_de_inicio=None, hora_de_fim=None, tipo_da_parada="hospedagem")

    pa, pb, pc = alvo(dia_1, x), alvo(dia_2, None), alvo(dia_3, y)
    dias = [DiaAlvo(dia_1, 1, date(2026, 12, 1), [pa]), DiaAlvo(dia_2, 2, date(2026, 12, 2), [pb]), DiaAlvo(dia_3, 3, date(2026, 12, 3), [pc])]
    operacao = OperacaoPlanejada(referencia="x", tipo="definir_hospedagem", entidade="dia", id_do_dia=dia_1, id_da_parada=pa.id, numero_do_dia=1,
                                 nome_novo="Hotel Novo", cidade="Paris", pais="França", id_do_lugar=uuid.uuid4(), explicacao="e", valida=True)

    efeito = aplicar(operacao, dias)
    por_dia = {dia.numero_do_dia: dia.paradas[0] for dia in efeito.dias}

    assert por_dia[1].nome_da_parada == "Hotel Novo" and por_dia[2].nome_da_parada == "Hotel Novo"  # a faixa de X (com a repetição sem lugar)
    assert por_dia[3].nome_da_parada == "ibis Paris" and por_dia[3].id_lugar == y  # a unidade Y não é tocada
    assert set(efeito.afetados) == {dia_1, dia_2}


def test_M1_o_calculo_expira_a_sessao_antes_de_reler_o_plano_depois_do_lock(monkeypatch):
    servico, id_do_dia, _paradas, _ids = _cenario_com_chegada()
    _medir_com(monkeypatch, [TrechoMedido(21000, 1900, "a"), TrechoMedido(6000, 900, "b"), TrechoMedido(4000, 600, "c"), TrechoMedido(7000, 1000, "d")])
    ordem: list[str] = []
    servico._sessao.expire_all.side_effect = lambda: ordem.append("expire_all")
    original = servico._contexto_do_plano

    async def contexto(*args):
        ordem.append("contexto")
        return await original(*args)

    servico._contexto_do_plano = contexto
    asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert ordem.count("expire_all") == 1 and ordem.index("expire_all") > ordem.index("contexto")  # depois das leituras do plano medido
    assert ordem[ordem.index("expire_all") + 1] == "contexto"  # e antes de reler o plano para comparar a assinatura


def test_B4_calculo_ja_em_andamento_no_mesmo_dia_fica_desatualizado_sem_falha():
    from app.erros import Conflito

    ocupado, bom = uuid.uuid4(), uuid.uuid4()

    async def calcular(_c, _v, _p, id_do_dia):
        if id_do_dia == ocupado:
            raise Conflito()

    medicao = _rodar(_execucao(calcular), [ocupado, bom])
    assert medicao.desatualizados == [ocupado] and medicao.com_falha == [] and medicao.recalculados == [bom]
