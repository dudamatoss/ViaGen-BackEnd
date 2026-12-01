"""Tarefa 12, etapa 1: hospedagem como origem/retorno do dia e aeroportos de chegada e saída.

Tudo com Google e OpenAI MOCKADOS e sem banco: a regra do dia (função pura), o cálculo com a hospedagem na mesma
chamada de rota, a leitura aditiva do roteiro e as operações do assistente. Nenhuma chamada paga.
"""

import asyncio
from app.repositorios.proposta import PropostaRepository
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.esquemas.deslocamento import PedidoDoDia
from app.ia.composto.contexto_em_memoria import aplicar_ao_contexto
from app.ia.composto.planejamento import planejar_operacoes
from app.ia.composto.tipos import ItemDeOperacao
from app.servicos.contexto_da_viagem import DestinoDoContexto
from app.servicos.recomendacoes import Candidato, candidatos_da_pesquisa
from app.esquemas.pesquisa_lugar import PedidoDePesquisa, ResultadoDePesquisa
from app.mapas.deslocamento import Ponto, TrechoMedido
from app.mapas.pesquisa import filtrar_por_categoria
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar_varias
from app.servicos.confirmacao_de_alteracao import operacoes_executaveis
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao, _mensagem_de_sucesso
from app.servicos.hospedagem_do_dia import (
    ANTECEDENCIA_PADRAO_EM_MINUTOS,
    DiaDoPlano,
    antecedencia_efetiva,
    construir_contexto,
    origem_efetiva,
    planejar_dias,
)
from app.servicos.roteiro_completo import RoteiroCompletoServico
from app.servicos.viagem import _saida as saida_da_viagem
from tests.test_assistente_b2 import _item
from tests.test_assistente_b3 import _ctx, _p, _t
from tests.test_deslocamento import _DIA, _PROPOSTA, _VIAGEM, _CONTA, _configuracao, _servico as _servico_de_deslocamento

registrar_modelos()

_INSTANTE = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)


# ---------- apoio: planejador puro ----------

@pytest.fixture(autouse=True)
def _proposta_sem_lock_no_duble(monkeypatch):
    """T14-71: a sessão destes testes é um dublê sem SQL; o lock de linha da proposta é testado à parte (duas conexões)."""

    async def bloquear(_self, identificador):
        return SimpleNamespace(id=identificador)

    monkeypatch.setattr(PropostaRepository, "bloquear", bloquear)



def _lugar(nome, latitude="-22.9", longitude="-43.2", cidade="Rio de Janeiro"):
    return SimpleNamespace(
        id=uuid.uuid4(), id_google=f"g-{nome}", nome_do_lugar=nome, endereco_completo=f"Rua {nome}",
        latitude=None if latitude is None else Decimal(latitude),
        longitude=None if longitude is None else Decimal(longitude), cidade=cidade, pais="Brasil",
    )


def _parada(ordem, nome, tipo="atracao", lugar=None, cidade="Rio de Janeiro", origem=None):
    return SimpleNamespace(
        id=uuid.uuid4(), ordem_no_dia=ordem, nome_da_parada=nome, tipo_da_parada=tipo, cidade=cidade,
        id_lugar=None if lugar is None else lugar.id, origem_da_hospedagem=origem,
    )


def _mapa(*lugares):
    return {lugar.id: lugar for lugar in lugares if lugar is not None}


def _tres_dias_no_rio():
    hotel = _lugar("Hotel Copacabana", "-22.97", "-43.18")
    a, b, c, d = (_lugar(n, f"-22.9{i}", f"-43.2{i}") for i, n in enumerate("ABCD"))
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel, origem="sugerida"), _parada(2, "A", lugar=a), _parada(3, "B", lugar=b)]),
        DiaDoPlano(2, [_parada(1, "C", lugar=c), _parada(2, "D", lugar=d)]),
        DiaDoPlano(3, [_parada(1, "A2", lugar=a), _parada(2, "B2", lugar=b)]),
    ]
    return dias, _mapa(hotel, a, b, c, d), hotel


# ---------- hospedagem do dia e origem/destino (R2) ----------


def test_dia1_sai_do_hotel_e_o_dia_retorna_a_ele():
    dias, lugares, hotel = _tres_dias_no_rio()
    plano = planejar_dias(dias, lugares)[1]

    assert plano.hospedagem.parada.nome_da_parada == "Hotel" and plano.hospedagem.origem == "sugerida"
    # D2: o hotel é a origem também no dia 1; a parada de hospedagem não é atividade da rota
    assert plano.inicio_motivo == "sai_da_hospedagem" and plano.ida.id_lugar == hotel.id and plano.origem.tipo == "hospedagem"
    assert plano.ponto_da_primeira.nome == "A"
    assert plano.fim_motivo == "retorna_a_hospedagem" and plano.retorno.id_lugar == hotel.id and plano.destino.tipo == "hospedagem"


def test_dia_do_check_in_no_meio_do_dia_tambem_sai_do_hotel_e_volta_a_ele():
    hotel = _lugar("Hotel", "-22.97", "-43.18")
    a, b, c = _lugar("A"), _lugar("B", "-22.91"), _lugar("C", "-22.92")
    dias = [DiaDoPlano(1, [_parada(1, "A", lugar=a), _parada(2, "Hotel", "hospedagem", hotel), _parada(3, "B", lugar=b), _parada(4, "C", lugar=c)]),
            DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    plano = planejar_dias(dias, _mapa(hotel, a, b, c))[1]

    assert plano.inicio_motivo == "sai_da_hospedagem" and plano.origem.tipo == "hospedagem"
    assert plano.fim_motivo == "retorna_a_hospedagem" and plano.trechos_extras == ["ida", "retorno"]
    assert plano.ponto_da_primeira.nome == "A" and plano.ponto_da_ultima.nome == "C"  # o hotel do meio não é atividade


def test_dias_seguintes_saem_do_hotel_do_dia1_e_voltam_a_ele():
    dias, lugares, hotel = _tres_dias_no_rio()
    planos = planejar_dias(dias, lugares)

    dia2 = planos[2]
    assert dia2.hospedagem.numero_do_dia == 1 and dia2.inicio_motivo == "sai_da_hospedagem"
    assert dia2.origem.tipo == "hospedagem" and dia2.origem.nome == "Hotel" and dia2.origem.latitude == Decimal("-22.97")
    assert dia2.ida.id_lugar == hotel.id and dia2.retorno.id_lugar == hotel.id
    assert dia2.trechos_extras == ["ida", "retorno"]
    assert dia2.ponto_da_primeira.nome == "C" and dia2.ponto_da_ultima.nome == "D"


def test_ultimo_dia_tambem_termina_no_hotel():
    dias, lugares, _hotel = _tres_dias_no_rio()
    ultimo = planejar_dias(dias, lugares)[3]

    assert ultimo.inicio_motivo == "sai_da_hospedagem" and ultimo.ida is not None
    assert ultimo.fim_motivo == "retorna_a_hospedagem" and ultimo.retorno is not None
    assert ultimo.destino.tipo == "hospedagem" and ultimo.destino.nome == "Hotel"


def test_aeroporto_de_chegada_e_ponta_do_dia_1_e_o_de_saida_do_ultimo_dia_p11_t17():
    dias, lugares, hotel = _tres_dias_no_rio()
    galeao = _lugar("Aeroporto Internacional do Galeão", "-22.81", "-43.25")
    planos = planejar_dias(dias, lugares, galeao, galeao)

    primeiro, meio, ultimo = planos[1], planos[2], planos[3]
    # T17: o dia 1 começa no aeroporto de chegada e passa pelo hotel (trecho `chegada` + `ida`); termina no hotel
    assert primeiro.origem.tipo == "aeroporto_de_chegada" and primeiro.inicio_motivo == "chega_pelo_aeroporto"
    assert primeiro.chegada.id_lugar == galeao.id and primeiro.ida.id_lugar == hotel.id and primeiro.destino.tipo == "hospedagem"
    # D2: nos dias do meio o hotel continua nas duas pontas
    assert meio.origem.tipo == "hospedagem" and meio.destino.tipo == "hospedagem" and meio.chegada is None
    assert meio.ida.id_lugar == hotel.id and meio.retorno.id_lugar == hotel.id
    # P11: último dia com aeroporto de saída localizado: hotel da véspera → atividades → aeroporto
    assert ultimo.origem.tipo == "hospedagem" and ultimo.inicio_motivo == "sai_da_hospedagem" and ultimo.ida.id_lugar == hotel.id
    assert ultimo.destino.tipo == "aeroporto_de_saida" and ultimo.fim_motivo == "termina_no_aeroporto"
    assert ultimo.retorno.id_lugar == galeao.id and ultimo.destino.id_google == "g-Aeroporto Internacional do Galeão"
    assert ultimo.hospedagem.parada.nome_da_parada == "Hotel"  # o cartão do dia é o hotel que a rota usa


def test_aeroporto_sem_coordenada_nunca_vira_ponto():  # T17: o aviso do dia 1 passa a dizer que a chegada não foi usada
    dias, lugares, _hotel = _tres_dias_no_rio()
    sem_coordenada = _lugar("Aeroporto sem local", None, None)
    planos = planejar_dias(dias, lugares, sem_coordenada, sem_coordenada)

    assert planos[1].origem.tipo == "hospedagem" and planos[1].destino.tipo == "hospedagem"
    assert planos[3].destino.tipo == "hospedagem" and planos[3].retorno is not None
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=sem_coordenada.id, id_lugar_aeroporto_saida=sem_coordenada.id)
    contexto = construir_contexto(dias, {**lugares, sem_coordenada.id: sem_coordenada}, viagem)
    assert contexto.chegada_sem_local and contexto.saida_sem_local
    assert contexto.avisos_do_dia(contexto.planos[1]) == ["O aeroporto de chegada não tem local confirmado; o dia 1 começa no hotel."]
    assert contexto.avisos_do_dia(contexto.planos[3]) == ["O aeroporto de saída não tem local confirmado; o último dia termina no hotel."]


def test_troca_de_hotel_sai_do_antigo_e_termina_no_novo():
    hotel_a, hotel_b = _lugar("Hotel Rio", "-22.97", "-43.18"), _lugar("Hotel Sampa", "-23.55", "-46.63", "São Paulo")
    ra, rb = _lugar("Pão de Açúcar"), _lugar("Cristo", "-22.95")
    sa, sb = _lugar("Ibirapuera", "-23.58", "-46.65", "São Paulo"), _lugar("MASP", "-23.56", "-46.65", "São Paulo")
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel Rio", "hospedagem", hotel_a), _parada(2, "Pão", lugar=ra)]),
        DiaDoPlano(2, [_parada(1, "Cristo", lugar=rb), _parada(2, "Pão", lugar=ra)]),
        DiaDoPlano(3, [
            _parada(1, "Ibirapuera", lugar=sa, cidade="São Paulo"),
            _parada(2, "Hotel Sampa", "hospedagem", hotel_b, "São Paulo"),
            _parada(3, "MASP", lugar=sb, cidade="São Paulo"),
        ]),
        DiaDoPlano(4, [_parada(1, "MASP", lugar=sb, cidade="São Paulo"), _parada(2, "Ibirapuera", lugar=sa, cidade="São Paulo")]),
    ]
    planos = planejar_dias(dias, _mapa(hotel_a, hotel_b, ra, rb, sa, sb))

    assert planos[2].fim_motivo == "retorna_a_hospedagem" and planos[2].destino.nome == "Hotel Rio"  # a noite 2 ainda é no Rio
    assert planos[2].hospedagem.parada.nome_da_parada == "Hotel Rio"
    assert planos[3].hospedagem.parada.nome_da_parada == "Hotel Sampa"  # o hotel de São Paulo vale em São Paulo
    # dia da troca: o hotel antigo fica a >100 km das paradas do dia (D12), então a ponta de saída é a 1ª atividade
    assert planos[3].inicio_motivo == "comeca_na_primeira_atividade" and planos[3].ida is None
    assert planos[3].origem.tipo == "atividade" and planos[3].origem.nome == "Ibirapuera"  # ME2: ponto e frase do dia dizem a mesma coisa
    assert planos[3].destino.nome == "Hotel Sampa" and planos[3].retorno.id_lugar == hotel_b.id
    assert planos[4].origem.nome == "Hotel Sampa" and planos[4].origem.tipo == "hospedagem"


def test_sem_hospedagem_ou_sem_coordenada_o_dia_segue_o_comportamento_antigo():
    a, b = _lugar("A"), _lugar("B", "-22.91")
    sem_hotel = [DiaDoPlano(1, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]), DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    planos = planejar_dias(sem_hotel, _mapa(a, b))
    assert planos[1].hospedagem is None and planos[1].ida is None and planos[1].retorno is None
    assert planos[1].inicio_motivo == "comeca_na_primeira_atividade"
    assert planos[1].fim_motivo == "termina_na_ultima_atividade_sem_hospedagem"

    hotel_sem_local = _parada(1, "Hotel", "hospedagem")  # id_lugar nulo: sem coordenada
    dias = [DiaDoPlano(1, [hotel_sem_local, _parada(2, "A", lugar=a)]), DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto(dias, _mapa(a, b), viagem)
    assert contexto.planos[2].hospedagem is None and contexto.planos[2].ida is None
    assert "não tem local confirmado" in contexto.avisos_do_dia(contexto.planos[2])[0]


def test_origem_nula_vale_sugerida_e_antecedencia_padrao_e_180():
    assert origem_efetiva(SimpleNamespace(origem_da_hospedagem=None)) == "sugerida"
    assert origem_efetiva(SimpleNamespace(origem_da_hospedagem="informada")) == "informada"
    assert antecedencia_efetiva(SimpleNamespace(antecedencia_da_saida_em_minutos=None)) == (ANTECEDENCIA_PADRAO_EM_MINUTOS, True)
    assert antecedencia_efetiva(SimpleNamespace(antecedencia_da_saida_em_minutos=120)) == (120, False)
    assert ANTECEDENCIA_PADRAO_EM_MINUTOS == 180


# ---------- cálculo do dia: hospedagem na MESMA chamada de rota ----------


def _lugar_orm(identificador, latitude, longitude, nome="Lugar"):
    return Lugar(id=identificador, id_google=f"google-{identificador.hex[:8]}", nome_do_lugar=nome, tipo_busca="busca_de_texto_no_google",
                 latitude=Decimal(latitude), longitude=Decimal(longitude), data_consulta=_INSTANTE)


def _parada_orm(dia, ordem, lugar, nome=None, tipo=None, cidade="Rio de Janeiro", origem=None):
    return Parada(id=uuid.uuid4(), id_do_dia=dia, ordem_no_dia=ordem, id_lugar=lugar, nome_da_parada=nome or f"Parada {ordem}",
                  cidade=cidade, pais="Brasil", tipo_da_parada=tipo, origem_da_hospedagem=origem, horario_visita="ainda_nao_verificado")


def _cenario_do_calculo(*, aeroporto_de_saida=None, dia_calculado=2):
    """Roteiro de 3 dias: hotel no dia 1; os dias 2 e 3 têm duas atividades. Devolve (servico, ids, paradas do dia calculado)."""

    servico, _sessao = _servico_de_deslocamento()
    dia1, dia3 = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1), SimpleNamespace(id=uuid.uuid4(), numero_do_dia=3)
    dia2 = SimpleNamespace(id=_DIA, numero_do_dia=2)
    ids = {nome: uuid.uuid4() for nome in ("hotel", "a1", "c", "d", "e", "f", "galeao")}
    lugares = [_lugar_orm(ids["hotel"], "-22.97", "-43.18", "Hotel Copacabana"), _lugar_orm(ids["a1"], "-22.91", "-43.21"),
               _lugar_orm(ids["c"], "-22.95", "-43.21"), _lugar_orm(ids["d"], "-22.90", "-43.17"),
               _lugar_orm(ids["e"], "-22.93", "-43.20"), _lugar_orm(ids["f"], "-22.92", "-43.19"), _lugar_orm(ids["galeao"], "-22.81", "-43.25", "Galeão")]
    hotel = _parada_orm(dia1.id, 1, ids["hotel"], "Hotel Copacabana", "hospedagem", origem="informada")
    a1 = _parada_orm(dia1.id, 2, ids["a1"], "Atividade 1", "atracao")
    c = _parada_orm(dia2.id, 1, ids["c"], "C", "atracao")
    d = _parada_orm(dia2.id, 2, ids["d"], "D", "atracao")
    e = _parada_orm(dia3.id, 1, ids["e"], "E", "atracao")
    f = _parada_orm(dia3.id, 2, ids["f"], "F", "atracao")
    por_dia = {dia1.id: [hotel, a1], dia2.id: [c, d], dia3.id: [e, f]}
    alvo = dia2 if dia_calculado == 2 else dia3
    servico._dias.listar.return_value = [dia1, dia2, dia3]
    servico._dias.buscar_da_proposta.return_value = SimpleNamespace(id=alvo.id, numero_do_dia=alvo.numero_do_dia, data_dia=date(2026, 12, 2))
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._lugares.buscar_por_ids.return_value = lugares
    servico._viagens.buscar_do_usuario.return_value = SimpleNamespace(
        meio_de_locomocao=None, evitar_pedagios=False, id_lugar_aeroporto_chegada=None,
        id_lugar_aeroporto_saida=ids["galeao"] if aeroporto_de_saida else None,
        hora_de_chegada=None, hora_de_saida=None, antecedencia_da_saida_em_minutos=None,
    )
    servico._trechos_da_hospedagem = AsyncMock()
    return servico, ids, ((hotel, a1, c, d) if dia_calculado == 2 else (hotel, a1, e, f)), alvo.id


def _medir_com(monkeypatch, legs):
    chamadas = []

    async def medir(*args, **kwargs):
        chamadas.append((args, kwargs))
        return legs

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    return chamadas


def test_calculo_do_dia2_usa_o_hotel_como_origem_e_retorno_na_mesma_chamada(monkeypatch):
    servico, ids, (_hotel, _a1, c, d), id_do_dia = _cenario_do_calculo()
    chamadas = _medir_com(monkeypatch, [TrechoMedido(6400, 1080, "ida"), TrechoMedido(2000, 600, "meio"), TrechoMedido(7100, 1200, "volta")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1  # +0 requisições: a hospedagem entra na chamada que já existia
    args = chamadas[0][0]
    origem, destino, intermediarios = args[1], args[2], args[3]
    assert (origem.latitude, origem.longitude) == (Decimal("-22.97"), Decimal("-43.18"))
    assert (destino.latitude, destino.longitude) == (Decimal("-22.97"), Decimal("-43.18"))
    assert [(p.latitude, p.longitude) for p in intermediarios] == [(Decimal("-22.95"), Decimal("-43.21")), (Decimal("-22.90"), Decimal("-43.17"))]
    assert [t.distancia_em_metros for t in resultado.trechos] == [2000]  # entre as paradas do dia: como sempre
    assert resultado.trecho_de_ida.distancia_em_metros == 6400 and resultado.trecho_de_ida.polilinha == "ida"
    assert resultado.trecho_de_ida.origem.tipo == "hospedagem" and resultado.trecho_de_ida.destino.nome == "C"
    assert resultado.trecho_de_retorno.tempo_em_segundos == 1200 and resultado.trecho_de_retorno.origem.nome == "D"
    assert resultado.origem_do_dia.tipo == "hospedagem" and resultado.inicio_do_dia_motivo == "sai_da_hospedagem"
    assert resultado.destino_do_dia.tipo == "hospedagem" and resultado.fim_do_dia_motivo == "retorna_a_hospedagem"
    # grava os dois trechos extras (não relaxa trajetos)
    dia, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    assert dia == id_do_dia and {t.papel: (t.id_parada, t.id_lugar, t.tipo_do_ponto, t.distancia_em_metros) for t in novos} == {
        "ida": (c.id, ids["hotel"], "hospedagem", 6400),
        "retorno": (d.id, ids["hotel"], "hospedagem", 7100),
    }
    assert servico._trajetos.adicionar.await_count == 1


def test_ultimo_dia_com_aeroporto_de_saida_termina_nele_na_mesma_chamada_p11(monkeypatch):
    servico, ids, (_hotel, _a1, e, f), id_do_dia = _cenario_do_calculo(aeroporto_de_saida=True, dia_calculado=3)
    chamadas = _medir_com(monkeypatch, [TrechoMedido(6400, 1080, None), TrechoMedido(2000, 600, None), TrechoMedido(21000, 2400, None)])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1
    assert chamadas[0][0][1].latitude == Decimal("-22.97")  # origem = hotel da véspera
    assert chamadas[0][0][2].latitude == Decimal("-22.81")  # P11: destino = Galeão
    assert resultado.destino_do_dia.tipo == "aeroporto_de_saida" and resultado.fim_do_dia_motivo == "termina_no_aeroporto"
    assert resultado.origem_do_dia.tipo == "hospedagem" and resultado.inicio_do_dia_motivo == "sai_da_hospedagem"
    assert resultado.trecho_de_retorno.destino.nome == "Galeão" and resultado.trecho_de_retorno.distancia_em_metros == 21000
    _dia, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    assert {t.papel: t.tipo_do_ponto for t in novos} == {"ida": "hospedagem", "retorno": "aeroporto_de_saida"}
    assert {t.papel: t.id_parada for t in novos} == {"ida": e.id, "retorno": f.id}


def test_calculo_sem_hospedagem_localizada_mantem_a_chamada_de_antes_e_avisa(monkeypatch):
    servico, ids, (hotel, _a1, _c, _d), id_do_dia = _cenario_do_calculo()
    hotel.id_lugar = None  # hotel sem local confirmado
    chamadas = _medir_com(monkeypatch, [TrechoMedido(2000, 600, None)])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1 and chamadas[0][0][3] == []  # origem e destino são as duas atividades, sem intermediário
    assert resultado.trecho_de_ida is None and resultado.trecho_de_retorno is None
    assert resultado.origem_do_dia.tipo == "atividade" and resultado.inicio_do_dia_motivo == "comeca_na_primeira_atividade"
    assert any("hospedagem do dia não tem local confirmado" in aviso for aviso in resultado.avisos)
    _dia, novos = servico._trechos_da_hospedagem.substituir_do_dia.await_args.args
    assert novos == []  # e o que ficou antigo é apagado


def test_disponibilidade_informa_os_trechos_extras_previstos():
    servico, _ids, _p, id_do_dia = _cenario_do_calculo()
    disponibilidade = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia))
    assert disponibilidade.pode_calcular and disponibilidade.trechos_extras_previstos == ["ida", "retorno"]


# ---------- leitura aditiva: roteiro completo e viagem ----------


def _servico_do_roteiro(viagem_extra=None, lugares_extra=(), gravados=()):
    servico = RoteiroCompletoServico(AsyncMock())
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_lugares", "_destinos", "_trajetos", "_trechos"):
        setattr(servico, nome, AsyncMock())
    # E3: o roteiro lê as paradas de todos os dias numa consulta; o mock a deriva do `listar` por dia (que cada teste configura)
    async def _paradas_dos_dias(ids):
        return [p for i in ids for p in await servico._paradas.listar(i)]

    servico._paradas.listar_dos_dias.side_effect = _paradas_dos_dias
    dia1, dia2 = SimpleNamespace(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1), titulo_do_dia=None), SimpleNamespace(
        id=uuid.uuid4(), numero_do_dia=2, data_dia=date(2026, 12, 2), titulo_do_dia=None)
    ids = {n: uuid.uuid4() for n in ("hotel", "a", "b")}
    lugares = [_lugar_orm(ids["hotel"], "-22.97", "-43.18", "Hotel"), _lugar_orm(ids["a"], "-22.91", "-43.21"), _lugar_orm(ids["b"], "-22.90", "-43.17"), *lugares_extra]
    hotel = _parada_orm(dia1.id, 1, ids["hotel"], "Hotel", "hospedagem")  # origem nula no banco = sugerida
    a = _parada_orm(dia2.id, 1, ids["a"], "A", "atracao")
    b = _parada_orm(dia2.id, 2, ids["b"], "B", "atracao")
    por_dia = {dia1.id: [hotel], dia2.id: [a, b]}
    viagem = SimpleNamespace(
        id=_VIAGEM, id_do_usuario=_CONTA, local_de_partida="SP", quantidade_de_viajantes=1, data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="moderado", orcamento_por_pessoa=None, moeda="BRL", atracoes=None, observacoes=None, resumo_do_roteiro=None,
        id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None, hora_de_chegada=None, hora_de_saida=None,
        antecedencia_da_saida_em_minutos=None,
    )
    for chave, valor in (viagem_extra or {}).items():
        setattr(viagem, chave, valor)
    servico._viagens.buscar_do_usuario.return_value = viagem
    servico._propostas.buscar_da_viagem.return_value = SimpleNamespace(id=_PROPOSTA, numero_da_proposta=1, status_exibicao="exibida", atual=True,
                                                                        data_inicio=date(2026, 12, 1), quantidade_de_dias=2)
    servico._destinos.listar.return_value = [SimpleNamespace(ordem_do_destino=1, nome_destino="Rio", cidade="Rio de Janeiro", pais="Brasil", sigla_do_pais="BR", quantidade_de_dias=2, id_lugar=None, id_google_cidade=None)]
    servico._dias.listar.return_value = [dia1, dia2]
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    servico._lugares.buscar_por_ids.return_value = lugares
    servico._trajetos.listar_por_saidas.return_value = []
    servico._trechos.listar_dos_dias.return_value = [g(dia2, a, b, ids) for g in gravados]
    return servico, (dia1, dia2), ids, (hotel, a, b)


def test_roteiro_completo_traz_hospedagem_do_dia_origem_destino_e_hospedagens_com_origem_sugerida():
    servico, (_d1, _d2), ids, (hotel, a, b) = _servico_do_roteiro()
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    dia2 = roteiro.dias[1]
    assert dia2.hospedagem_do_dia.nome == "Hotel" and dia2.hospedagem_do_dia.origem == "sugerida" and dia2.hospedagem_do_dia.e_sugestao is True
    assert dia2.hospedagem_do_dia.numero_do_dia_da_parada == 1 and dia2.hospedagem_do_dia.id_google.startswith("google-")
    assert dia2.origem_do_dia.tipo == "hospedagem" and dia2.inicio_do_dia_motivo == "sai_da_hospedagem"
    # D2: o último dia também termina no hotel
    assert dia2.destino_do_dia.tipo == "hospedagem" and dia2.destino_do_dia.nome == "Hotel"
    assert dia2.fim_do_dia_motivo == "retorna_a_hospedagem"
    assert dia2.trecho_de_ida is None and dia2.trecho_de_retorno is None  # ainda não calculado
    assert roteiro.dias[0].paradas[0].origem_da_hospedagem == "sugerida" and dia2.paradas[0].origem_da_hospedagem is None
    assert len(roteiro.hospedagens) == 1 and roteiro.hospedagens[0].e_sugestao and roteiro.hospedagens[0].destino.nome_destino == "Rio"
    assert roteiro.viagem.aeroporto_de_chegada is None and roteiro.viagem.aeroporto_de_saida is None
    corpo = roteiro.para_json()
    assert "id_google" in corpo["hospedagens"][0]["lugar"] and corpo["dias"][1]["hospedagem_do_dia"]["e_sugestao"] is True


def test_roteiro_completo_devolve_o_trecho_gravado_e_ignora_o_antigo():
    def gravado(papel, parada_de, lugar_de):
        def montar(dia2, a, b, ids):
            alvo = a if parada_de == "a" else b
            return SimpleNamespace(id_do_dia=dia2.id, papel=papel, id_parada=alvo.id, id_lugar=ids[lugar_de], tipo_do_ponto="hospedagem",
                                   transporte="carro", distancia_em_metros=6400, tempo_em_segundos=1080, data_calculo=_INSTANTE)
        return montar

    servico, *_ = _servico_do_roteiro(gravados=[gravado("ida", "a", "hotel"), gravado("retorno", "a", "hotel")])
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))
    dia2 = roteiro.dias[1]
    assert dia2.trecho_de_ida.distancia_em_metros == 6400 and dia2.trecho_de_ida.polilinha is None  # polilinha nunca é gravada
    assert dia2.trecho_de_ida.origem.nome == "Hotel" and dia2.trecho_de_ida.destino.nome == "A"
    # o retorno foi gravado para a parada "a", mas a última do dia é "b": trecho antigo, não vale
    assert dia2.trecho_de_retorno is None


def test_roteiro_completo_com_aeroportos_e_hora_nunca_presumida():
    galeao = _lugar_orm(uuid.uuid4(), "-22.81", "-43.25", "Aeroporto Internacional do Galeão")
    servico, *_ = _servico_do_roteiro(
        viagem_extra={"id_lugar_aeroporto_chegada": galeao.id, "id_lugar_aeroporto_saida": galeao.id, "hora_de_chegada": time(15, 30)},
        lugares_extra=[galeao],
    )
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    chegada, saida = roteiro.viagem.aeroporto_de_chegada, roteiro.viagem.aeroporto_de_saida
    assert chegada.lugar.nome_do_lugar.endswith("Galeão") and chegada.hora == time(15, 30) and chegada.antecedencia_em_minutos is None
    assert saida.hora is None  # a pessoa não disse: nunca inventada
    assert saida.antecedencia_em_minutos == 180 and saida.antecedencia_e_padrao is True
    # P11: o aeroporto de saída é o destino do ÚLTIMO dia; a origem é o hotel da véspera; o de chegada não é ponta
    # T17 (A3): o dia 1 só tem o hotel, mas com aeroporto de chegada localizado há o trecho aeroporto → hotel
    assert roteiro.dias[0].origem_do_dia.tipo == "aeroporto_de_chegada" and roteiro.dias[0].destino_do_dia.tipo == "hospedagem"
    assert roteiro.dias[0].trecho_de_chegada is None and roteiro.dias[0].situacao_dos_trechos_extras["chegada"].situacao == "sem_dados"
    assert roteiro.dias[1].origem_do_dia.tipo == "hospedagem" and roteiro.dias[1].destino_do_dia.tipo == "aeroporto_de_saida"
    assert roteiro.dias[1].fim_do_dia_motivo == "termina_no_aeroporto"
    assert roteiro.dias[1].destino_do_dia.id_da_parada is None and roteiro.dias[1].destino_do_dia.numero_do_dia_da_parada is None


def test_viagem_antiga_sem_nada_de_tarefa12_responde_como_antes():
    viagem = Viagem(
        id=_VIAGEM, id_do_usuario=_CONTA, local_de_partida="SP", quantidade_de_dias=2, quantidade_de_viajantes=1, data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="nao_definido", moeda="BRL", data_criacao=_INSTANTE, data_atualizacao=_INSTANTE,
    )
    saida = saida_da_viagem(viagem)
    assert saida.aeroporto_de_chegada is None and saida.aeroporto_de_saida is None
    galeao = _lugar_orm(uuid.uuid4(), "-22.81", "-43.25", "Galeão")
    viagem.id_lugar_aeroporto_saida, viagem.hora_de_saida = galeao.id, time(20, 0)
    com_voo = saida_da_viagem(viagem, {galeao.id: galeao})
    assert com_voo.aeroporto_de_saida.hora == time(20, 0) and com_voo.aeroporto_de_saida.lugar.nome_do_lugar == "Galeão"
    assert com_voo.aeroporto_de_chegada is None


# ---------- assistente: definir_hospedagem ----------


def _candidato(nome, cidade, pais, latitude, longitude, tipos, numero=1):
    return Candidato(numero=numero, id_google=f"g-{nome}", nome=nome, endereco=f"Rua {nome}", cidade=cidade, pais=pais, categoria=None,
                     latitude=Decimal(latitude), longitude=Decimal(longitude), sigla_do_pais="BR", tipos=tuple(tipos))


def _itens(*dicts):
    return [ItemDeOperacao.model_validate(_item(**d)) for d in dicts]


def _planejar(contexto, candidato, *itens, mensagem=None):
    return planejar_operacoes(contexto, _itens(*itens), mensagem, lambda ref: candidato if ref else None)


def _contexto_com_hotel():
    return _ctx(
        [_p("Hotel Mar", 1, _t("08:00"), _t("09:00"), "hospedagem", confirmado=True), _p("Museu", 2, _t("10:00"), _t("12:00"), confirmado=True)],
        [_p("Parque", 1, _t("10:00"), _t("12:00"), confirmado=True)],
    )


def test_definir_hospedagem_na_mesma_cidade_troca_o_hotel_sem_perguntar():
    hotel = _candidato("Hotel Novo", "Salvador", "Brasil", "-12.96", "-38.50", ["lodging", "hotel"])
    resultado = _planejar(_contexto_com_hotel(), hotel, dict(operacao="definir_hospedagem", lugar_ref="b1"))
    plano = resultado.plano

    assert plano.situacao == "validada" and plano.tipo_do_plano == "plano_composto"
    operacao = plano.operacoes[0]
    assert operacao.tipo == "definir_hospedagem" and operacao.nome_novo == "Hotel Novo" and operacao.nome_do_lugar_atual == "Hotel Mar"
    assert operacao.id_da_parada is not None and operacao.numero_do_dia == 1
    assert any("não uma reserva" in aviso for aviso in plano.avisos)
    assert plano.resumo_estruturado.mudancas == ["Hospedagem: Hotel Mar → Hotel Novo."]
    assert [(a.nome, a.acao) for a in plano.resumo_estruturado.afetadas] == [("Hotel Novo", "hospedagem_definida")]
    assert operacoes_executaveis(plano) is not None  # é gravável como confirmação (plano composto)
    assert resultado.candidatos == [hotel]  # o lugar vai no plano e só entra no catálogo na confirmação


def test_definir_hospedagem_de_outro_pais_e_recusada_com_alternativa():
    roma = _candidato("Hotel Roma Plaza", "Roma", "Itália", "41.90", "12.49", ["lodging", "hotel"])
    plano = _planejar(_contexto_com_hotel(), roma, dict(operacao="definir_hospedagem", lugar_ref="b1")).plano

    assert plano.situacao != "validada" and plano.codigo == "inviavel_geografico"
    assert "Roma" in plano.pergunta and "não faz parte desta viagem" in plano.pergunta and "Salvador" in plano.pergunta
    assert plano.opcoes == ["Procurar em Salvador", "Manter como está"] and plano.operacoes == []


def test_definir_hospedagem_recusa_lugar_que_nao_e_hospedagem():
    museu = _candidato("Museu X", "Salvador", "Brasil", "-12.97", "-38.5", ["museum", "tourist_attraction"])
    plano = _planejar(_contexto_com_hotel(), museu, dict(operacao="definir_hospedagem", lugar_ref="b1")).plano
    assert plano.codigo == "hospedagem_invalida" and "não aparece no mapa como hospedagem" in plano.pergunta


def test_definir_hospedagem_sem_lugar_pesquisado_nao_inventa_hotel():
    plano = _planejar(_contexto_com_hotel(), None, dict(operacao="definir_hospedagem", nome_novo="Hotel Fantasma")).plano
    assert plano.codigo == "hospedagem_sem_lugar" and plano.operacoes == []
    sem_ref = _planejar(_contexto_com_hotel(), None, dict(operacao="definir_hospedagem", lugar_ref="b9")).plano
    assert sem_ref.codigo == "lugar_desconhecido"


def test_definir_hospedagem_sem_hotel_no_roteiro_cria_no_1o_dia_sem_hora_inventada():
    contexto = _ctx([_p("Museu", 1, _t("10:00"), _t("12:00"), confirmado=True)], [_p("Parque", 1, _t("10:00"), _t("12:00"), confirmado=True)])
    hotel = _candidato("Hotel Novo", "Salvador", "Brasil", "-12.96", "-38.50", ["lodging"])
    plano = _planejar(contexto, hotel, dict(operacao="definir_hospedagem", lugar_ref="b1")).plano

    operacao = plano.operacoes[0]
    assert operacao.id_da_parada is None and operacao.id_da_nova_parada is not None and operacao.numero_do_dia == 1
    final = aplicar_ao_contexto(contexto, operacao)
    novo = final.proposta.dias[0].paradas[-1]
    assert novo.tipo_da_parada == "hospedagem" and novo.nome_da_parada == "Hotel Novo"
    assert novo.hora_de_inicio is None and novo.hora_de_fim is None  # horário de check-in não é inventado


def test_aplicar_definir_hospedagem_marca_informada_e_limpa_o_conteudo_do_hotel_antigo():
    dia = DiaAlvo(id=uuid.uuid4(), numero_do_dia=1, data_dia=date(2026, 12, 1), paradas=[])
    hotel = ParadaAlvo(id=uuid.uuid4(), id_do_dia=dia.id, ordem_no_dia=1, nome_da_parada="Hotel Mar", cidade="Salvador", pais="Brasil",
                       id_lugar=uuid.uuid4(), hora_de_inicio=time(8), hora_de_fim=time(9), tipo_da_parada="hospedagem",
                       descricao="Descrição do antigo", dicas=["x"], origem_da_hospedagem="sugerida")
    dia.paradas.append(hotel)
    novo_lugar = uuid.uuid4()
    operacao = OperacaoPlanejada(referencia="x", tipo="definir_hospedagem", entidade="dia", id_do_dia=dia.id, id_da_parada=hotel.id,
                                 numero_do_dia=1, nome_novo="Hotel Novo", cidade="Salvador", pais="Brasil", id_do_lugar=novo_lugar,
                                 explicacao="e", valida=True)

    efeito = aplicar_varias([operacao], [dia])
    atual = efeito.dias[0].paradas[0]
    assert atual.nome_da_parada == "Hotel Novo" and atual.id_lugar == novo_lugar and atual.tipo_da_parada == "hospedagem"
    assert atual.origem_da_hospedagem == "informada" and atual.descricao is None and atual.dicas is None
    assert (atual.hora_de_inicio, atual.hora_de_fim) == (time(8), time(9))  # o horário do hotel não muda
    assert hotel.origem_da_hospedagem == "sugerida"  # a lista recebida não é alterada


def test_a_troca_de_hotel_zera_a_origem_se_a_parada_deixa_de_ser_hospedagem():
    parada = Parada(id=uuid.uuid4(), id_do_dia=uuid.uuid4(), ordem_no_dia=1, nome_da_parada="X", cidade="Rio", pais="Brasil", tipo_da_parada="hospedagem",
                    origem_da_hospedagem="informada")
    from app.servicos.parada import _aplicar

    dados = SimpleNamespace(**{c: getattr(parada, c) for c in ("ordem_no_dia", "id_lugar", "nome_da_parada", "cidade", "pais", "hora_de_inicio", "hora_de_fim")},
                            horario_visita="ainda_nao_verificado", comentario=None, tipo_da_parada="atracao", atividade_principal=None,
                            descricao=None, destaques=None, dicas=None)
    _aplicar(parada, dados)
    assert parada.origem_da_hospedagem is None


# ---------- assistente: aeroportos ----------


def _contexto_do_rio(dias=2):
    """Roteiro no Rio de Janeiro (sem lugares confirmados: a cidade do dia basta para aceitar o aeroporto)."""

    dia1 = [_p("Chegada", 1, _t("08:00"), _t("09:00"), "chegada", cidade="Rio de Janeiro"),
            _p("Cristo", 2, _t("10:00"), _t("12:00"), cidade="Rio de Janeiro"),
            _p("Almoço", 3, _t("12:30"), _t("14:00"), "restaurante", cidade="Rio de Janeiro"),
            _p("Pão de Açúcar", 4, _t("16:00"), _t("18:00"), cidade="Rio de Janeiro")]
    dia2 = [_p("Lapa", 1, _t("10:00"), _t("12:00"), cidade="Rio de Janeiro"), _p("Jantar", 2, _t("17:30"), _t("19:00"), "restaurante", cidade="Rio de Janeiro")]
    contexto = _ctx(dia1, dia2, dias=dias)
    destino = DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=1, nome_destino="Rio de Janeiro", cidade="Rio de Janeiro")
    return contexto.model_copy(update={"destinos": [destino]})


def _galeao():
    return _candidato("Aeroporto Internacional do Galeão", "Rio de Janeiro", "Brasil", "-22.81", "-43.25", ["international_airport", "airport"])


def test_galeao_como_chegada_sem_hora_grava_o_aeroporto_e_pergunta_o_horario_sem_reorganizar_o_dia():
    contexto = _contexto_do_rio()
    resultado = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_chegada", lugar_ref="b1"))
    plano = resultado.plano

    assert plano.situacao == "validada" and [o.tipo for o in plano.operacoes] == ["definir_aeroporto_chegada"]  # só o aeroporto: nenhum horário mudou
    operacao = plano.operacoes[0]
    assert operacao.hora_do_voo is None and operacao.nome_novo == "Aeroporto Internacional do Galeão" and operacao.numero_do_dia == 1
    assert plano.informacoes_ausentes == ["hora_do_voo"]
    assert any("Ainda não sei o horário do voo de chegada" in aviso and "dia 1 não foi reorganizado" in aviso for aviso in plano.avisos)
    assert operacoes_executaveis(plano) is not None


def test_galeao_como_chegada_com_hora_reorganiza_so_o_dia_1():
    contexto = _contexto_do_rio()
    plano = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_chegada", lugar_ref="b1", hora_de_chegada="09:30")).plano

    assert plano.situacao == "validada" and plano.operacoes[0].tipo == "definir_aeroporto_chegada" and plano.operacoes[0].hora_do_voo == time(9, 30)
    assert plano.informacoes_ausentes == []
    assert any(o.tipo == "alterar_horarios" for o in plano.operacoes[1:])
    assert {o.numero_do_dia for o in plano.operacoes} == {1}  # os demais dias não mudam
    assert plano.resumo_estruturado.mudancas[0] == "Chegada: Aeroporto Internacional do Galeão às 09:30."


def test_galeao_como_saida_com_hora_encurta_o_ultimo_dia_e_informa_a_antecedencia():
    contexto = _contexto_do_rio()
    plano = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="21:00")).plano

    assert plano.situacao == "validada" and plano.operacoes[0].tipo == "definir_aeroporto_saida" and plano.operacoes[0].numero_do_dia == 2
    assert plano.operacoes[0].antecedencia_em_minutos is None  # a pessoa não pediu outra: vale o padrão do sistema
    assert any("3 h de antecedência" in aviso for aviso in plano.avisos)
    jantar = next(o for o in plano.operacoes if o.nome_da_parada == "Jantar")
    assert jantar.tipo == "alterar_horarios" and jantar.hora_de_fim == time(18, 0)  # 21:00 − 3 h


def test_ajustar_saida_pergunta_hora_quando_falta_e_nunca_inventa_voo():
    contexto = _contexto_do_rio()
    plano = _planejar(contexto, None, dict(operacao="ajustar_saida", numero_do_dia=None)).plano
    assert plano.codigo == "saida_sem_horario" and plano.operacoes == []
    assert "A que horas é o seu voo de saída" in plano.pergunta


def test_ajustar_saida_pergunta_o_que_fazer_com_o_que_nao_cabe_e_respeita_a_escolha():
    contexto = _contexto_do_rio()
    pergunta = _planejar(contexto, None, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="18:00")).plano  # limite 15:00; Lapa/Jantar passam
    assert pergunta.codigo == "saida_atividade_nao_cabe" and pergunta.opcoes == ["Retirar do roteiro", "Manter e mudar o horário do voo"]
    assert "Jantar" in pergunta.pergunta

    retirar = _planejar(contexto, None, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="18:00", se_nao_couber="retirar")).plano
    assert retirar.situacao == "validada" and retirar.tipo_do_plano == "ajustar_saida"
    assert retirar.operacoes[0].tipo == "definir_aeroporto_saida"
    assert {o.tipo for o in retirar.operacoes} == {"definir_aeroporto_saida", "remover_atividade"}
    assert retirar.operacoes[0].hora_do_voo == time(18, 0)

    manter = _planejar(contexto, None, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="18:00", se_nao_couber="manter")).plano
    assert manter.codigo == "saida_novo_horario" and "A que horas é o seu voo" in manter.pergunta


def test_ajustar_saida_com_antecedencia_dita_pela_pessoa_vale_a_dela():
    contexto = _contexto_do_rio()
    plano = _planejar(contexto, None, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="20:00", margem_minutos=120)).plano

    assert plano.situacao == "validada" and plano.operacoes[0].antecedencia_em_minutos == 120
    assert any("2 h de antecedência" in aviso for aviso in plano.avisos)
    jantar = next(o for o in plano.operacoes if o.nome_da_parada == "Jantar")
    assert jantar.hora_de_fim == time(18, 0)  # 20:00 − 2 h


def test_aeroporto_de_outra_cidade_e_recusado_e_lugar_que_nao_e_aeroporto_tambem():
    contexto = _contexto_do_rio()
    fora = _candidato("Aeroporto de Fiumicino", "Fiumicino", "Itália", "41.80", "12.25", ["international_airport"])
    plano = _planejar(contexto, fora, dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="20:00")).plano
    assert plano.codigo == "inviavel_geografico" and "Fiumicino" in plano.pergunta and plano.operacoes == []

    hotel = _candidato("Hotel Rio", "Rio de Janeiro", "Brasil", "-22.9", "-43.2", ["lodging"])
    invalido = _planejar(contexto, hotel, dict(operacao="definir_aeroporto_chegada", lugar_ref="b1")).plano
    assert invalido.codigo == "aeroporto_invalido"


def test_aeroporto_sem_nada_pede_o_aeroporto_em_vez_de_adivinhar():
    plano = _planejar(_contexto_do_rio(), None, dict(operacao="definir_aeroporto_chegada")).plano
    assert plano.codigo == "aeroporto_sem_dados"


def test_aplicar_aeroporto_nao_mexe_em_paradas_e_marca_o_dia_para_recalcular():
    contexto = _contexto_do_rio()
    plano = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_chegada", lugar_ref="b1")).plano
    operacao = plano.operacoes[0]
    dias = [
        DiaAlvo(id=d.id, numero_do_dia=d.numero_do_dia, data_dia=d.data_dia,
                paradas=[ParadaAlvo(id=p.id, id_do_dia=d.id, ordem_no_dia=p.ordem_no_dia, nome_da_parada=p.nome_da_parada, cidade=p.cidade,
                                    pais=p.pais, id_lugar=None, hora_de_inicio=p.hora_de_inicio, hora_de_fim=p.hora_de_fim) for p in d.paradas])
        for d in contexto.proposta.dias
    ]
    efeito = aplicar_varias([operacao], dias)
    assert [[(p.nome_da_parada, p.hora_de_inicio) for p in d.paradas] for d in efeito.dias] == [[(p.nome_da_parada, p.hora_de_inicio) for p in d.paradas] for d in dias]
    assert efeito.afetados == [dias[0].id] and efeito.retirar_trajetos is True


def test_aeroporto_de_voo_invalido_ou_sem_o_dado_necessario_pergunta():
    contexto = _contexto_do_rio()
    ruim = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="vinte horas")).plano
    assert ruim.codigo == "parametros_invalidos"
    margem = _planejar(contexto, _galeao(), dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="20:00", margem_minutos=2000)).plano
    assert margem.codigo == "margem_invalida"


# ---------- execução: viagem, mensagens e categoria Places ----------


class _RepositorioDeViagem:
    def __init__(self, viagem):
        self.viagem = viagem

    async def buscar_por_id(self, _id):
        return self.viagem

    async def atualizar(self, viagem):
        self.viagem = viagem


def _operacao_de_aeroporto(tipo, **campos):
    campos = {"numero_do_dia": 1, **campos}
    return OperacaoPlanejada(referencia=tipo, tipo=tipo, entidade="roteiro", id_do_dia=uuid.uuid4(), explicacao="e", valida=True, **campos)


def test_execucao_grava_aeroporto_e_hora_so_quando_informados(monkeypatch):
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, hora_de_chegada=time(9, 0), id_lugar_aeroporto_saida=None, hora_de_saida=None,
                             antecedencia_da_saida_em_minutos=None, data_atualizacao=None)
    repositorio = _RepositorioDeViagem(viagem)
    monkeypatch.setattr("app.servicos.execucao_de_alteracao.ViagemRepository", lambda _sessao: repositorio)
    execucao = ExecucaoDeAlteracao(None, None)
    galeao, galeao_saida = uuid.uuid4(), uuid.uuid4()

    asyncio.run(execucao._aplicar_na_viagem(None, uuid.uuid4(), [
        _operacao_de_aeroporto("definir_aeroporto_chegada", id_do_lugar=galeao),  # sem hora: a hora que já existia não some
        _operacao_de_aeroporto("definir_aeroporto_saida", id_do_lugar=galeao_saida, hora_do_voo=time(20, 0), antecedencia_em_minutos=120),
    ]))

    assert viagem.id_lugar_aeroporto_chegada == galeao and viagem.hora_de_chegada == time(9, 0)
    assert viagem.id_lugar_aeroporto_saida == galeao_saida and viagem.hora_de_saida == time(20, 0) and viagem.antecedencia_da_saida_em_minutos == 120
    assert viagem.data_atualizacao is not None

    asyncio.run(execucao._aplicar_na_viagem(None, uuid.uuid4(), [_operacao_de_aeroporto("definir_aeroporto_saida", hora_do_voo=time(21, 0))]))
    assert viagem.id_lugar_aeroporto_saida == galeao_saida and viagem.hora_de_saida == time(21, 0)  # só a hora (ajustar_saida)


def test_mensagens_naturais_de_sucesso():
    def linha(tipo="plano_composto", explicacao="Explicação."):
        return SimpleNamespace(tipo=tipo, explicacao=explicacao)

    hotel = _operacao_de_aeroporto("definir_hospedagem")
    chegada = _operacao_de_aeroporto("definir_aeroporto_chegada")
    saida = _operacao_de_aeroporto("definir_aeroporto_saida")
    horario = _operacao_de_aeroporto("alterar_horarios")
    assert _mensagem_de_sucesso(linha(), [hotel]) == "Pronto! A hospedagem foi atualizada no seu planejamento."
    com_lugar = _operacao_de_aeroporto("definir_aeroporto_chegada", nome_novo="Galeão")
    assert _mensagem_de_sucesso(linha(), [com_lugar, horario]) == "Pronto! O aeroporto de chegada foi registrado no seu planejamento."
    assert _mensagem_de_sucesso(linha(), [chegada, horario]) == "Pronto! O horário do voo foi registrado no seu planejamento."  # só a hora, sem lugar
    assert _mensagem_de_sucesso(linha(), [_operacao_de_aeroporto("definir_aeroporto_saida", nome_novo="Galeão")]) == "Pronto! O aeroporto de saída foi registrado no seu planejamento."
    assert _mensagem_de_sucesso(linha("ajustar_chegada", "Ajustar."), [chegada, horario]) == "Pronto! O dia 1 foi ajustado à sua chegada."
    assert _mensagem_de_sucesso(linha("ajustar_saida"), [saida, horario]) == "Pronto! O último dia foi ajustado ao seu voo."
    adicionar = _operacao_de_aeroporto("adicionar_parada")
    assert _mensagem_de_sucesso(linha(explicacao="Incluir X."), [hotel, adicionar]) == "Pronto! O lugar foi adicionado ao dia 1."
    assert _mensagem_de_sucesso(linha("alterar_horarios", "Mudar."), [horario]) == "Pronto! O horário foi atualizado."


def test_pesquisa_por_categoria_aeroporto_filtra_pela_familia_e_o_candidato_traz_os_tipos():
    def resultado(nome, tipos, principal):
        item = ResultadoDePesquisa(id_google=f"g-{nome}", nome_do_lugar=nome, cidade="Rio de Janeiro", pais="Brasil",
                                   latitude=Decimal("-22.8"), longitude=Decimal("-43.2"))
        item._tipos, item._tipo_principal = tipos, principal
        return item

    galeao = resultado("Aeroporto Internacional do Galeão", ["international_airport", "airport", "point_of_interest"], "international_airport")
    hotel = resultado("Hotel do Aeroporto", ["lodging", "hotel"], "hotel")
    pedido = PedidoDePesquisa(categoria="aeroporto", texto="Galeão", destino="Rio de Janeiro")
    achados = filtrar_por_categoria([galeao, hotel], pedido)

    assert [r.nome_do_lugar for r in achados] == ["Aeroporto Internacional do Galeão"]
    candidato = candidatos_da_pesquisa(achados)[0]
    assert "international_airport" in candidato.tipos and candidato.tipo_principal == "international_airport"


def test_item_do_modelo_aceita_as_operacoes_novas_e_o_esquema_da_ferramenta_as_lista():
    from app.ia.ferramentas import FERRAMENTAS, NOME_PROPOR

    propor = next(f for f in FERRAMENTAS if f["name"] == NOME_PROPOR)
    item = propor["parameters"]["properties"]["operacoes"]["items"]
    assert {"definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida", "ajustar_saida"} <= set(item["properties"]["operacao"]["enum"])
    assert "hora_de_saida" in item["properties"] and set(item["required"]) == set(item["properties"])
    with pytest.raises(ExecucaoRecusada):
        aplicar_varias([OperacaoPlanejada(referencia="x", tipo="adaptar_preferencias", entidade="roteiro", explicacao="e", valida=True)], [])


# ---------- gravação do plano: o que o cartão mostra é o que a confirmação guarda ----------


def test_gravar_plano_com_hotel_e_aeroporto_guarda_o_lugar_do_candidato_e_o_tipo_de_plano(monkeypatch):
    import json

    from app.repositorios.confirmacao import ConfirmacaoRepository
    from app.servicos.confirmacao_de_alteracao import gravar_plano, operacoes_da_linha

    contexto = _contexto_do_rio()
    galeao = _galeao()
    plano = _planejar(contexto, galeao, dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="21:00")).plano
    resultado = _planejar(contexto, galeao, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="21:00"))
    gravadas = []

    async def adicionar(_self, linha):
        linha.id = uuid.uuid4()
        gravadas.append(linha)
        return linha

    async def cancelar(_self, *_a):
        return 0

    monkeypatch.setattr(ConfirmacaoRepository, "adicionar", adicionar)
    monkeypatch.setattr(ConfirmacaoRepository, "cancelar_pendentes", cancelar)

    composto = asyncio.run(gravar_plano(SimpleNamespace(), _CONTA, _VIAGEM, None, contexto, plano, candidatos_das_operacoes=[galeao] + [None] * (len(plano.operacoes) - 1)))
    instrucao = asyncio.run(gravar_plano(SimpleNamespace(), _CONTA, _VIAGEM, None, contexto, resultado.plano, candidatos_das_operacoes=resultado.candidatos))

    assert [linha.tipo for linha in gravadas] == ["plano_composto", "ajustar_saida"]
    assert composto.pode_executar and instrucao.pode_executar and instrucao.tipo_do_plano == "ajustar_saida"
    primeira = gravadas[0].operacoes[0]
    assert primeira["tipo"] == "definir_aeroporto_saida" and primeira["hora_do_voo"] == "21:00:00"
    assert primeira["lugar_verificado"]["id_google"] == galeao.id_google  # o place_id vai dentro da operação, não ao catálogo
    json.dumps(gravadas[0].operacoes)
    # ida e volta: o que a execução lê é o que o plano mostrou
    lidas = operacoes_da_linha(gravadas[0])
    assert lidas[0].hora_do_voo == time(21, 0) and lidas[0].nome_novo == galeao.nome and lidas[0].lugar_verificado.id_google == galeao.id_google
    assert [o.tipo for o in operacoes_da_linha(gravadas[1])][0] == "definir_aeroporto_saida"


def test_dia_com_muitas_atividades_perde_so_os_trechos_extras_e_avisa(monkeypatch):
    servico, ids, (_hotel, _a1, _c, _d), id_do_dia = _cenario_do_calculo()
    # 26 atividades no dia 2: com origem e destino extras passaria de 25 intermediários na mesma chamada
    muitas = []
    lugares = list(servico._lugares.buscar_por_ids.return_value)
    for ordem in range(1, 27):
        lugar = uuid.uuid4()
        lugares.append(_lugar_orm(lugar, f"-22.{80 + ordem % 10}", f"-43.{10 + ordem}"))
        muitas.append(_parada_orm(id_do_dia, ordem, lugar, f"P{ordem}", "atracao"))
    antigo = servico._paradas.listar.side_effect
    servico._paradas.listar.side_effect = lambda dia, **k: muitas if dia == id_do_dia else antigo(dia, **k)
    servico._lugares.buscar_por_ids.return_value = lugares
    chamadas = _medir_com(monkeypatch, [TrechoMedido(10, 5, None)] * 25)

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1 and len(chamadas[0][0][3]) == 24  # as 26 atividades, origem e destino delas: como antes
    assert resultado.trecho_de_ida is None and resultado.trecho_de_retorno is None and len(resultado.trechos) == 25
    assert any("muitas atividades" in aviso for aviso in resultado.avisos)


# ---------- correções da revisão (B1, I1–I5, D9, D10) ----------


def _linha_composta(mundo, tipo_do_plano, operacoes):
    from app.modelos.confirmacao import Confirmacao
    from app.servicos.confirmacao_de_alteracao import operacao_para_json
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA as CONTA_X, _DIA, _PROPOSTA as PROPOSTA_X, _VIAGEM as VIAGEM_X

    from app.servicos.estado_do_roteiro import estado_do_roteiro
    from app.servicos.execucao_de_alteracao import _alvos
    mundo.linha = Confirmacao(
        id=_CONFIRMACAO, id_do_usuario=CONTA_X, id_da_viagem=VIAGEM_X, id_proposta=PROPOSTA_X, situacao="pendente", tipo=tipo_do_plano,
        entidade="dia", referencia=f"{tipo_do_plano}:{len(operacoes)}:x", numero_do_dia=1, explicacao="Ajustar o voo.", justificativa="",
        estado=estado_do_roteiro(PROPOSTA_X, _alvos([mundo.dia], [mundo.parada])), operacoes=[operacao_para_json(o) for o in operacoes],
    )
    return _DIA


def _ligar_viagem_falsa(monkeypatch):
    """Tudo o que `_confirmar` toca para aeroporto/hotel, sem banco: a viagem, o catálogo de lugares e os trechos."""

    from app.repositorios.lugar import LugarRepository
    from app.repositorios.trecho_da_hospedagem import TrechoDaHospedagemRepository
    from app.repositorios.viagem import ViagemRepository

    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, hora_de_chegada=None, id_lugar_aeroporto_saida=None, hora_de_saida=None,
                             antecedencia_da_saida_em_minutos=None, data_atualizacao=None)
    apagados = []

    async def buscar(_self, _id):
        return viagem

    async def excluir_das_paradas(_self, ids):
        apagados.append(list(ids))

    async def sem_lugar(_self, _id):
        return None

    async def adicionar(_self, lugar):
        lugar.id = uuid.uuid4()
        return lugar

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

    monkeypatch.setattr(ViagemRepository, "buscar_por_id", buscar)
    monkeypatch.setattr(TrechoDaHospedagemRepository, "excluir_das_paradas", excluir_das_paradas)
    monkeypatch.setattr(LugarRepository, "buscar_por_id_google", sem_lugar)
    monkeypatch.setattr(LugarRepository, "adicionar", adicionar)
    import tests.test_execucao_de_alteracao as base

    base._Sessao.begin_nested = lambda self: _Nested()
    return viagem, apagados


def test_B1_confirmar_ajustar_saida_so_com_hora_nao_da_409_de_cidade(monkeypatch):
    """Fluxo real de confirmação (`_confirmar`): o cartão de "meu voo sai às 20h" tem aeroporto sem lugar e sem cidade."""

    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA as CONTA_X, _VIAGEM as VIAGEM_X, _Mundo, _ligar, _rodar, _servico as servico_de

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    viagem, apagados = _ligar_viagem_falsa(monkeypatch)
    dia = _linha_composta(mundo, "ajustar_saida", [_operacao_de_aeroporto("definir_aeroporto_saida", hora_do_voo=time(20, 0)).model_copy(update={"id_do_dia": __import__("tests.test_execucao_de_alteracao", fromlist=["_DIA"])._DIA})])

    resultado = _rodar(servico_de(mundo, None).confirmar(CONTA_X, VIAGEM_X, _CONFIRMACAO))

    assert resultado.plano.executada is True and mundo.linha.situacao == "executada"
    assert viagem.hora_de_saida == time(20, 0) and viagem.id_lugar_aeroporto_saida is None
    assert resultado.mensagem.startswith("Pronto! O último dia foi ajustado ao seu voo.")
    assert apagados == [[]]  # G3: só hora do voo mudou: nenhum trecho de ida/retorno deixa de valer


def test_B1_confirmar_aeroporto_com_lugar_ainda_confere_a_cidade(monkeypatch):
    from app.erros import ExecucaoRecusada as Recusa
    from app.esquemas.alteracao import LugarVerificado
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA as CONTA_X, _DIA, _VIAGEM as VIAGEM_X, _Mundo, _ligar, _rodar, _servico as servico_de

    def lugar(nome, cidade, pais, lat, lon):
        return LugarVerificado(id_google=f"g-{nome}", nome_do_lugar=nome, cidade=cidade, pais=pais, latitude=Decimal(lat), longitude=Decimal(lon), sigla_do_pais="BR")

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    viagem, apagados = _ligar_viagem_falsa(monkeypatch)
    galeao = _operacao_de_aeroporto("definir_aeroporto_saida", nome_novo="Galeão", hora_do_voo=time(20, 0)).model_copy(
        update={"id_do_dia": _DIA, "lugar_verificado": lugar("Galeão", "Rio de Janeiro", "Brasil", "-22.81", "-43.25")})
    _linha_composta(mundo, "plano_composto", [galeao])

    resultado = _rodar(servico_de(mundo, None).confirmar(CONTA_X, VIAGEM_X, _CONFIRMACAO))
    assert resultado.mensagem.startswith("Pronto! O aeroporto de saída foi registrado") and viagem.id_lugar_aeroporto_saida is not None

    mundo2 = _Mundo()
    _ligar(monkeypatch, mundo2)
    fiumicino = galeao.model_copy(update={"nome_novo": "Fiumicino", "lugar_verificado": LugarVerificado(
        id_google="g-fiu", nome_do_lugar="Fiumicino", cidade="Fiumicino", pais="Itália", latitude=Decimal("41.8"), longitude=Decimal("12.25"), sigla_do_pais="IT")})
    _linha_composta(mundo2, "plano_composto", [fiumicino])
    with pytest.raises(Recusa) as erro:
        _rodar(servico_de(mundo2, None).confirmar(CONTA_X, VIAGEM_X, _CONFIRMACAO))
    assert erro.value.motivo == "cidade"


def test_B1_o_plano_de_ajustar_saida_gerado_pelo_planejador_e_confirmavel(monkeypatch):
    """O que o planejador realmente produz (não uma operação montada à mão) passa pelo mesmo laço de validação."""

    from app.servicos.execucao_de_alteracao import _valida_cidade

    plano = _planejar(_contexto_do_rio(), None, dict(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="21:00")).plano
    registro = plano.operacoes[0]
    assert registro.tipo == "definir_aeroporto_saida" and registro.lugar_verificado is None and registro.id_do_lugar is None
    assert not any(_valida_cidade(o) for o in plano.operacoes if o.tipo.startswith("definir_aeroporto"))


def test_I4_confirmar_hotel_apaga_trechos_so_do_dia_afetado(monkeypatch):
    from app.esquemas.alteracao import LugarVerificado
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA as CONTA_X, _DIA, _PARADA, _VIAGEM as VIAGEM_X, _Mundo, _ligar, _rodar, _servico as servico_de

    mundo = _Mundo()
    mundo.parada.tipo_da_parada = "hospedagem"
    _ligar(monkeypatch, mundo)
    _viagem, apagados = _ligar_viagem_falsa(monkeypatch)
    hotel = OperacaoPlanejada(
        referencia="h", tipo="definir_hospedagem", entidade="dia", id_do_dia=_DIA, id_da_parada=_PARADA, numero_do_dia=1, ordem_no_dia=1,
        nome_da_parada="Pão de Açúcar", nome_novo="Hotel Novo", cidade="Rio de Janeiro", pais="Brasil", explicacao="Trocar.", valida=True,
        lugar_verificado=LugarVerificado(id_google="g-h", nome_do_lugar="Hotel Novo", cidade="Rio de Janeiro", pais="Brasil", latitude=Decimal("-22.9"), longitude=Decimal("-43.2")),
    )
    _linha_composta(mundo, "plano_composto", [hotel])

    resultado = _rodar(servico_de(mundo, None).confirmar(CONTA_X, VIAGEM_X, _CONFIRMACAO))

    assert resultado.mensagem.startswith("Pronto! A hospedagem foi atualizada")
    assert mundo.parada.origem_da_hospedagem == "informada" and mundo.parada.nome_da_parada == "Hotel Novo"
    assert apagados == [[_PARADA]]  # G3: só os trechos da parada cujo lugar mudou


# ---------- D9: hotel por faixa de dias ----------


def test_D9_bate_volta_sem_hotel_proprio_mantem_o_hotel_e_nao_e_troca_de_cidade():
    hotel = _lugar("Hotel Rio", "-22.97", "-43.18")
    rio_a, rio_b = _lugar("Cristo", "-22.95"), _lugar("Pão", "-22.91")
    peto = _lugar("Museu Imperial", "-22.51", "-43.17", "Petrópolis")
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel Rio", "hospedagem", hotel), _parada(2, "Cristo", lugar=rio_a)]),
        DiaDoPlano(2, [_parada(1, "Museu Imperial", lugar=peto, cidade="Petrópolis"), _parada(2, "Catedral", lugar=peto, cidade="Petrópolis")]),
        DiaDoPlano(3, [_parada(1, "Pão", lugar=rio_b), _parada(2, "Cristo", lugar=rio_a)]),
        DiaDoPlano(4, [_parada(1, "Cristo", lugar=rio_a), _parada(2, "Pão", lugar=rio_b)]),
    ]
    planos = planejar_dias(dias, _mapa(hotel, rio_a, rio_b, peto))

    assert planos[1].fim_motivo == "retorna_a_hospedagem"  # o dia seguinte não tem OUTRA hospedagem: não é troca de cidade
    assert planos[2].hospedagem.parada.nome_da_parada == "Hotel Rio" and planos[2].trechos_extras == ["ida", "retorno"]
    assert planos[2].origem.tipo == "hospedagem" and planos[2].destino.tipo == "hospedagem"
    assert planos[3].inicio_motivo == "sai_da_hospedagem"


def test_D9_hotel_em_municipio_vizinho_vale_nos_dias_seguintes():
    niteroi = _lugar("Hotel Niterói", "-22.88", "-43.10", "Niterói")
    a, b = _lugar("Cristo", "-22.95"), _lugar("Pão", "-22.91")
    dias = [
        DiaDoPlano(1, [_parada(1, "Cristo", lugar=a), _parada(2, "Hotel Niterói", "hospedagem", niteroi, "Niterói", origem="informada")]),
        DiaDoPlano(2, [_parada(1, "Pão", lugar=b), _parada(2, "Cristo", lugar=a)]),
        DiaDoPlano(3, [_parada(1, "Cristo", lugar=a), _parada(2, "Pão", lugar=b)]),
    ]
    planos = planejar_dias(dias, _mapa(niteroi, a, b))

    assert planos[1].fim_motivo == "retorna_a_hospedagem" and planos[1].hospedagem.origem == "informada"
    assert planos[2].hospedagem.parada.nome_da_parada == "Hotel Niterói" and planos[2].inicio_motivo == "sai_da_hospedagem"
    assert planos[2].fim_motivo == "retorna_a_hospedagem" and planos[2].trechos_extras == ["ida", "retorno"]
    assert planos[3].hospedagem.parada.cidade == "Niterói" and planos[3].ida is not None


def test_D9_novo_hotel_assume_a_faixa_e_hotel_sem_coordenada_nao_deixa_o_antigo_valer():
    h1, h2 = _lugar("Hotel A", "-22.97", "-43.18"), _lugar("Hotel B", "-22.80", "-43.30")
    a, b = _lugar("A"), _lugar("B", "-22.91")
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel A", "hospedagem", h1), _parada(2, "A", lugar=a)]),
        DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
        DiaDoPlano(3, [_parada(1, "Hotel B", "hospedagem", h2), _parada(2, "B", lugar=b)]),
        DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
    ]
    planos = planejar_dias(dias, _mapa(h1, h2, a, b))
    # D2: a véspera da troca volta ao hotel antigo; o dia da troca (3) sai dele e termina no novo
    assert planos[2].hospedagem.parada.nome_da_parada == "Hotel A" and planos[2].fim_motivo == "retorna_a_hospedagem"
    assert planos[3].origem.nome == "Hotel A" and planos[3].destino.nome == "Hotel B"
    assert planos[4].hospedagem.parada.nome_da_parada == "Hotel B"

    sem_local = [*dias[:2], DiaDoPlano(3, [_parada(1, "Hotel B", "hospedagem"), _parada(2, "B", lugar=b)]), dias[3]]
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto(sem_local, _mapa(h1, a, b), viagem)
    assert contexto.planos[4].hospedagem is None and contexto.planos[4].retorno is None  # nunca o hotel antigo no lugar do novo
    assert contexto.planos[4].ida is None  # D2: a noite 3 é do hotel sem coordenada: o dia 4 não sai do hotel antigo
    assert "não tem local confirmado" in contexto.avisos_do_dia(contexto.planos[4])[0]


def _contexto_rio_e_sao_paulo():
    rio = [_p("Hotel Rio", 1, _t("08:00"), _t("09:00"), "hospedagem", cidade="Rio de Janeiro"), _p("Cristo", 2, _t("10:00"), _t("12:00"), cidade="Rio de Janeiro")]
    sp = [_p("Ibirapuera", 1, _t("10:00"), _t("12:00"), cidade="São Paulo"), _p("MASP", 2, _t("14:00"), _t("16:00"), cidade="São Paulo")]
    contexto = _ctx(rio, sp, dias=2)
    destinos = [DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=1, nome_destino="Rio de Janeiro", cidade="Rio de Janeiro"),
                DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=2, nome_destino="São Paulo", cidade="São Paulo")]
    return contexto.model_copy(update={"destinos": destinos})


def test_I3_hotel_de_outra_cidade_nao_troca_o_unico_hotel_do_roteiro_e_entra_no_1o_dia_da_cidade():
    contexto = _contexto_rio_e_sao_paulo()
    hotel_sp = _candidato("Hotel Paulista", "São Paulo", "Brasil", "-23.55", "-46.63", ["lodging", "hotel"])
    plano = _planejar(contexto, hotel_sp, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano

    assert plano.situacao == "validada"
    operacao = plano.operacoes[0]
    assert operacao.id_da_parada is None and operacao.id_da_nova_parada is not None  # novo hotel, o do Rio fica
    assert operacao.numero_do_dia == 2 and operacao.cidade == "São Paulo"
    final = aplicar_ao_contexto(contexto, operacao)
    assert [p.nome_da_parada for p in final.proposta.dias[0].paradas if p.tipo_da_parada == "hospedagem"] == ["Hotel Rio"]
    assert [p.nome_da_parada for p in final.proposta.dias[1].paradas if p.tipo_da_parada == "hospedagem"] == ["Hotel Paulista"]


def test_I3_hotel_na_cidade_do_roteiro_troca_o_hotel_dela_e_municipio_vizinho_troca_o_unico_hotel():
    contexto = _contexto_rio_e_sao_paulo()
    novo_rio = _candidato("Hotel Leme", "Rio de Janeiro", "Brasil", "-22.96", "-43.17", ["lodging"])
    trocado = _planejar(contexto, novo_rio, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano.operacoes[0]
    assert trocado.id_da_parada is not None and trocado.nome_do_lugar_atual == "Hotel Rio"

    # município vizinho (≤ 100 km das paradas localizadas, D8): troca o único hotel da viagem
    unico = _ctx([_p("Hotel Mar", 1, _t("08:00"), _t("09:00"), "hospedagem", confirmado=True), _p("Museu", 2, _t("10:00"), _t("12:00"), confirmado=True)], dias=1)
    vizinho = _candidato("Hotel Lauro", "Lauro de Freitas", "Brasil", "-12.90", "-38.32", ["lodging"])
    plano = _planejar(unico, vizinho, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano
    assert plano.situacao == "validada" and plano.operacoes[0].id_da_parada is not None and plano.operacoes[0].cidade == "Lauro de Freitas"


# ---------- I5, D10 ----------


def test_I5_normalizar_escolha_cobre_definir_aeroporto_e_descarta_a_escolha_do_modelo():
    from app.ia.composto.linguagem import normalizar_escolha_da_chegada

    itens = _itens(dict(operacao="definir_aeroporto_chegada", lugar_ref="b1", hora_de_chegada="15:00", se_nao_couber="retirar"),
                   dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="20:00", se_nao_couber="passar_para_dia"))
    sem_apoio = normalizar_escolha_da_chegada(itens, "chego pelo Galeão às 15h e saio às 20h")
    assert [i.se_nao_couber for i in sem_apoio] == [None, None]  # a pessoa não escolheu: o modelo não escolhe por ela
    com_apoio = normalizar_escolha_da_chegada(itens[:1], "pode retirar o que não couber")
    assert com_apoio[0].se_nao_couber == "retirar"


def test_I5_dica_de_nao_cabe_repete_a_operacao_do_pedido_e_preserva_o_aeroporto():
    import json

    from app.ia.ferramentas import NOME_PROPOR, ExecutorDeFerramentas

    contexto = _contexto_do_rio()
    galeao = _galeao()
    item = {k: None for k in ItemDeOperacao.model_fields} | dict(operacao="definir_aeroporto_chegada", lugar_ref="b1", hora_de_chegada="17:00")
    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="chego pelo Galeão às 17h", recentes=(), pesquisar=None)
    executor.resolver = lambda ref: galeao
    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps({"operacoes": [item]}))))

    assert resposta["preparada"] is False and resposta["codigo"] == "chegada_atividade_nao_cabe"
    assert "chame definir_aeroporto_chegada de novo com os MESMOS parâmetros" in resposta["instrucao"]
    assert "lugar_ref" in resposta["instrucao"]


def test_D10_ajustar_saida_so_vale_para_o_ultimo_dia():
    plano = _planejar(_contexto_do_rio(), None, dict(operacao="ajustar_saida", numero_do_dia=1, hora_de_saida="20:00")).plano
    assert plano.codigo == "saida_dia_invalido" and "último dia da viagem (dia 2)" in plano.pergunta and plano.operacoes == []
    ok = _planejar(_contexto_do_rio(), None, dict(operacao="ajustar_saida", numero_do_dia=2, hora_de_saida="22:00")).plano
    assert ok.situacao == "validada"


def test_D10_ajustar_chegada_no_dia1_guarda_a_hora_e_em_outro_dia_nao():
    contexto = _contexto_do_rio()
    dia1 = _planejar(contexto, None, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="09:30")).plano
    assert dia1.operacoes[0].tipo == "definir_aeroporto_chegada" and dia1.operacoes[0].hora_do_voo == time(9, 30)
    assert dia1.operacoes[0].nome_novo is None and dia1.tipo_do_plano == "ajustar_chegada"
    assert dia1.resumo_estruturado.mudancas[-1] == "Voo de chegada às 09:30." or "Voo de chegada às 09:30." in dia1.resumo_estruturado.mudancas
    dia2 = _planejar(contexto, None, dict(operacao="ajustar_chegada", numero_do_dia=2, hora_de_chegada="09:30", se_nao_couber="retirar")).plano
    assert all(o.tipo != "definir_aeroporto_chegada" for o in dia2.operacoes)


def test_D10_dia_com_uma_atividade_mede_ida_e_retorno(monkeypatch):
    servico, ids, (_hotel, _a1, c, d), id_do_dia = _cenario_do_calculo()
    uma = [c]
    antigo = servico._paradas.listar.side_effect
    servico._paradas.listar.side_effect = lambda dia, **k: uma if dia == id_do_dia else antigo(dia, **k)
    disponibilidade = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia))
    assert disponibilidade.pode_calcular is True and disponibilidade.codigo_calcular is None

    chamadas = _medir_com(monkeypatch, [TrechoMedido(6400, 1080, "ida"), TrechoMedido(7100, 1200, "volta")])
    # dia 2 é o do meio num roteiro de 3 dias: sai e volta ao hotel
    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert len(chamadas) == 1 and len(chamadas[0][0][3]) == 1  # hotel → atividade → hotel
    assert resultado.trechos == [] and resultado.trecho_de_ida.distancia_em_metros == 6400 and resultado.trecho_de_retorno.distancia_em_metros == 7100


def test_D10_dia_com_uma_atividade_e_sem_hospedagem_continua_indisponivel():
    servico, _ids, (hotel, _a1, c, _d), id_do_dia = _cenario_do_calculo()
    hotel.id_lugar = None
    antigo = servico._paradas.listar.side_effect
    servico._paradas.listar.side_effect = lambda dia, **k: [c] if dia == id_do_dia else antigo(dia, **k)
    disponibilidade = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia))
    assert disponibilidade.pode_calcular is False and disponibilidade.codigo_calcular == "dia_com_menos_de_duas_paradas"


def test_M2_patch_de_parada_limpa_a_origem_quando_o_tipo_muda_e_marca_informada_ao_trocar_o_hotel():
    from app.esquemas.parada import AtualizacaoDeParada
    from app.servicos.parada import ParadaServico

    def servico_com(parada):
        servico = ParadaServico(AsyncMock())
        servico._viagens, servico._propostas, servico._dias = AsyncMock(), AsyncMock(), AsyncMock()
        servico._viagens.pertence_ao_usuario.return_value = servico._propostas.pertence_a_viagem.return_value = servico._dias.pertence_a_proposta.return_value = True
        servico._paradas = AsyncMock()
        servico._paradas.buscar_do_dia.return_value = parada
        servico._lugares = AsyncMock()
        return servico

    parada = Parada(id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=1, nome_da_parada="Hotel", cidade="Rio", pais="Brasil", tipo_da_parada="hospedagem",
                    origem_da_hospedagem="sugerida", horario_visita="ainda_nao_verificado")
    asyncio.run(servico_com(parada).atualizar(_CONTA, _VIAGEM, _PROPOSTA, _DIA, parada.id, AtualizacaoDeParada(id_lugar=uuid.uuid4())))
    assert parada.origem_da_hospedagem == "informada"  # a pessoa trocou o LUGAR do hotel: deixou de ser sugestão do ViaGen (N7)
    asyncio.run(servico_com(parada).atualizar(_CONTA, _VIAGEM, _PROPOSTA, _DIA, parada.id, AtualizacaoDeParada(tipo_da_parada="atracao")))
    assert parada.tipo_da_parada == "atracao" and parada.origem_da_hospedagem is None


# ---------- re-revisão (D11): N1, N2, N3, N4, N5, N7 ----------


def test_N1_o_mesmo_hotel_repetido_em_dias_seguidos_nao_e_troca_de_cidade():
    hotel = _lugar("Hotel Copacabana", "-22.97", "-43.18")
    a, b = _lugar("A"), _lugar("B", "-22.91")
    # roteiro antigo: o modelo repetiu o hotel (mesmo lugar) no dia 2 e no dia 3
    dias = [DiaDoPlano(n, [_parada(1, "Hotel Copacabana", "hospedagem", hotel), _parada(2, "A", lugar=a), _parada(3, "B", lugar=b)]) for n in (1, 2, 3)]
    planos = planejar_dias(dias, _mapa(hotel, a, b))

    assert planos[1].fim_motivo == "termina_na_ultima_atividade_ultimo_dia" or planos[1].fim_motivo == "retorna_a_hospedagem"
    assert planos[1].fim_motivo == "retorna_a_hospedagem" and planos[1].retorno is not None  # nunca "troca de cidade"
    assert planos[2].fim_motivo == "retorna_a_hospedagem"
    assert all("troca_de_cidade" not in (p.fim_motivo or "") for p in planos.values())


def test_N1_hotel_sem_lugar_repetido_pelo_nome_tambem_e_continuacao_e_outro_lugar_e_troca():
    a = _lugar("A")
    sem_local = [DiaDoPlano(n, [_parada(1, "Hotel X", "hospedagem"), _parada(2, "A", lugar=a)]) for n in (1, 2, 3)]
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto(sem_local, _mapa(a), viagem)
    assert all(p.fim_motivo != "termina_na_ultima_atividade_troca_de_cidade" for p in contexto.planos.values())

    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.80", "-43.30")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "Hotel 2", "hospedagem", h2), _parada(2, "A", lugar=a)])]
    troca = planejar_dias(dias, _mapa(h1, h2, a))
    assert troca[1].fim_motivo == "retorna_a_hospedagem" and troca[1].destino.nome == "Hotel 1"
    assert troca[2].origem.nome == "Hotel 1"  # o último dia não tem pernoite: usa o hotel da véspera nas duas pontas


def test_N3_dia_sem_hotel_vigente_antes_do_primeiro_hotel_diz_sem_hospedagem():
    a, b, hotel = _lugar("A"), _lugar("B", "-22.91"), _lugar("Hotel", "-22.97", "-43.18")
    dias = [DiaDoPlano(1, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
            DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
            DiaDoPlano(3, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]),
            DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)])]
    planos = planejar_dias(dias, _mapa(a, b, hotel))
    assert planos[2].fim_motivo == "termina_na_ultima_atividade_sem_hospedagem" and planos[2].retorno is None
    assert planos[1].fim_motivo == "termina_na_ultima_atividade_sem_hospedagem"
    assert planos[4].fim_motivo == "retorna_a_hospedagem"  # D2: o último dia também volta ao hotel (o do dia 3)


def _contexto_rio_e_sp_com_hotel_so_no_rio():
    def rio(nome, ordem, h, tipo="atracao"):
        parada = _p(nome, ordem, _t(f"{h}:00"), _t(f"{int(h) + 2:02d}:00"), tipo, cidade="Rio de Janeiro")
        return parada.model_copy(update={"lugar": parada.lugar or _lugar_do_contexto(nome, "-22.95", "-43.20", "Rio de Janeiro")})

    def sp(nome, ordem, h):
        parada = _p(nome, ordem, _t(f"{h}:00"), _t(f"{int(h) + 2:02d}:00"), cidade="São Paulo")
        return parada.model_copy(update={"lugar": _lugar_do_contexto(nome, "-23.55", "-46.63", "São Paulo")})

    base = _ctx([rio("Hotel Rio", 1, "08", "hospedagem"), rio("Cristo", 2, "10")], [rio("Pão", 1, "10")], dias=5)
    d3 = base.proposta.dias[0].model_copy(update={"id": uuid.uuid4(), "numero_do_dia": 3, "paradas": [rio("Lapa", 1, "10")]})
    d4 = base.proposta.dias[0].model_copy(update={"id": uuid.uuid4(), "numero_do_dia": 4, "paradas": [sp("Ibirapuera", 1, "10")]})
    d5 = base.proposta.dias[0].model_copy(update={"id": uuid.uuid4(), "numero_do_dia": 5, "paradas": [sp("MASP", 1, "10")]})
    dias = [*base.proposta.dias, d3, d4, d5]
    destinos = [DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=1, nome_destino="Rio de Janeiro", cidade="Rio de Janeiro"),
                DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=2, nome_destino="São Paulo", cidade="São Paulo")]
    return base.model_copy(update={"destinos": destinos, "proposta": base.proposta.model_copy(update={"dias": dias})})


def _lugar_do_contexto(nome, lat, lon, cidade):
    from app.servicos.contexto_da_viagem import LugarDoContexto

    return LugarDoContexto(id=uuid.uuid4(), nome_do_lugar=nome, endereco_completo=None, cidade=cidade, pais="Brasil", sigla_do_pais="BR",
                           latitude=Decimal(lat), longitude=Decimal(lon))


def test_N2_hotel_em_guarulhos_com_rio_e_sp_nao_troca_o_hotel_do_rio():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    guarulhos = _candidato("Hotel Guarulhos", "Guarulhos", "Brasil", "-23.45", "-46.53", ["lodging"])  # ~20 km de SP, ~360 km do Rio
    plano = _planejar(contexto, guarulhos, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano

    assert plano.situacao == "validada"
    operacao = plano.operacoes[0]
    assert operacao.id_da_parada is None and operacao.id_da_nova_parada is not None  # hotel NOVO
    assert operacao.numero_do_dia == 4 and operacao.nome_do_lugar_atual is None  # no 1º dia perto dele (SP), não no Rio
    final = aplicar_ao_contexto(contexto, operacao)
    hoteis = {d.numero_do_dia: [p.nome_da_parada for p in d.paradas if p.tipo_da_parada == "hospedagem"] for d in final.proposta.dias}
    assert hoteis[1] == ["Hotel Rio"] and hoteis[4] == ["Hotel Guarulhos"]


def test_N2_hotel_perto_do_rio_em_municipio_vizinho_troca_o_hotel_do_rio_e_longe_de_tudo_e_recusado():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    niteroi = _candidato("Hotel Niterói", "Niterói", "Brasil", "-22.88", "-43.10", ["lodging"])
    plano = _planejar(contexto, niteroi, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano
    assert plano.operacoes[0].id_da_parada is not None and plano.operacoes[0].nome_do_lugar_atual == "Hotel Rio"

    longe = _candidato("Hotel Manaus", "Manaus", "Brasil", "-3.10", "-60.02", ["lodging"])
    recusa = _planejar(contexto, longe, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano
    assert recusa.codigo == "inviavel_geografico"


def test_N4_o_registro_da_hora_do_voo_nao_conta_no_teto_de_8_operacoes():
    from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES

    # chegada às 21h: as 8 atividades do dia saem (8 operações) e o registro da hora do voo seria a 9ª
    paradas = [_p(f"Atividade {i}", i, _t(f"{9 + i:02d}:00"), _t(f"{9 + i:02d}:50")) for i in range(1, 9)]
    contexto = _ctx(paradas, dias=1)
    plano = _planejar(contexto, None, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="21:00", se_nao_couber="retirar")).plano

    assert plano.situacao == "validada", plano.resumo
    assert len(plano.operacoes) == MAXIMO_DE_OPERACOES and operacoes_executaveis(plano) is not None
    assert [o.tipo for o in plano.operacoes] == ["remover_atividade"] * 8 and not any(o.tipo == "definir_aeroporto_chegada" for o in plano.operacoes)
    carregam = [o for o in plano.operacoes if o.registra_voo == "chegada"]
    assert len(carregam) == 1 and carregam[0].hora_do_voo == time(21, 0)  # o registro foi mesclado, não perdido

    # com 7 atividades continua a operação própria (9 não é pedido; 8 = 7 + registro)
    sete = _planejar(_ctx(paradas[:7], dias=1), None, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="21:00", se_nao_couber="retirar")).plano
    assert sete.operacoes[0].tipo == "definir_aeroporto_chegada" and len(sete.operacoes) == 8 and all(o.registra_voo is None for o in sete.operacoes)

    # 9 atividades que saem passam do teto de verdade: continua pedindo para dividir
    nove = [_p(f"Atividade {i}", i, _t(f"{8 + i:02d}:00"), _t(f"{8 + i:02d}:50")) for i in range(1, 10)]
    recusado = _planejar(_ctx(nove, dias=1), None, dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="21:00", se_nao_couber="retirar")).plano
    assert recusado.codigo == "muitas_operacoes"


def test_N4_hora_do_voo_mesclada_chega_a_viagem_sem_gravar_aeroporto(monkeypatch):
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, hora_de_chegada=None, id_lugar_aeroporto_saida=None, hora_de_saida=None,
                             antecedencia_da_saida_em_minutos=None, data_atualizacao=None)
    monkeypatch.setattr("app.servicos.execucao_de_alteracao.ViagemRepository", lambda _sessao: _RepositorioDeViagem(viagem))
    operacao = OperacaoPlanejada(referencia="x", tipo="alterar_horarios", entidade="parada", id_do_dia=uuid.uuid4(), id_da_parada=uuid.uuid4(),
                                 id_do_lugar=uuid.uuid4(), hora_do_voo=time(21, 0), antecedencia_em_minutos=120, registra_voo="saida",
                                 explicacao="e", valida=True)
    asyncio.run(ExecucaoDeAlteracao(None, None)._aplicar_na_viagem(None, uuid.uuid4(), [operacao]))
    assert viagem.hora_de_saida == time(21, 0) and viagem.antecedencia_da_saida_em_minutos == 120
    assert viagem.id_lugar_aeroporto_saida is None and viagem.hora_de_chegada is None


def test_N5_reverter_apaga_trechos_e_so_bloqueia_por_confirmacao_pendente():
    from pathlib import Path

    texto = (Path(__file__).resolve().parents[1] / "db" / "migracoes" / "2026-11-23-hospedagem-aeroportos-trechos-reverter.sql").read_text()
    assert "SELECT 1 FROM trechos_da_hospedagem" not in texto  # os trechos são cache recalculável: não bloqueiam
    assert "DROP TABLE IF EXISTS trechos_da_hospedagem" in texto
    assert "WHERE situacao = 'pendente'" in texto  # só a pendente bloqueia
    assert "UPDATE confirmacoes SET tipo = 'plano_composto' WHERE tipo = 'ajustar_saida'" in texto  # o histórico encerrado fica
    assert "origem_da_hospedagem = 'informada'" in texto and "'sugerida'" in texto


def test_N7_patch_so_do_nome_mantem_a_origem_e_a_troca_de_lugar_marca_informada():
    from app.esquemas.parada import AtualizacaoDeParada
    from app.servicos.parada import ParadaServico

    def servico_com(parada):
        servico = ParadaServico(AsyncMock())
        servico._viagens, servico._propostas, servico._dias = AsyncMock(), AsyncMock(), AsyncMock()
        servico._viagens.pertence_ao_usuario.return_value = servico._propostas.pertence_a_viagem.return_value = servico._dias.pertence_a_proposta.return_value = True
        servico._paradas = AsyncMock()
        servico._paradas.buscar_do_dia.return_value = parada
        servico._lugares = AsyncMock()
        servico._lugares.existe.return_value = True
        return servico

    parada = Parada(id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=1, nome_da_parada="Hotel Atlantico", cidade="Rio", pais="Brasil", tipo_da_parada="hospedagem",
                    origem_da_hospedagem="sugerida", horario_visita="ainda_nao_verificado")
    asyncio.run(servico_com(parada).atualizar(_CONTA, _VIAGEM, _PROPOSTA, _DIA, parada.id, AtualizacaoDeParada(nome_da_parada="Hotel Atlântico")))
    assert parada.origem_da_hospedagem == "sugerida"  # erro de digitação corrigido: continua a sugestão do ViaGen
    asyncio.run(servico_com(parada).atualizar(_CONTA, _VIAGEM, _PROPOSTA, _DIA, parada.id, AtualizacaoDeParada(id_lugar=uuid.uuid4())))
    assert parada.origem_da_hospedagem == "informada"


# ---------- ressalvas finais (R1, R2) ----------


def test_R1_hotel_repetido_no_meio_ou_no_fim_do_dia_2_nao_tira_a_ida_do_dia_2():
    hotel = _lugar("Hotel", "-22.97", "-43.18")
    a, b = _lugar("A"), _lugar("B", "-22.91")
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]),
        DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "Hotel", "hospedagem", hotel), _parada(3, "B", lugar=b)]),  # repetido no meio
        DiaDoPlano(3, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b), _parada(3, "Hotel", "hospedagem", hotel)]),  # repetido no fim
        DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "B", lugar=b)]),
    ]
    planos = planejar_dias(dias, _mapa(hotel, a, b))

    assert planos[2].hospedagem.numero_do_dia == 1  # a faixa começa na PRIMEIRA ocorrência
    assert planos[2].inicio_motivo == "sai_da_hospedagem" and planos[2].ida is not None and planos[2].origem.tipo == "hospedagem"
    assert planos[2].fim_motivo == "retorna_a_hospedagem" and planos[2].trechos_extras == ["ida", "retorno"]
    assert planos[3].inicio_motivo == "sai_da_hospedagem" and planos[3].fim_motivo == "retorna_a_hospedagem"
    assert all(p.tipo_da_parada != "hospedagem" for p in (planos[3].primeira, planos[3].ultima))  # o hotel repetido não é atividade
    assert planos[4].hospedagem.numero_do_dia == 1 and planos[4].ida is not None


def test_R1_hotel_repetido_como_primeira_ou_ultima_parada_do_dia_nao_pede_trecho_de_zero_metros():
    hotel = _lugar("Hotel", "-22.97", "-43.18")
    a = _lugar("A")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a), _parada(3, "Hotel", "hospedagem", hotel)]),
            DiaDoPlano(3, [_parada(1, "A", lugar=a), _parada(2, "A", lugar=a)])]
    dia2 = planejar_dias(dias, _mapa(hotel, a))[2]
    # D2: a parada repetida do hotel não é atividade nem waypoint: as pontas são o hotel, ida/retorno continuam existindo
    assert dia2.inicio_motivo == "sai_da_hospedagem" and dia2.ida is not None and dia2.primeira.nome_da_parada == "A"
    assert dia2.fim_motivo == "retorna_a_hospedagem" and dia2.retorno is not None and dia2.ultima.nome_da_parada == "A"


def test_R1_o_hotel_novo_continua_sendo_troca_e_assume_a_faixa():
    h1, h2 = _lugar("Hotel 1", "-22.97", "-43.18"), _lugar("Hotel 2", "-22.80", "-43.30")
    a = _lugar("A")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel 1", "hospedagem", h1), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "A", lugar=a), _parada(2, "Hotel 1", "hospedagem", h1)]),
            DiaDoPlano(3, [_parada(1, "Hotel 2", "hospedagem", h2), _parada(2, "A", lugar=a)]),
            DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "A", lugar=a)])]
    planos = planejar_dias(dias, _mapa(h1, h2, a))
    assert planos[2].hospedagem.numero_do_dia == 1  # o hotel repetido no dia 2 não reabre a faixa
    assert planos[2].fim_motivo == "retorna_a_hospedagem" and planos[2].destino.nome == "Hotel 1"  # a noite 2 ainda é do hotel 1
    assert planos[3].origem.nome == "Hotel 1" and planos[3].destino.nome == "Hotel 2"
    assert planos[4].hospedagem.parada.nome_da_parada == "Hotel 2"


def test_R2_a_opcao_da_pergunta_ambigua_diz_o_que_acontece_com_o_dia_1():
    from app.ia.composto.hospedagem import _perto  # noqa: F401  (o ramo sem dias próximos é o da pergunta)

    # hotel de município "da viagem pelo nome" mas sem nenhuma parada localizada perto: pergunta com o texto coerente
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    sem_pontos = contexto.model_copy(update={"proposta": contexto.proposta.model_copy(update={"dias": [
        d.model_copy(update={"paradas": [p.model_copy(update={"lugar": None}) for p in d.paradas]}) for d in contexto.proposta.dias]})})
    candidato = _candidato("Hotel Longe", "Niterói", "Brasil", "-22.88", "-43.10", ["lodging"])
    # `lugar_verificado_aceito` precisa passar: Niterói é cidade do roteiro aqui (destino Rio); força o ramo da pergunta
    sem_pontos = sem_pontos.model_copy(update={"destinos": [*sem_pontos.destinos, DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=3, nome_destino="Niterói", cidade="Niterói")]})
    pergunta = _planejar(sem_pontos, candidato, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano

    assert pergunta.codigo == "hospedagem_ambigua"
    assert pergunta.opcoes[-1] == "Trocar a hospedagem do dia 1"  # o dia 1 já tem hotel: a escolha troca esse hotel
    assert not any("Incluir como nova" in o for o in pergunta.opcoes)
    # e a escolha tem o efeito dito: numero_do_dia=1 troca o hotel do dia 1
    troca = _planejar(sem_pontos, candidato, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=1)).plano.operacoes[0]
    assert troca.id_da_parada is not None and troca.numero_do_dia == 1 and troca.nome_do_lugar_atual == "Hotel Rio"


# ---------- achados do Tester (D12): G1, G2, G3 ----------


def _rio_e_sp_sem_hotel_em_sp():
    hotel = _lugar("Hotel Rio", "-22.97", "-43.18")
    rio = [_lugar(n, f"-22.9{i}", f"-43.2{i}") for i, n in enumerate("ABC")]
    sp = [_lugar(n, f"-23.5{i}", f"-46.6{i}", "São Paulo") for i, n in enumerate("DE")]
    petropolis = _lugar("Museu Imperial", "-22.51", "-43.17", "Petrópolis")
    niteroi = _lugar("Hotel Niterói", "-22.88", "-43.10", "Niterói")
    dias = [
        DiaDoPlano(1, [_parada(1, "Hotel Rio", "hospedagem", hotel), _parada(2, "A", lugar=rio[0])]),
        DiaDoPlano(2, [_parada(1, "Museu", lugar=petropolis, cidade="Petrópolis"), _parada(2, "B", lugar=rio[1])]),  # bate-volta
        DiaDoPlano(3, [_parada(1, "C", lugar=rio[2]), _parada(2, "A", lugar=rio[0])]),
        DiaDoPlano(4, [_parada(1, "D", lugar=sp[0], cidade="São Paulo"), _parada(2, "E", lugar=sp[1], cidade="São Paulo")]),
        DiaDoPlano(5, [_parada(1, "E", lugar=sp[1], cidade="São Paulo"), _parada(2, "D", lugar=sp[0], cidade="São Paulo")]),
    ]
    return dias, _mapa(hotel, petropolis, niteroi, *rio, *sp)


def test_G2_dia_em_outra_cidade_sem_hotel_proprio_fica_sem_hospedagem_e_avisa():
    dias, lugares = _rio_e_sp_sem_hotel_em_sp()
    viagem = SimpleNamespace(id_lugar_aeroporto_chegada=None, id_lugar_aeroporto_saida=None)
    contexto = construir_contexto(dias, lugares, viagem)
    planos = contexto.planos

    assert planos[2].hospedagem is not None and planos[2].trechos_extras == ["ida", "retorno"]  # bate-volta Petrópolis (~50 km): herda
    assert planos[3].hospedagem is not None and planos[3].fim_motivo == "retorna_a_hospedagem"
    for numero in (4, 5):  # São Paulo está a ~360 km do hotel do Rio
        plano = planos[numero]
        assert plano.hospedagem is None and plano.hospedagem_distante is True
        assert plano.ida is None and plano.retorno is None and plano.trechos_extras == []
        assert plano.inicio_motivo == "comeca_na_primeira_atividade"
        assert plano.fim_motivo in ("termina_na_ultima_atividade_sem_hospedagem", "termina_na_ultima_atividade_ultimo_dia")
    assert planos[4].fim_motivo == "termina_na_ultima_atividade_sem_hospedagem"
    assert contexto.avisos_do_dia(planos[4]) == ["Sem hospedagem definida nesta cidade; peça ao assistente para incluir o hotel."]
    assert contexto.avisos_do_dia(planos[3]) == []


def test_G2_niteroi_continua_herdando_e_dia_sem_parada_localizada_herda_sem_gerar_viagem():
    hotel = _lugar("Hotel", "-22.97", "-43.18")
    niteroi, a = _lugar("Praia de Icaraí", "-22.90", "-43.11", "Niterói"), _lugar("A")
    dias = [DiaDoPlano(1, [_parada(1, "Hotel", "hospedagem", hotel), _parada(2, "A", lugar=a)]),
            DiaDoPlano(2, [_parada(1, "Icaraí", lugar=niteroi, cidade="Niterói"), _parada(2, "A", lugar=a)]),
            DiaDoPlano(3, [_parada(1, "Livre", "livre"), _parada(2, "Almoço", "restaurante")]),  # nada localizado
            DiaDoPlano(4, [_parada(1, "A", lugar=a), _parada(2, "Icaraí", lugar=niteroi, cidade="Niterói")])]
    planos = planejar_dias(dias, _mapa(hotel, niteroi, a))
    assert planos[2].hospedagem is not None and planos[2].ida is not None
    # sem paradas localizadas não há origem, destino nem trecho: herdar o hotel não produz nenhuma viagem (decisão de segurança)
    assert planos[3].hospedagem is not None and planos[3].origem is None and planos[3].trechos_extras == []
    assert planos[4].hospedagem is not None and planos[4].ida is not None


def test_G2_o_dia_do_proprio_check_in_nunca_fica_sem_hotel_e_o_roteiro_completo_traz_o_aviso():
    servico, (_d1, _d2), ids, (_hotel, a, b) = _servico_do_roteiro()
    longe = _lugar_orm(uuid.uuid4(), "-23.55", "-46.63", "Ibirapuera")  # São Paulo, o hotel está no Rio
    servico._lugares.buscar_por_ids.return_value = [*servico._lugares.buscar_por_ids.return_value, longe]
    a.id_lugar = b.id_lugar = longe.id  # as atividades do dia 2 passam a ser em São Paulo
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    dia1, dia2 = roteiro.dias
    assert dia1.hospedagem_do_dia is not None and dia1.avisos == []
    assert dia2.hospedagem_do_dia is None and dia2.origem_do_dia.tipo == "atividade"
    assert dia2.fim_do_dia_motivo in ("termina_na_ultima_atividade_ultimo_dia", "termina_na_ultima_atividade_sem_hospedagem")
    assert dia2.avisos == ["Sem hospedagem definida nesta cidade; peça ao assistente para incluir o hotel."]
    assert roteiro.hospedagens and roteiro.hospedagens[0].parada.numero_do_dia == 1  # o hotel do Rio continua listado


def test_G1_dia_que_pode_calcular_so_pelos_trechos_extras_nao_traz_o_motivo_de_duas_paradas():
    servico, _ids, (_hotel, _a1, c, _d), id_do_dia = _cenario_do_calculo()
    antigo = servico._paradas.listar.side_effect
    servico._paradas.listar.side_effect = lambda dia, **k: [c] if dia == id_do_dia else antigo(dia, **k)
    disponibilidade = asyncio.run(servico.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia))

    assert disponibilidade.pode_calcular is True
    assert disponibilidade.motivo is None or "duas paradas" not in disponibilidade.motivo
    assert not hasattr(disponibilidade, "codigo_propor")  # Etapa 3: a ação "propor ordem" saiu do contrato

    sem_hotel, _i, (hotel, _a, c2, _d2), id2 = _cenario_do_calculo()
    hotel.id_lugar = None
    antigo2 = sem_hotel._paradas.listar.side_effect
    sem_hotel._paradas.listar.side_effect = lambda dia, **k: [c2] if dia == id2 else antigo2(dia, **k)
    indisponivel = asyncio.run(sem_hotel.disponibilidade_do_dia(_CONTA, _VIAGEM, _PROPOSTA, id2))
    assert indisponivel.pode_calcular is False and "duas paradas" in indisponivel.motivo  # aqui a frase continua valendo


def test_G3_trocar_o_hotel_so_apaga_trechos_das_paradas_cujo_lugar_mudou(monkeypatch):
    from app.esquemas.alteracao import LugarVerificado
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA as CONTA_X, _DIA, _PARADA, _VIAGEM as VIAGEM_X, _Mundo, _ligar, _rodar, _servico as servico_de

    mundo = _Mundo()
    mundo.parada.tipo_da_parada = "hospedagem"
    _ligar(monkeypatch, mundo)
    _viagem, apagados = _ligar_viagem_falsa(monkeypatch)
    hotel = OperacaoPlanejada(
        referencia="h", tipo="definir_hospedagem", entidade="dia", id_do_dia=_DIA, id_da_parada=_PARADA, numero_do_dia=1, ordem_no_dia=1,
        nome_da_parada="Pão de Açúcar", nome_novo="Hotel Novo", cidade="Rio de Janeiro", pais="Brasil", explicacao="Trocar.", valida=True,
        lugar_verificado=LugarVerificado(id_google="g-h", nome_do_lugar="Hotel Novo", cidade="Rio de Janeiro", pais="Brasil", latitude=Decimal("-22.9"), longitude=Decimal("-43.2")),
    )
    _linha_composta(mundo, "plano_composto", [hotel])
    _rodar(servico_de(mundo, None).confirmar(CONTA_X, VIAGEM_X, _CONFIRMACAO))
    assert apagados == [[_PARADA]]  # só a parada que mudou de lugar; a "ida aeroporto → 1ª atividade" de outra parada fica


def test_G3_a_ida_gravada_do_hotel_some_quando_o_hotel_troca_no_roteiro_completo():
    novo_hotel = _lugar_orm(uuid.uuid4(), "-22.99", "-43.20", "Hotel Novo")
    servico, (d1, d2), ids, (hotel, a, b) = _servico_do_roteiro(lugares_extra=[novo_hotel])
    primeira = _parada_orm(d1.id, 1, ids["a"], "A", "atracao")
    hotel.ordem_no_dia = 2
    por_dia = {d1.id: [primeira, hotel], d2.id: [a, b]}
    servico._paradas.listar.side_effect = lambda dia, **_k: por_dia[dia]
    ida = SimpleNamespace(id_do_dia=d1.id, papel="ida", id_parada=primeira.id, id_lugar=ids["hotel"], tipo_do_ponto="hospedagem",
                          transporte="carro", distancia_em_metros=6400, tempo_em_segundos=1080, data_calculo=_INSTANTE)
    servico._trechos.listar_dos_dias.return_value = [ida]
    antes = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))
    assert antes.dias[0].trecho_de_ida.distancia_em_metros == 6400 and antes.dias[0].hospedagem_do_dia.nome == "Hotel"

    hotel.id_lugar = novo_hotel.id  # a troca do hotel (a confirmação também marca 'informada')
    hotel.origem_da_hospedagem = "informada"
    depois = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))
    assert depois.dias[0].hospedagem_do_dia.latitude == Decimal("-22.99") and depois.dias[0].hospedagem_do_dia.origem == "informada"
    assert depois.dias[0].trecho_de_ida is None  # a medição era do hotel antigo: não vale para o novo (recalcular)



# ---------- defeito da bateria real: esquemas da ferramenta de ponta a ponta (sem mockar a validação) ----------


def test_categorias_de_busca_sao_as_mesmas_em_todos_os_esquemas_do_caminho():
    """ferramenta (enum enviado ao modelo) = argumentos = consulta geográfica = pedido de pesquisa = famílias do Google."""

    from typing import get_args

    from app.esquemas.pesquisa_lugar import CategoriaDeLugar
    from app.ia.ferramentas import CATEGORIAS, FERRAMENTAS, NOME_PESQUISAR, ArgumentosDePesquisa
    from app.ia.prompts.saida import ConsultaGeografica
    from app.mapas.pesquisa import _ROTULOS

    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    no_modelo = {c for c in ferramenta["parameters"]["properties"]["categoria"]["enum"] if c is not None}
    esquemas = {
        "ArgumentosDePesquisa": set(get_args(ArgumentosDePesquisa.model_fields["categoria"].annotation)[0].__args__),
        "ConsultaGeografica": set(get_args(ConsultaGeografica.model_fields["categoria"].annotation)[0].__args__),
        "CategoriaDeLugar": set(get_args(CategoriaDeLugar)),
        "rotulos": set(_ROTULOS),
    }
    assert no_modelo == set(CATEGORIAS) and "aeroporto" in no_modelo
    for nome, valores in esquemas.items():
        assert valores == no_modelo, f"{nome} diverge do que a ferramenta oferece ao modelo: {valores ^ no_modelo}"


@pytest.mark.parametrize("categoria", ["restaurante", "cafeteria", "bar", "balada", "museu", "parque", "compras", "hospedagem", "aeroporto", "ponto_turistico", "atracao", "atividade", "outros"])
def test_pesquisar_lugares_aceita_cada_categoria_oferecida_ao_modelo(categoria):
    """Os argumentos EXATOS que o modelo envia (todos os campos do esquema strict) passam pela validação real e chegam à busca."""

    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, ExecutorDeFerramentas

    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    argumentos = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": categoria, "texto": "Galeão" if categoria == "aeroporto" else None, "cidade": "Rio de Janeiro"}
    buscas = []

    async def pesquisar(_configuracao, pedido):
        buscas.append(pedido)
        return []

    executor = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="chego pelo Galeão", recentes=(), pesquisar=pesquisar)
    resposta = json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, json.dumps(argumentos))))

    assert "Argumentos inválidos" not in json.dumps(resposta, ensure_ascii=False), resposta
    assert len(buscas) >= 1 and buscas[0].categoria == categoria  # a busca chegou ao Google (mockado) com a categoria pedida


def test_propor_alteracao_aceita_os_itens_exatos_do_modelo_para_cada_operacao_nova():
    """Cada operação nova, com TODOS os campos do esquema strict, passa por `ArgumentosDeProposta` e chega ao planejador."""

    import json

    from app.ia.composto.tipos import OPERACOES_DO_PEDIDO
    from app.ia.ferramentas import FERRAMENTAS, NOME_PROPOR, ArgumentosDeProposta, ExecutorDeFerramentas

    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PROPOR)
    item = ferramenta["parameters"]["properties"]["operacoes"]["items"]
    assert set(item["properties"]["operacao"]["enum"]) == set(OPERACOES_DO_PEDIDO)
    base = {campo: None for campo in item["required"]}
    pedidos = [
        base | dict(operacao="definir_hospedagem", lugar_ref="b1"),
        base | dict(operacao="definir_aeroporto_chegada", lugar_ref="b1", hora_de_chegada="15:00"),
        base | dict(operacao="definir_aeroporto_saida", lugar_ref="b1", hora_de_saida="20:00", margem_minutos=120),
        base | dict(operacao="ajustar_saida", hora_de_saida="20:00", se_nao_couber="retirar"),
        base | dict(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="15:00", se_nao_couber="adaptar"),
    ]
    for pedido in pedidos:
        ArgumentosDeProposta.model_validate({"operacoes": [pedido]})  # validação real, sem mock

    galeao = _galeao()
    executor = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="chego pelo Galeão às 15h", recentes=(galeao,), pesquisar=None)
    resposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, json.dumps({"operacoes": [pedidos[1]]}))))
    assert "Argumentos inválidos" not in json.dumps(resposta, ensure_ascii=False) and "Falha interna" not in json.dumps(resposta, ensure_ascii=False), resposta
    assert resposta.get("preparada") in (True, False)  # chegou ao planejador (pergunta ou cartão), nunca ao erro de esquema


def test_operacao_com_registra_voo_atravessa_json_do_plano_e_volta():
    """`registra_voo` (e os tipos novos) sobrevivem ao ciclo plano → JSON da confirmação → operação lida pela execução."""

    from app.servicos.confirmacao_de_alteracao import operacao_para_json

    for tipo in ("definir_hospedagem", "definir_aeroporto_chegada", "definir_aeroporto_saida"):
        operacao = OperacaoPlanejada(referencia=tipo, tipo=tipo, entidade="dia", id_do_dia=uuid.uuid4(), explicacao="e", valida=True,
                                     hora_do_voo=time(9, 0), registra_voo="chegada" if tipo.endswith("chegada") else None)
        lida = OperacaoPlanejada.model_validate({**operacao_para_json(operacao), "valida": True})
        assert lida.tipo == tipo and lida.hora_do_voo == time(9, 0) and lida.registra_voo == operacao.registra_voo


# ---------- defeitos D2 e D3 da bateria real ----------


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        ("Meu voo sai às 21h.", {"sentido": "saida", "hora": "21:00"}),
        ("meu voo de volta é às 20h30", {"sentido": "saida", "hora": "20:30"}),
        ("Meu voo de saída é 19:45", {"sentido": "saida", "hora": "19:45"}),
        ("Meu voo chega às 15h", {"sentido": "chegada", "hora": "15:00"}),
        ("o avião pousa às 9h", {"sentido": "chegada", "hora": "09:00"}),
        ("Meu voo sai às 21h no último dia.", None),  # já traz o dia: o fluxo normal serve
        ("meu voo sai às 21h do dia 3", None),
        ("saio do hotel às 8h", None),  # sem palavra de voo
        ("meu voo chega às 15h e sai às 21h", None),  # duas horas: o modelo decide
        ("meu voo sai às 21h e chega às 21h", None),
        ("Qual a previsão do tempo?", None),
    ],
)
def test_D2_voo_citado_detecta_hora_de_voo_sem_dia(mensagem, esperado):
    from app.ia.voo_citado import voo_citado

    assert voo_citado(_contexto_do_rio(), mensagem) == esperado


def test_D2_a_dica_manda_chamar_ajustar_saida_no_ultimo_dia_sem_perguntar_a_antecedencia():
    from app.ia.voo_citado import dica_de_voo, voo_citado

    dica = dica_de_voo(voo_citado(_contexto_do_rio(), "Meu voo sai às 21h"))
    assert dica["voo_informado_pela_pessoa"] == "saida" and dica["hora_do_voo"] == "21:00"
    assert "ÚLTIMO dia" in dica["orientacao"] and "ajustar_saida" in dica["orientacao"] and "NUNCA pergunte a antecedência" in dica["orientacao"]
    assert "numero_do_dia" in dica["orientacao"]  # diz para NÃO passar o dia
    chegada = dica_de_voo({"sentido": "chegada", "hora": "15:00"})
    assert "dia 1" in chegada["orientacao"] and "ajustar_chegada" in chegada["orientacao"]


def test_D2_sem_proposta_a_rodada_e_forcada_uma_vez_e_so_quando_o_modelo_nao_propos():
    from app.ia.ferramentas import NOME_PROPOR, ExecutorDeFerramentas

    executor = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="Meu voo sai às 21h", recentes=(), pesquisar=None)
    executor.voo_esperado = {"sentido": "saida", "hora": "21:00"}
    saida = SimpleNamespace(intencao="esclarecimento", texto="Certo — vou ajustar a saída no último dia. Qual a antecedência?")

    primeira = executor.revisar(saida)
    assert primeira is not None and primeira[1] == NOME_PROPOR
    assert "ajustar_saida com hora_de_saida=21:00" in primeira[0] and "Não pergunte a antecedência" in primeira[0]
    assert executor.revisar(saida) is None  # só uma vez por turno

    outro = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="Meu voo sai às 21h", recentes=(), pesquisar=None)
    outro.voo_esperado = {"sentido": "saida", "hora": "21:00"}
    outro.houve_proposta = True  # o modelo já chamou propor_alteracao
    assert outro.revisar(saida) is None


def test_D2_turno_completo_a_dica_chega_ao_modelo_e_o_plano_sai_com_antecedencia_padrao(monkeypatch):
    import json

    from app.ia.ferramentas import NOME_PROPOR
    from tests.test_assistente_b2 import _Modelo, _plano_de, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    vistos = []

    async def roteiro(executar):
        # o "modelo" segue a dica: chama a ferramenta com o item exato do esquema (sem numero_do_dia, sem margem)
        await executar(NOME_PROPOR, _plano_de(_item(operacao="ajustar_saida", numero_do_dia=None, hora_de_saida="21:00")))
        return _saida("Preparado.", "alteracao")

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo), "Meu voo sai às 21h.")
    entrada = json.dumps(modelo.chamadas[0]["entrada"], ensure_ascii=False)
    assert "dica_de_voo" in entrada and "voo_informado_pela_pessoa" in entrada and "21:00" in entrada
    assert resultado.plano.pode_executar is True and resultado.plano.tipo_do_plano == "ajustar_saida"
    assert any("3 h de antecedência" in aviso for aviso in resultado.plano.avisos)
    assert not vistos


def _resultado_de_hotel(nome, cidade, lat, lon, tipos=("lodging", "hotel"), endereco=None):
    item = ResultadoDePesquisa(id_google=f"g-{nome}", nome_do_lugar=nome, cidade=cidade, pais="Brasil", sigla_do_pais="BR",
                               latitude=Decimal(lat), longitude=Decimal(lon), endereco_completo=endereco)
    item._tipos, item._tipo_principal = list(tipos), tipos[0]
    return item


def _executor_de_pesquisa(contexto, resultados, mensagem="quero um hotel"):
    from app.ia.ferramentas import ExecutorDeFerramentas

    buscas = []

    async def pesquisar(_configuracao, pedido):
        buscas.append(pedido)
        return list(resultados)

    return ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=mensagem, recentes=(), pesquisar=pesquisar), buscas


def _chamar_pesquisa(executor, **campos):
    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR

    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    argumentos = {campo: None for campo in ferramenta["parameters"]["required"]} | campos  # os argumentos exatos do esquema strict
    return json.loads(asyncio.run(executor.executar(NOME_PESQUISAR, json.dumps(argumentos))))


def test_D3_hotel_em_municipio_vizinho_e_pesquisado_e_vira_candidato():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    niteroi = _resultado_de_hotel("Hotel Niterói", "Niterói", "-22.88", "-43.10")
    executor, buscas = _executor_de_pesquisa(contexto, [niteroi])

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Niterói")

    assert "erro" not in resposta and len(buscas) == 1  # antes: "A cidade não pertence à viagem", 0 buscas
    assert [c["nome"] for c in resposta["candidatos"]] == ["Hotel Niterói"]
    assert executor.plano_recusado is None
    # e o plano com esse candidato passa pela viabilidade (≤ 100 km das paradas localizadas do Rio)
    executor_do_plano = executor.resolver("b1")
    assert executor_do_plano is not None and executor_do_plano.cidade == "Niterói"
    plano = _planejar(contexto, executor_do_plano, dict(operacao="definir_hospedagem", lugar_ref="b1", numero_do_dia=None)).plano
    assert plano.situacao == "validada" and plano.operacoes[0].cidade == "Niterói"


def test_D3_resultado_longe_da_viagem_e_descartado_e_a_resposta_e_estruturada():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    longe = _resultado_de_hotel("Hotel Longe", "Manaus", "-3.10", "-60.02")  # a busca por "Niterói" devolveu um homônimo distante
    executor, buscas = _executor_de_pesquisa(contexto, [longe])

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Niterói")

    assert len(buscas) == 1 and "erro" in resposta and "perto desta viagem" in resposta["erro"]
    assert executor.plano_recusado.codigo == "inviavel_geografico" and executor.plano_recusado.opcoes[-1] == "Manter como está"


def test_D3_cidade_distante_conhecida_continua_barrada_antes_de_gastar_busca_e_sai_estruturada():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, buscas = _executor_de_pesquisa(contexto, [_resultado_de_hotel("Hotel Roma", "Roma", "41.9", "12.5")])

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Roma")

    assert buscas == [] and "não pertence à viagem" in resposta["erro"]
    assert executor.plano_recusado.codigo == "inviavel_geografico" and "Roma" in executor.plano_recusado.pergunta
    assert executor.plano_recusado.opcoes  # alternativa estruturada, não só texto livre do modelo


def test_D3_aeroporto_em_municipio_vizinho_e_aceito_e_atracao_em_cidade_fora_do_roteiro_continua_barrada():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    aeroporto = _resultado_de_hotel("Aeroporto de Jacarepaguá", "Rio de Janeiro", "-22.99", "-43.37", ("airport",))
    executor, buscas = _executor_de_pesquisa(contexto, [aeroporto])
    ok = _chamar_pesquisa(executor, categoria="aeroporto", texto="aeroporto", cidade="Duque de Caxias")
    assert "erro" not in ok and len(buscas) == 1 and ok["candidatos"][0]["nome"] == "Aeroporto de Jacarepaguá"

    # T11: atração/restaurante/bar etc. seguem com a regra estrita (a mudança é só para hospedagem e aeroporto)
    executor2, buscas2 = _executor_de_pesquisa(contexto, [])
    barrada = _chamar_pesquisa(executor2, categoria="restaurante", texto="restaurante", cidade="Niterói")
    assert buscas2 == [] and "não pertence à viagem" in barrada["erro"] and executor2.plano_recusado is None


def test_D3_hotel_em_roma_vira_resposta_estruturada_mesmo_se_o_modelo_responder_so_com_texto(monkeypatch):
    from tests.test_assistente_b2 import _Modelo, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)

    async def roteiro(_executar):
        return _saida("Roma não faz parte desta viagem. Posso ajudar com o hotel no Rio.", "esclarecimento")  # texto livre, sem ferramenta

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Quero ficar num hotel em Roma.")

    assert resultado.plano.codigo == "inviavel_geografico" and resultado.plano.situacao != "validada"
    assert "Roma" in resultado.plano.pergunta and resultado.plano.opcoes == ["Procurar em Rio de Janeiro", "Manter como está"]
    assert resultado.plano.pode_executar is False


def test_D3_deteccao_de_hospedagem_fora_da_viagem_nao_confunde_nome_de_lugar_nem_pedido_comum():
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    contexto = _contexto_do_rio()
    assert hospedagem_fora_da_viagem(contexto, "Quero ficar num hotel em Roma") == "Roma"
    assert hospedagem_fora_da_viagem(contexto, "quero um aeroporto de saída em Lisboa") == "Lisboa"
    assert hospedagem_fora_da_viagem(contexto, "Troque meu hotel para o Hotel Roma Plaza") is None  # nome de lugar
    assert hospedagem_fora_da_viagem(contexto, "quero um hotel em Niterói") is None  # vizinho: não é cidade distante conhecida
    assert hospedagem_fora_da_viagem(contexto, "o que fazer em Roma?") is None  # sem pedido de hotel/aeroporto
    assert hospedagem_fora_da_viagem(contexto, "troque meu hotel no Rio") is None


# ---------- correções finais do assistente (revisão + reteste da bateria real) ----------


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        # I1: período por extenso
        ("meu voo sai às 9h da noite", {"sentido": "saida", "hora": "21:00"}),
        ("meu voo sai às 9 horas da noite", {"sentido": "saida", "hora": "21:00"}),
        ("meu voo sai às 9 da noite", {"sentido": "saida", "hora": "21:00"}),
        ("meu voo sai às 9 e meia da noite", {"sentido": "saida", "hora": "21:30"}),
        ("meu voo de volta é às 3 da tarde", {"sentido": "saida", "hora": "15:00"}),
        ("meu voo de volta sai às 8 da manhã", {"sentido": "saida", "hora": "08:00"}),
        ("meu voo sai às 12 da noite", None),  # meia-noite ou meio-dia? o modelo pergunta
        # I2: voo de ida = chegada; ida com volta = sem sentido
        ("meu voo de ida sai às 10h", {"sentido": "chegada", "hora": "10:00"}),
        ("o voo de ida decola às 7h", {"sentido": "chegada", "hora": "07:00"}),
        ("meu voo de ida e volta sai às 10h", None),
        ("a passagem de ida e volta, o voo sai às 10h", None),
        # I3: o sentido só se liga a palavra de voo; duração/atraso não é horário de voo
        ("Saio do hotel às 8h para o aeroporto", None),
        ("quero dar uma volta perto do aeroporto às 15h", None),
        ("o voo de volta atrasou 2h", None),
        ("o voo dura 2h e sai às 20h", {"sentido": "saida", "hora": "20:00"}),
        ("o voo leva 3h, chega às 15h", {"sentido": "chegada", "hora": "15:00"}),
        ("chego no aeroporto às 15h", None),  # "aeroporto" sozinho não basta
        ("chego às 10h e volto às 20h", None),
        ("saio do hotel às 8h e meu voo sai às 11h", None),  # duas horas na mesma oração
    ],
)
def test_I1_I2_I3_voo_citado_periodo_ida_e_contexto(mensagem, esperado):
    from app.ia.voo_citado import voo_citado

    assert voo_citado(_contexto_do_rio(), mensagem) == esperado


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        ("Quero ficar num hotel em Roma", "Roma"),
        ("quero um aeroporto de saída em Lisboa", "Lisboa"),
        ("troque a hospedagem para um hotel em Paris", "Paris"),
        # I4: a cidade distante é ORIGEM, comparação ou lembrança: não é o lugar do hotel/aeroporto pedido
        ("Chego ao aeroporto do Galeão vindo de Paris às 10h", None),
        ("Meu voo sai de Lisboa e chego no aeroporto às 15h", None),
        ("Fiquei num hotel em Paris ano passado, quero algo parecido aqui", None),
        ("hotel no estilo de Paris", None),
        ("Troque meu hotel para o Hotel Roma Plaza", None),
        ("o que fazer em Roma?", None),
    ],
)
def test_I4_hospedagem_fora_da_viagem_so_quando_a_cidade_e_o_lugar_pedido(mensagem, esperado):
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), mensagem) == esperado


def test_M_a_a_rodada_do_voo_tem_flag_propria_e_nao_mexe_na_rodada_forcada_da_afirmacao():
    from app.ia.ferramentas import ExecutorDeFerramentas

    executor = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="Meu voo sai às 21h", recentes=(), pesquisar=None)
    executor.voo_esperado = {"sentido": "saida", "hora": "21:00"}
    assert executor.revisar(SimpleNamespace(intencao="esclarecimento", texto="Vou ajustar.")) is not None
    assert executor.voo_forcado is True and executor.rodada_forcada is False  # a flag da rodada de afirmação segue intacta
    # outra rodada forçada (afirmação) ainda pode ocorrer no mesmo turno: a do voo não a consome
    outro = ExecutorDeFerramentas(configuracao=None, contexto=_contexto_do_rio(), mensagem="x", recentes=(), pesquisar=None)
    outro.rodada_forcada = True
    outro.voo_esperado = {"sentido": "saida", "hora": "21:00"}
    assert outro.revisar(SimpleNamespace(intencao="esclarecimento", texto="ok")) is not None  # antes: bloqueada pela flag compartilhada


def test_D3b_municipio_pedido_substitui_a_cidade_que_o_modelo_trocou_e_a_busca_vai_a_ele():
    from app.ia.destino_citado import municipio_vizinho_pedido
    from app.ia.ferramentas import ExecutorDeFerramentas

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    assert municipio_vizinho_pedido(contexto, "Quero ficar num hotel em Niterói, troque a hospedagem.") == "Niterói"
    assert municipio_vizinho_pedido(contexto, "troque meu hotel no Rio") is None  # apelido da cidade do roteiro
    assert municipio_vizinho_pedido(contexto, "hotel em Roma") is None  # distante: outro caminho

    niteroi = _resultado_de_hotel("Hotel Niterói", "Niterói", "-22.88", "-43.10")
    executor, buscas = _executor_de_pesquisa(contexto, [niteroi], "Quero ficar num hotel em Niterói")
    executor.municipio_pedido = "Niterói"
    # o modelo real pesquisou cidade='Rio de Janeiro' (o que a bateria viu)
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Rio de Janeiro")

    assert "erro" not in resposta and len(buscas) == 1
    assert "Niterói" in buscas[0].destino  # a busca foi ao município pedido, não ao Rio
    assert resposta["candidatos"][0]["nome"] == "Hotel Niterói"
    # categoria que não é hospedagem/aeroporto não é redirecionada
    outro, buscas2 = _executor_de_pesquisa(contexto, [], "restaurante em Niterói")
    outro.municipio_pedido = "Niterói"
    _chamar_pesquisa(outro, categoria="restaurante", texto="restaurante", cidade="Rio de Janeiro")
    assert "Niterói" not in (buscas2[0].destino or "") if buscas2 else True


def test_D3b_turno_completo_a_dica_chega_ao_modelo_e_a_busca_do_municipio_gera_candidato(monkeypatch):
    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR
    from tests.test_assistente_b2 import _Modelo, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    memoria = _cenario(monkeypatch, contexto)
    vistos = []
    niteroi = _resultado_de_hotel("Hotel Niterói", "Niterói", "-22.88", "-43.10")
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)

    async def roteiro(executar):
        args = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Rio de Janeiro"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Encontrei opções.", "recomendacao", lugares=[{"ref": "b1", "motivo": "Perto do centro.", "mostrar_horarios": False}])

    modelo = _Modelo(roteiro)
    resultado = _falar(_servico(memoria, modelo, resultados=[niteroi], vistos=vistos), "Quero ficar num hotel em Niterói, troque a hospedagem.")

    assert "dica_de_hospedagem" in json.dumps(modelo.chamadas[0]["entrada"], ensure_ascii=False)
    assert len(vistos) == 1 and "Niterói" in vistos[0].destino
    assert [lugar.nome for lugar in resultado.lugares] == ["Hotel Niterói"]


def test_fala_do_modelo_nao_e_trocada_pela_generica_quando_houve_busca_com_resultado(monkeypatch):
    """Reteste S6 (execução 2): a busca trouxe hotéis, o texto do modelo nomeou algo desconhecido → mostra as opções verificadas."""

    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR
    from tests.test_assistente_b2 import _Modelo, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    hoteis = [_resultado_de_hotel(n, "Rio de Janeiro", "-22.95", "-43.20") for n in ("Hotel Alfa", "Hotel Beta")]
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)

    async def roteiro(executar):
        args = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Rio de Janeiro"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Recomendo o Pousada Fantasma Real, que fica ótima.", "recomendacao")  # nome que o servidor não conhece, sem refs

    resultado = _falar(_servico(memoria, _Modelo(roteiro), resultados=hoteis), "quero ver hotéis")

    assert "Não posso citar estabelecimentos" not in resultado.mensagem_do_assistente.texto_da_mensagem
    assert [lugar.nome for lugar in resultado.lugares] == ["Hotel Alfa", "Hotel Beta"] and resultado.intencao == "recomendacao"
    assert "Pousada Fantasma" not in resultado.mensagem_do_assistente.texto_da_mensagem


def test_S1_a_fala_pergunta_o_horario_do_voo_uma_vez_e_os_avisos_do_cartao_nao_repetem_a_frase(monkeypatch):
    import json

    from app.ia.ferramentas import NOME_PROPOR
    from tests.test_assistente_b2 import _Modelo, _plano_de, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    galeao = _galeao()

    async def roteiro(executar):
        corpo = json.loads(_plano_de(_item(operacao="definir_aeroporto_chegada", numero_do_dia=None, lugar_ref="r1")))
        saida = _item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="r1")
        await executar(NOME_PROPOR, json.dumps({"operacoes": [*corpo["operacoes"], saida]}))
        return _saida("Preparado.", "alteracao")

    from app.servicos import recomendacoes
    from tests.test_ia_assistente import _CONTA as _CONTA_DA_FALA, _VIAGEM as _VIAGEM_DA_FALA

    recomendacoes.guardar(_VIAGEM_DA_FALA, _CONTA_DA_FALA, (galeao.com_numero(1),))
    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Chego e saio pelo Galeão.")

    fala = resultado.mensagem_do_assistente.texto_da_mensagem
    assert resultado.plano.pode_executar and resultado.plano.informacoes_ausentes == ["hora_do_voo"]
    assert fala.count("A que horas") == 1 and "voos de chegada e de saída?" in fala and fala.endswith("Nada foi aplicado ainda.")
    avisos = [a for a in resultado.plano.avisos if "horário" in a and "voo" in a]
    assert len(avisos) == 1 and "me diga a que horas" not in avisos[0]  # um aviso só, sem repetir a pergunta da fala


def test_S5_com_pedido_de_hotel_em_cidade_distante_o_modelo_nao_gasta_busca_no_roteiro(monkeypatch):
    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR
    from tests.test_assistente_b2 import _Modelo, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    vistos = []
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)

    async def roteiro(executar):
        # o modelo real pesquisava "hotel em Rio de Janeiro" (cidade do roteiro) antes de recusar Roma: a barreira por
        # cidade não atuava porque a cidade pesquisada era a do roteiro
        args = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Rio de Janeiro"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Roma não faz parte da viagem.", "esclarecimento")

    resultado = _falar(_servico(memoria, _Modelo(roteiro), resultados=[_resultado_de_hotel("Hotel X", "Rio de Janeiro", "-22.9", "-43.2")], vistos=vistos),
                       "Quero ficar num hotel em Roma.")

    assert vistos == []  # zero busca paga
    assert resultado.plano.codigo == "inviavel_geografico" and resultado.plano.opcoes == ["Procurar em Rio de Janeiro", "Manter como está"]


# ---------- últimos ajustes: J1, J2, J3 (revisão) e D4 (bateria real) ----------


@pytest.mark.parametrize(
    "mensagem",
    [
        "hotel em Copacabana", "quero um hotel no Leblon", "hotel na Barra da Tijuca", "hotel em Santa Teresa",
        "quero ficar no Copacabana Palace",  # J1: bairro e nome de hotel não são município
        "quero ficar mais tempo no Museu do Amanhã", "prefiro ficar na Praia de Ipanema à tarde",
        "Quero ficar no Jardim Botânico até as 16h", "o hotel fica no Centro?", "chego no aeroporto no Domingo",  # J2: atividade
    ],
)
def test_J1_J2_so_municipio_vizinho_conhecido_dispara_a_dica_de_hospedagem(mensagem):
    from app.ia.destino_citado import hospedagem_fora_da_viagem, municipio_vizinho_pedido

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    assert municipio_vizinho_pedido(contexto, mensagem) is None
    assert hospedagem_fora_da_viagem(contexto, mensagem) is None


@pytest.mark.parametrize(("mensagem", "esperado"), [
    ("Quero ficar num hotel em Niterói, troque a hospedagem.", "Niterói"),
    ("quero um hotel em São Gonçalo", "São Gonçalo"),
    ("hotel em Niterói à noite", "Niterói"),  # captura com palavra sobrando ("à") não atrapalha
])
def test_J1_municipio_conhecido_continua_sendo_detectado(mensagem, esperado):
    from app.ia.destino_citado import municipio_vizinho_pedido

    assert municipio_vizinho_pedido(_contexto_rio_e_sp_com_hotel_so_no_rio(), mensagem) == esperado


@pytest.mark.parametrize("cidade", ["Leblon", "Santa Teresa", "Copacabana Palace", "Barra da Tijuca"])
def test_J1_se_o_modelo_passa_bairro_como_cidade_a_busca_fica_na_cidade_do_roteiro_e_nao_vira_inviavel(cidade):
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    resultado = _resultado_de_hotel("Hotel Teste", "Rio de Janeiro", "-22.95", "-43.20", endereco=f"Rua A, 10 - {cidade}, Rio de Janeiro - RJ")
    executor, buscas = _executor_de_pesquisa(contexto, [resultado], "quero um hotel no " + cidade)

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade=cidade)

    assert "erro" not in resposta and len(buscas) == 1
    assert buscas[0].destino in ("Rio de Janeiro", "São Paulo") and cidade in (buscas[0].texto or "")  # o bairro entra no texto
    assert executor.plano_recusado is None  # Santa Teresa não vira inviavel_geografico


def test_J1_municipio_desconhecido_que_o_modelo_passa_como_cidade_so_vale_se_o_resultado_cita_o_lugar():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    longe_do_nome = _resultado_de_hotel("Hotel X", "Rio de Janeiro", "-22.95", "-43.2", endereco="Rua B, Rio de Janeiro - RJ")
    executor, buscas = _executor_de_pesquisa(contexto, [longe_do_nome])
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Itaboraí do Mato")
    assert len(buscas) == 1 and "erro" in resposta  # D17(b): nenhum resultado cita o lugar pedido → não lista "outro lugar"
    assert executor.plano_recusado.codigo == "inviavel_geografico" and "Não encontrei hospedagem em Itaboraí do Mato" in executor.plano_recusado.pergunta


@pytest.mark.parametrize(
    "mensagem",
    [
        "não quero hotel em Roma, quero um no Leblon",
        "Vou ficar em Roma depois, mas aqui quero um hotel no Leblon",
        "sem hotel em Paris, quero um hotel em Copacabana",
    ],
)
def test_J3_pedido_misto_ou_negado_nao_bloqueia_a_busca_do_lugar_da_viagem(mensagem):
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    contexto = _contexto_do_rio()
    assert hospedagem_fora_da_viagem(contexto, mensagem) is None
    executor, buscas = _executor_de_pesquisa(
        _contexto_rio_e_sp_com_hotel_so_no_rio(), [_resultado_de_hotel("Hotel Leblon", "Rio de Janeiro", "-22.95", "-43.20")], mensagem
    )
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel Leblon", cidade="Rio de Janeiro")
    assert "erro" not in resposta and len(buscas) == 1  # a busca do Leblon acontece


def test_J3_o_pedido_so_de_roma_continua_bloqueando_a_busca():
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), "Quero ficar num hotel em Roma") == "Roma"
    assert hospedagem_fora_da_viagem(_contexto_do_rio(), "Quero hotel em Roma e depois em Paris") in ("Roma", "Paris")


def _resultado_so_com_tipo_principal(nome, principal, tipos=("point_of_interest",), cidade="Rio de Janeiro"):
    item = ResultadoDePesquisa(id_google=f"g-{nome}", nome_do_lugar=nome, cidade=cidade, pais="Brasil", sigla_do_pais="BR",
                               latitude=Decimal("-22.81"), longitude=Decimal("-43.25"))
    item._tipos, item._tipo_principal = list(tipos), principal
    return item


def test_D4_a_busca_e_o_plano_usam_a_mesma_regra_de_categoria():
    from app.servicos.recomendacoes import candidatos_da_pesquisa
    from app.mapas.pesquisa import categoria_aceita, filtrar_por_categoria

    # tipo PRINCIPAL é aeroporto mas `types` não o repete: o filtro da busca aceitava e a validação do plano recusava
    aeroporto = _resultado_so_com_tipo_principal("Aeroporto Internacional do Galeão", "international_airport")
    shopping = _resultado_so_com_tipo_principal("Galeão Shopping", "shopping_mall", ("shopping_mall", "point_of_interest"))
    sem_tipo = _resultado_so_com_tipo_principal("Galeão", None, ())  # o Google não disse: não se descarta nos dois lugares
    pedido = PedidoDePesquisa(categoria="aeroporto", texto="Galeão", destino="Rio de Janeiro")  # busca por NOME

    achados = filtrar_por_categoria([aeroporto, shopping, sem_tipo], pedido)
    assert [r.nome_do_lugar for r in achados] == ["Aeroporto Internacional do Galeão", "Galeão"]  # o shopping não passa mais
    for candidato in candidatos_da_pesquisa(achados):
        from app.ia.composto.hospedagem import _eh_aeroporto

        assert _eh_aeroporto(candidato) is True  # tudo o que a busca deixa passar, o plano aceita
        assert categoria_aceita("aeroporto", candidato.tipo_principal, list(candidato.tipos)) is True
    assert _eh_aeroporto(candidatos_da_pesquisa([shopping])[0]) is False  # e o que o plano recusa, a busca já filtrou


def test_D4_busca_de_aeroporto_nao_usa_a_proximidade_do_dia():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()  # paradas localizadas: com dia, a busca iria por proximidade
    executor, buscas = _executor_de_pesquisa(contexto, [_resultado_so_com_tipo_principal("Aeroporto do Galeão", "international_airport")])
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="Galeão", cidade="Rio de Janeiro", numero_do_dia=1)

    assert "erro" not in resposta and len(buscas) == 1
    assert buscas[0].latitude is None and buscas[0].raio_metros is None  # cidade/região, não o centro do dia
    # outra categoria continua com a proximidade do dia (T10/T11 intactas)
    executor2, buscas2 = _executor_de_pesquisa(contexto, [])
    _chamar_pesquisa(executor2, categoria="bar", texto="jazz", cidade="Rio de Janeiro", numero_do_dia=1)
    assert buscas2[0].latitude is not None


def test_D4_s9_chego_ao_galeao_vindo_de_paris_prepara_a_chegada(monkeypatch):
    import json

    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
    from tests.test_assistente_b2 import _Modelo, _plano_de, _saida, _servico
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    vistos = []

    async def roteiro(executar):
        args = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": "aeroporto", "texto": "Galeão", "cidade": "Rio de Janeiro", "numero_do_dia": 1}
        await executar(NOME_PESQUISAR, json.dumps(args))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_chegada", numero_do_dia=None, lugar_ref="b1", hora_de_chegada="10:00")))
        return _saida("Preparado.", "alteracao")

    galeao = _resultado_so_com_tipo_principal("Aeroporto Internacional do Galeão", "international_airport")
    resultado = _falar(_servico(memoria, _Modelo(roteiro), resultados=[galeao], vistos=vistos), "Chego ao Galeão vindo de Paris às 10h.")

    assert resultado.plano.codigo != "aeroporto_invalido" and resultado.plano.pode_executar is True
    assert resultado.plano.operacoes[0].tipo == "definir_aeroporto_chegada" and resultado.plano.operacoes[0].hora_do_voo == time(10, 0)
    assert len(vistos) == 1 and vistos[0].latitude is None


# ---------- D5 (reteste 3) e L1/L2 (revisão) ----------


@pytest.mark.parametrize(
    ("categoria", "texto", "esperado"),
    [
        # os 4 textos do log da bateria real
        ("hospedagem", "Leblon", "hotel Leblon em Rio de Janeiro"),
        ("hospedagem", "Santa Teresa", "hotel Santa Teresa em Rio de Janeiro"),
        ("aeroporto", "Galeão", "aeroporto Galeão em Rio de Janeiro"),
        ("hospedagem", "hotel Leblon", "hotel Leblon em Rio de Janeiro"),
        # nome específico: já cita a categoria → o texto segue como está
        ("hospedagem", "Hotel Fasano Rio", "Hotel Fasano Rio em Rio de Janeiro"),
        ("aeroporto", "Aeroporto Internacional do Galeão", "Aeroporto Internacional do Galeão em Rio de Janeiro"),
        ("hospedagem", "Pousada Estrela", "Pousada Estrela em Rio de Janeiro"),
        # estabelecimento sem a palavra da categoria: o NOME continua na busca (a categoria só se soma)
        ("hospedagem", "Copacabana Palace", "hotel Copacabana Palace em Rio de Janeiro"),
        # busca sem texto e outras categorias: como antes
        ("hospedagem", None, "hospedagem em Rio de Janeiro"),
        ("bar", "Bar do Zé", "Bar do Zé em Rio de Janeiro"),
        ("museu", "Museu do Amanhã", "Museu do Amanhã em Rio de Janeiro"),
    ],
)
def test_D5_textquery_da_busca_por_nome_leva_a_categoria_sem_quebrar_nome_de_estabelecimento(categoria, texto, esperado):
    from app.mapas.pesquisa import montar_consulta

    corpo = montar_consulta(PedidoDePesquisa(categoria=categoria, texto=texto, destino="Rio de Janeiro"))
    assert corpo["textQuery"] == esperado


def test_D5_os_resultados_do_google_para_a_consulta_composta_passam_no_filtro_de_tipo():
    """O que o Google devolve para 'hotel Leblon' (hotéis) passa; o que devolvia para 'Leblon' (a localidade) é descartado."""

    from app.mapas.pesquisa import filtrar_por_categoria

    pedido = PedidoDePesquisa(categoria="hospedagem", texto="Leblon", destino="Rio de Janeiro")
    localidade = _resultado_so_com_tipo_principal("Leblon", "sublocality", ("sublocality", "political"))
    hotel = _resultado_so_com_tipo_principal("Hotel Marina All Suites", "hotel", ("hotel", "lodging"))
    assert [r.nome_do_lugar for r in filtrar_por_categoria([localidade], pedido)] == []  # era o que esvaziava a busca
    assert [r.nome_do_lugar for r in filtrar_por_categoria([hotel], pedido)] == ["Hotel Marina All Suites"]


@pytest.mark.parametrize(("categoria", "texto", "consulta"), [
    ("hospedagem", "Leblon", "hotel Leblon em Rio de Janeiro"),
    ("hospedagem", "Santa Teresa", "hotel Santa Teresa em Rio de Janeiro"),
    ("aeroporto", "Galeão", "aeroporto Galeão em Rio de Janeiro"),
])
def test_D5_pela_ferramenta_a_busca_enviada_ao_google_leva_a_categoria_e_vira_candidato(categoria, texto, consulta):
    from app.mapas.pesquisa import montar_consulta

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    resultado = (
        _resultado_so_com_tipo_principal("Aeroporto do Galeão", "international_airport")
        if categoria == "aeroporto"
        else _resultado_de_hotel("Hotel Leblon Teste", "Rio de Janeiro", "-22.95", "-43.20")
    )
    executor, buscas = _executor_de_pesquisa(contexto, [resultado], "quero ficar no Hotel Leblon Teste")  # nomeado: sem a lista de área
    resposta = _chamar_pesquisa(executor, categoria=categoria, texto=texto, cidade="Rio de Janeiro")

    assert "erro" not in resposta and len(buscas) == 1 and resposta["candidatos"]
    assert montar_consulta(buscas[0])["textQuery"] == consulta


def test_L1_hotel_em_cidade_desconhecida_longe_do_roteiro_nao_lista_hoteis_de_outro_lugar():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    longe = _resultado_de_hotel("Hotel Gaspar", "Gaspar", "-26.93", "-48.96", endereco="Rua C, Gaspar - SC")  # fora das listas
    executor, buscas = _executor_de_pesquisa(contexto, [longe], "quero um hotel em Gaspar")

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Gaspar")

    assert len(buscas) == 1 and "erro" in resposta and "candidatos" not in resposta
    assert executor.plano_recusado.codigo == "inviavel_geografico" and "Gaspar" in executor.plano_recusado.pergunta
    assert executor.plano_recusado.opcoes == ["Procurar em Rio de Janeiro", "Manter como está"]


def test_L1_o_filtro_pos_busca_nao_atrapalha_bairro_que_de_fato_fica_no_roteiro():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    hotel = _resultado_de_hotel("Hotel Leblon Teste", "Rio de Janeiro", "-22.95", "-43.22", endereco="Av. Ataulfo, Leblon, Rio de Janeiro")
    longe = _resultado_de_hotel("Hotel Ceará", "Fortaleza", "-3.73", "-38.52", endereco="Leblon Beach Rd, Fortaleza")
    executor, buscas = _executor_de_pesquisa(contexto, [hotel, longe], "hotel no Leblon")

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Leblon")

    assert [c["nome"] for c in resposta["candidatos"]] == ["Hotel Leblon Teste"]  # o de Fortaleza sai; o do bairro fica
    assert executor.plano_recusado is None


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        ("sem dúvida, quero hotel em Paris", "Paris"),
        ("não sei, quero hotel em Paris", "Paris"),
        ("sem dúvida quero hotel em Paris", "Paris"),  # sem vírgula: "sem dúvida" não nega o pedido
        ("evite hotéis caros; quero hotel em Roma", "Roma"),
        ("evite hotéis caros quero hotel em Roma", "Roma"),  # sem pontuação: a negação é de OUTRO hotel
        ("não quero hotel em Roma", None),
        ("sem hotel em Paris", None),
        ("nem pensar em hotel em Roma", None),
        ("não quero ficar em Roma", None),
    ],
)
def test_L2_negacao_so_conta_quando_ligada_ao_pedido_de_hotel_na_cidade(mensagem, esperado):
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), mensagem) == esperado


# ---------- D6/D17, D18, P3, P4 (reteste 4 e revisão) ----------


def _hotel_do_rio(nome, endereco, lat="-22.95", lon="-43.20"):
    return _resultado_de_hotel(nome, "Rio de Janeiro", lat, lon, endereco=endereco)


@pytest.mark.parametrize("cidade", ["Recife", "Fortaleza", "Búzios", "Paraty", "Gramado", "Fernando de Noronha", "Sevilha", "Orlando"])
def test_D17a_cidade_distante_da_lista_ampliada_e_recusada_sem_gastar_busca(cidade):
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, buscas = _executor_de_pesquisa(contexto, [_hotel_do_rio("Hotel Y", "Rua, Rio de Janeiro")], f"quero um hotel em {cidade}")

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade=cidade)

    assert "erro" in resposta and buscas == []  # 0 busca paga
    assert executor.plano_recusado.codigo == "inviavel_geografico" and cidade in executor.plano_recusado.pergunta
    assert executor.plano_recusado.opcoes == ["Procurar em Rio de Janeiro", "Manter como está"]


def test_D17a_a_lista_ampliada_nao_muda_a_deteccao_de_destino_em_frases_de_atividade():
    from app.ia.destino_citado import cidade_distante_conhecida, hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), "quero um hotel em Recife") == "Recife"
    assert hospedagem_fora_da_viagem(_contexto_do_rio(), "quero um hotel em Búzios") == "Búzios"
    assert cidade_distante_conhecida("Búzios") and not cidade_distante_conhecida("Niterói") and not cidade_distante_conhecida("Leblon")


def test_D17b_cidade_distante_dita_so_no_texto_e_cidade_do_roteiro_nao_lista_hoteis_do_rio_como_se_atendessem():
    """S14 do reteste 4: o modelo mandou texto='hotel Salvador', cidade='Rio de Janeiro' (ou sem cidade)."""

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    do_rio = _hotel_do_rio("Windsor Guanabara", "Av. Presidente Vargas, Centro, Rio de Janeiro")
    # a mensagem cita a cidade distante como lugar do hotel: o pré-bloqueio (hospedagem_distante) corta a busca
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(contexto, "Quero um hotel em Recife.") == "Recife"
    executor, buscas = _executor_de_pesquisa(contexto, [do_rio], "Quero um hotel em Recife.")
    executor.hospedagem_distante = "Recife"
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel Recife", cidade="Rio de Janeiro")
    assert "erro" in resposta and buscas == []


@pytest.mark.parametrize(
    ("lugar", "nome", "endereco"),
    [
        ("Leblon", "Ritz Leblon Hotel", "Av. Ataulfo de Paiva, 1100 - Leblon, Rio de Janeiro - RJ"),
        ("Santa Teresa", "Hotel Santa Teresa MGallery", "Rua Almirante Alexandrino, 660 - Santa Teresa, Rio de Janeiro - RJ"),
        ("Copacabana Palace", "Belmond Copacabana Palace", "Av. Atlântica, 1702 - Copacabana, Rio de Janeiro - RJ"),
        ("Barra da Tijuca", "Hotel Windsor Barra", "Av. Lúcio Costa, 2630 - Barra da Tijuca, Rio de Janeiro - RJ"),
    ],
)
def test_D17b_bairro_real_continua_funcionando_o_endereco_ou_o_nome_cita_o_lugar(lugar, nome, endereco):
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, buscas = _executor_de_pesquisa(contexto, [_hotel_do_rio(nome, endereco)], f"quero ficar no {nome}")

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade=lugar)

    assert "erro" not in resposta and [c["nome"] for c in resposta["candidatos"]] == [nome] and executor.plano_recusado is None


def test_D17b_resultado_de_outro_lugar_nao_passa_como_se_atendesse_o_pedido():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, _ = _executor_de_pesquisa(contexto, [_hotel_do_rio("Hotel Lapa", "Rua Joaquim Silva, Lapa, Rio de Janeiro")])
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Gaspar")
    assert "erro" in resposta and executor.plano_recusado.codigo == "inviavel_geografico"


def test_P3_resultado_distante_e_filtrado_mesmo_com_a_cidade_do_roteiro_no_argumento():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    perto = _hotel_do_rio("Hotel Perto", "Rua A, Rio de Janeiro")
    bahia = _resultado_de_hotel("Hotel Boa Viagem", "Recife", "-8.12", "-34.90", endereco="Boa Viagem, Recife - PE")
    executor, _ = _executor_de_pesquisa(contexto, [bahia, perto], "quero um hotel perto da praia")
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel em Recife", cidade="Rio de Janeiro")
    assert [c["nome"] for c in resposta["candidatos"]] == ["Hotel Perto"]

    executor, _ = _executor_de_pesquisa(contexto, [bahia], "quero um hotel perto da praia")
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel em Recife", cidade="Rio de Janeiro")
    assert "erro" in resposta and executor.plano_recusado.codigo == "inviavel_geografico"


def test_P3_aeroporto_distante_e_filtrado():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    longe = _resultado_so_com_tipo_principal("Aeroporto do Recife", "international_airport", cidade="Recife")
    longe.latitude, longe.longitude = Decimal("-8.13"), Decimal("-34.92")
    executor, _ = _executor_de_pesquisa(contexto, [longe], "chego ao aeroporto")
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="aeroporto", cidade="Rio de Janeiro")
    assert "erro" in resposta


def test_P3_santos_dumont_e_galeao_continuam_passando():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    sdu = _resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))
    executor, buscas = _executor_de_pesquisa(contexto, [sdu], "saio pelo Santos Dumont")
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")
    assert [c["nome"] for c in resposta["candidatos"]] == ["Aeroporto Santos Dumont"]
    from app.mapas.pesquisa import montar_consulta

    assert montar_consulta(buscas[0])["textQuery"] == "aeroporto Santos Dumont em Rio de Janeiro"


@pytest.mark.parametrize(
    ("mensagem", "area"),
    [
        ("Quero um hotel no Leblon", {"leblon"}),
        ("Quero trocar o hotel por um em Santa Teresa", {"santa", "teresa"}),
        ("hotel na Barra da Tijuca", {"barra", "tijuca"}),
        ("quero uma pousada em Copacabana", {"copacabana"}),
        ("Quero ficar no Copacabana Palace", None),
        ("trocar o hotel para o Hotel Fasano em Ipanema", None),
        ("Quero o Ritz Leblon Hotel", None),
    ],
)
def test_D18_distingue_pedido_de_area_de_hotel_especifico(mensagem, area):
    from app.ia.destino_citado import area_pedida

    obtido = area_pedida(mensagem)
    assert (set(obtido) if obtido is not None else None) == (set(area) if area is not None else None) or (
        area is not None and obtido is not None and set(area) <= set(obtido)
    )


def test_D18_pedido_de_area_devolve_ate_4_opcoes_marcadas_e_sem_escolher_pela_pessoa():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    hoteis = [_hotel_do_rio(f"Hotel Leblon {i}", "Av. Delfim Moreira, Leblon, Rio de Janeiro") for i in range(1, 6)]
    executor, _ = _executor_de_pesquisa(contexto, hoteis, "Quero um hotel no Leblon")

    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Leblon")

    assert len(resposta["candidatos"]) == 4 and "NÃO escolha" in resposta["instrucao"]
    assert executor.resolver("b1").por_area is True and len(executor.resolver("b1").opcoes_da_area) == 4


def test_D18_modelo_que_escolhe_o_hotel_sozinho_num_pedido_de_area_recebe_a_pergunta_com_opcoes():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    hoteis = [_hotel_do_rio("Ritz Leblon Hotel", "Av. Delfim Moreira, Leblon, Rio de Janeiro"),
              _hotel_do_rio("Janeiro Hotel", "Av. Delfim Moreira, Leblon, Rio de Janeiro")]
    executor, _ = _executor_de_pesquisa(contexto, hoteis, "Quero um hotel no Leblon")
    _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Leblon")

    candidato = executor.resolver("b1")
    resultado = _planejar(contexto, candidato, dict(operacao="definir_hospedagem", lugar_ref="b1"), mensagem="Quero um hotel no Leblon")

    assert resultado.plano.codigo == "hospedagem_escolha" and resultado.plano.pode_executar is False
    assert resultado.plano.opcoes == ["Ritz Leblon Hotel", "Janeiro Hotel"]


def test_D18_hotel_nomeado_ou_escolhido_pela_pessoa_vai_direto_ao_cartao():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    from dataclasses import replace

    ritz = replace(_candidato("Ritz Leblon Hotel", "Rio de Janeiro", "Brasil", "-22.95", "-43.22", ["lodging", "hotel"]), por_area=True,
                   opcoes_da_area=("Ritz Leblon Hotel", "Janeiro Hotel"))
    # a pessoa clicou/escreveu o nome: o hotel está nomeado (mesmo citando a área)
    for mensagem in ("Ritz Leblon Hotel", "Quero o Ritz Leblon Hotel no Leblon"):
        resultado = _planejar(contexto, ritz, dict(operacao="definir_hospedagem", lugar_ref="b1"), mensagem=mensagem)
        assert resultado.plano.situacao == "validada" and resultado.plano.codigo != "hospedagem_escolha", mensagem
    # hotel batizado só com o nome da área nunca é "nomeado" por um pedido de área (S11)
    santa = replace(_candidato("Santa Teresa Hotel", "Rio de Janeiro", "Brasil", "-22.92", "-43.19", ["lodging", "hotel"]), por_area=True,
                    opcoes_da_area=("Santa Teresa Hotel",))
    resultado = _planejar(contexto, santa, dict(operacao="definir_hospedagem", lugar_ref="b1"), mensagem="Quero trocar o hotel por um em Santa Teresa")
    assert resultado.plano.codigo == "hospedagem_escolha"


def test_D18_hotel_especifico_na_busca_nao_e_marcado_como_area():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, _ = _executor_de_pesquisa(contexto, [_hotel_do_rio("Belmond Copacabana Palace", "Av. Atlântica, Copacabana, Rio de Janeiro")],
                                        "Quero ficar no Copacabana Palace")
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="Copacabana Palace", cidade="Rio de Janeiro")
    assert "instrucao" not in resposta and executor.resolver("b1").por_area is False


@pytest.mark.parametrize(
    ("mensagem", "esperado"),
    [
        ("Não quero de jeito nenhum um hotel em Roma, prefiro o Leblon", None),
        ("Não quero de forma alguma ficar em Paris", None),
        ("Nunca em hipótese alguma um hotel em Roma", None),
        ("Quero de jeito nenhum... não, quero um hotel em Roma", "Roma"),
        ("de jeito nenhum perco isso, quero um hotel em Roma", "Roma"),
        ("Quero um hotel em Roma", "Roma"),
        ("Não sei se vale, mas quero hotel em Roma", "Roma"),
    ],
)
def test_P4_negacao_com_enfase_ligada_ao_pedido_sem_abrir_brecha_para_hotel_em_roma(mensagem, esperado):
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), mensagem) == esperado


def test_D17_S14_salvador_com_viagem_so_ao_rio_e_recusado_sem_busca():
    contexto = _contexto_do_rio()
    contexto = contexto.model_copy(update={"viagem": contexto.viagem.model_copy(update={"local_de_partida": "Curitiba"})})
    contexto = contexto.model_copy(update={"proposta": contexto.proposta.model_copy(update={"dias": [
        d.model_copy(update={"paradas": [p.model_copy(update={"cidade": "Rio de Janeiro"}) for p in d.paradas]}) for d in contexto.proposta.dias]})})
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(contexto, "Quero um hotel em Salvador.") == "Salvador"
    executor, buscas = _executor_de_pesquisa(contexto, [_hotel_do_rio("Windsor Guanabara", "Centro, Rio de Janeiro")], "Quero um hotel em Salvador.")
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade="Salvador")
    assert "erro" in resposta and buscas == [] and executor.plano_recusado.codigo == "inviavel_geografico"


# ---------- Q1–Q6 (revisão), D7 e S10 turno 2 (reteste 5) ----------


def _por_area(nome, opcoes, cidade="Rio de Janeiro", numero=None):
    """Candidato de uma lista de área já MOSTRADA: `numero` é a posição na lista que a pessoa viu (E2: a posição vale a da tela)."""

    from dataclasses import replace

    if numero is None:
        numero = list(opcoes).index(nome) + 1 if nome in opcoes else 1

    return replace(_candidato(nome, cidade, "Brasil", "-22.95", "-43.22", ["lodging", "hotel"]), por_area=True, opcoes_da_area=tuple(opcoes), numero=numero)


@pytest.mark.parametrize(
    ("nome", "mensagem"),
    [
        ("Ritz Leblon Hotel", "o primeiro"), ("Janeiro Hotel", "o segundo"), ("Sheraton Grand", "opção 3"),
        ("Janeiro Hotel", "Inclua a opção 2 no roteiro"), ("Janeiro Hotel", "pode ser a 2"), ("Ritz Leblon Hotel", "1º"),
        ("Janeiro Hotel", "Janeiro Hotel"), ("Rio Hotel", "Rio Hotel"), ("Pousada Rio", "Pousada Rio"),
        ("Hotel Rio de Janeiro", "Hotel Rio de Janeiro"), ("Ritz Leblon Hotel", "Quero o Ritz Leblon Hotel no Leblon"),
    ],
)
def test_Q1_resposta_a_propria_pergunta_vai_ao_cartao_sem_laco(nome, mensagem):
    from app.ia.composto.hospedagem import _hotel_nomeado

    opcoes = ["Ritz Leblon Hotel", "Janeiro Hotel", "Sheraton Grand", "Rio Hotel", "Pousada Rio", "Hotel Rio de Janeiro"]
    assert _hotel_nomeado(_por_area(nome, opcoes), mensagem) is True


@pytest.mark.parametrize(("nome", "mensagem"), [
    ("Janeiro Hotel", "o primeiro"),  # outra posição
    ("Ritz Leblon Hotel", "um hotel no Leblon"), ("Rio Hotel", "um hotel no Rio"), ("Janeiro Hotel", "quero um quarto no Leblon"),
])
def test_Q1_pedido_de_area_ou_outra_posicao_nao_escolhe_o_hotel(nome, mensagem):
    from app.ia.composto.hospedagem import _hotel_nomeado

    assert _hotel_nomeado(_por_area(nome, ["Ritz Leblon Hotel", "Janeiro Hotel", "Rio Hotel", "x", "y"]), mensagem) is False


def test_Q1_planejar_com_resposta_ordinal_e_com_clique_em_nome_generico_prepara_o_cartao():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    rio = _por_area("Rio Hotel", ["Rio Hotel", "Janeiro Hotel"])
    for mensagem in ("Rio Hotel", "o primeiro", "opção 1"):
        plano = _planejar(contexto, rio, dict(operacao="definir_hospedagem", lugar_ref="b1"), mensagem=mensagem).plano
        assert plano.situacao == "validada" and plano.codigo != "hospedagem_escolha", mensagem


@pytest.mark.parametrize("mensagem", [
    "quero um hotel bom no Leblon", "um hotel barato em Santa Teresa", "quero um bom hotel no Leblon", "uma pousada charmosa em Copacabana",
    "um hotel legal e barato na Barra da Tijuca", "um hotel de luxo no Leblon", "um hotel com piscina em Ipanema", "um hotel bom perto da praia no Leblon",
])
def test_Q2_qualificadores_nao_escondem_o_pedido_de_area(mensagem):
    from app.ia.destino_citado import area_pedida

    assert area_pedida(mensagem) is not None


@pytest.mark.parametrize("mensagem", ["Quero ficar no Copacabana Palace", "Hotel Fasano em Ipanema", "trocar para o Hotel Fasano Rio"])
def test_Q2_hotel_com_nome_proprio_continua_nao_sendo_area(mensagem):
    from app.ia.destino_citado import area_pedida

    assert area_pedida(mensagem) is None


def test_Q6_conjuncao_nao_entra_na_area():
    from app.ia.destino_citado import area_pedida

    assert area_pedida("um hotel em Ipanema ou Leblon") == frozenset({"ipanema", "leblon"})


def test_Q3_cidade_de_partida_nao_e_cidade_permitida_para_hotel_nem_aeroporto():
    from app.ia.destino_citado import hospedagem_fora_da_viagem
    from app.ia.validacao import cidade_da_viagem, lugar_verificado_aceito

    contexto = _contexto_do_rio()
    contexto = contexto.model_copy(update={"viagem": contexto.viagem.model_copy(update={"local_de_partida": "Salvador"})})
    assert cidade_da_viagem(contexto, "Salvador") is True  # atrações da T11: a partida continua valendo
    assert cidade_da_viagem(contexto, "Salvador", com_partida=False) is False
    assert lugar_verificado_aceito(contexto, "Salvador", "Brasil", "-12.97", "-38.50", "BR") is True
    assert lugar_verificado_aceito(contexto, "Salvador", "Brasil", "-12.97", "-38.50", "BR", com_partida=False) is False
    assert hospedagem_fora_da_viagem(contexto, "Quero um hotel em Salvador") == "Salvador"
    assert hospedagem_fora_da_viagem(contexto, "Quero o aeroporto de Salvador") == "Salvador"
    # hotel no Rio com partida em Salvador segue normal
    assert hospedagem_fora_da_viagem(contexto, "Quero um hotel em Copacabana") is None


def test_Q3_plano_e_execucao_recusam_hotel_e_aeroporto_na_cidade_de_partida():
    from types import SimpleNamespace

    from app.servicos.execucao_de_alteracao import _cidade_aceita

    contexto = _contexto_do_rio()
    contexto = contexto.model_copy(update={"viagem": contexto.viagem.model_copy(update={"local_de_partida": "Salvador"})})
    hotel = _candidato("Hotel Pelourinho", "Salvador", "Brasil", "-12.97", "-38.50", ["lodging", "hotel"])
    plano = _planejar(contexto, hotel, dict(operacao="definir_hospedagem", lugar_ref="b1")).plano
    assert plano.codigo == "inviavel_geografico"
    aeroporto = _candidato("Aeroporto de Salvador", "Salvador", "Brasil", "-12.91", "-38.33", ["international_airport", "airport"])
    plano = _planejar(contexto, aeroporto, dict(operacao="definir_aeroporto_chegada", lugar_ref="b1")).plano
    assert plano.codigo == "inviavel_geografico"
    verificado = SimpleNamespace(cidade="Salvador", pais="Brasil", latitude="-12.97", longitude="-38.50", sigla_do_pais="BR")
    for tipo, esperado in (("definir_hospedagem", False), ("definir_aeroporto_saida", False), ("incluir_atividade", True)):
        assert _cidade_aceita(contexto, SimpleNamespace(tipo=tipo, lugar_verificado=verificado, cidade="Salvador")) is esperado, tipo


@pytest.mark.parametrize(("pedido", "endereco"), [
    ("Copa", "Av. Atlântica, 1702 - Copacabana, Rio de Janeiro"), ("Arpoador", "Rua Francisco Otaviano - Ipanema, Rio de Janeiro"),
    ("Lapa", "Rua Joaquim Silva - Centro, Rio de Janeiro"), ("Zona Sul", "Av. Delfim Moreira - Leblon, Rio de Janeiro"),
])
def test_Q4_apelido_ou_subbairro_fora_do_endereco_ainda_lista(pedido, endereco):
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, _ = _executor_de_pesquisa(contexto, [_hotel_do_rio("Hotel Teste", endereco)], "quero ficar no Hotel Teste")
    resposta = _chamar_pesquisa(executor, categoria="hospedagem", texto="hotel", cidade=pedido)
    assert "erro" not in resposta and resposta["candidatos"]


@pytest.mark.parametrize(("mensagem", "esperado"), [
    ("Não quero, de forma alguma, hotel em Paris; quero no Leblon", None),
    ("Não quero, de jeito nenhum, um hotel em Roma, prefiro o Leblon", None),
    ("Quero, de jeito nenhum perder isso, um hotel em Roma", "Roma"),
])
def test_Q5_enfase_entre_virgulas_faz_parte_da_mesma_oracao(mensagem, esperado):
    from app.ia.destino_citado import hospedagem_fora_da_viagem

    assert hospedagem_fora_da_viagem(_contexto_do_rio(), mensagem) == esperado


def _aeroporto_so_via(nome="Aeroporto Santos Dumont"):
    return _resultado_so_com_tipo_principal(nome, None, ("route",))  # o que o Google devolveu no reteste 5


def test_D7_santos_dumont_primeira_busca_so_traz_a_via_segunda_tentativa_acha_o_aeroporto():
    from app.mapas.pesquisa import montar_consulta

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    sdu = _resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))
    chamadas = []

    async def pesquisar(_configuracao, pedido):
        chamadas.append(pedido)
        return [_aeroporto_so_via()] if len(chamadas) == 1 else [sdu]

    from app.ia.ferramentas import ExecutorDeFerramentas

    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="Meu voo de volta sai do Santos Dumont às 18h", recentes=(), pesquisar=pesquisar)
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")

    assert [c["nome"] for c in resposta["candidatos"]] == ["Aeroporto Santos Dumont"] and len(chamadas) == 2  # teto do turno: 2
    assert montar_consulta(chamadas[0])["textQuery"] == "aeroporto Santos Dumont em Rio de Janeiro"
    assert montar_consulta(chamadas[1])["textQuery"] == "Santos Dumont Airport em Rio de Janeiro"


def test_D7_se_as_duas_tentativas_falham_diz_que_nao_encontrou_nunca_que_nao_foi_pesquisado():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    chamadas = []

    async def pesquisar(_configuracao, pedido):
        chamadas.append(pedido)
        return [_aeroporto_so_via()]

    from app.ia.ferramentas import ExecutorDeFerramentas

    executor = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="saio do Santos Dumont às 18h", recentes=(), pesquisar=pesquisar)
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")
    assert resposta["candidatos"] == [] and len(chamadas) == 2 and executor.sem_resultado is True

    import json

    from app.ia.ferramentas import NOME_PROPOR

    from tests.test_assistente_b2 import _plano_de

    proposta = json.loads(asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00")))))
    plano = executor.plano_recusado
    assert plano is not None and plano.codigo == "lugar_desconhecido"
    assert "ainda não foi pesquisado" not in plano.pergunta and "Não encontrei esse lugar" in plano.pergunta


def test_D7_busca_de_galeao_que_acha_de_primeira_nao_gasta_a_segunda():
    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, buscas = _executor_de_pesquisa(contexto, [_resultado_so_com_tipo_principal("Aeroporto do Galeão", "international_airport")])
    resposta = _chamar_pesquisa(executor, categoria="aeroporto", texto="Galeão", cidade="Rio de Janeiro")
    assert resposta["candidatos"] and len(buscas) == 1


def test_S10_turno2_escolha_pelo_nome_ou_posicao_da_lista_vira_cartao_direto():
    from app.ia.composto.hospedagem import hotel_escolhido_da_lista
    from app.ia.ferramentas import NOME_PROPOR

    ritz = _por_area("Ritz Leblon Hotel", ["Ritz Leblon Hotel", "Janeiro Hotel", "Sheraton Grand"], numero=1)
    janeiro = _por_area("Janeiro Hotel", ["Ritz Leblon Hotel", "Janeiro Hotel", "Sheraton Grand"], numero=2)
    recentes = (ritz, janeiro)
    assert hotel_escolhido_da_lista(recentes, "Ritz Leblon Hotel") is ritz
    assert hotel_escolhido_da_lista(recentes, "Inclua a opção 2 no roteiro", imediato=True) is janeiro
    assert hotel_escolhido_da_lista(recentes, "o segundo", imediato=True) is janeiro
    assert hotel_escolhido_da_lista(recentes, "Quero um hotel no Leblon") is None

    contexto = _contexto_rio_e_sp_com_hotel_so_no_rio()
    executor, _ = _executor_de_pesquisa(contexto, [], "Ritz Leblon Hotel")
    executor.escolha_de_hotel = ritz
    from app.ia.turno import SaidaDoTurno

    forca = executor.revisar(SaidaDoTurno(intencao="recomendacao", texto="Você quer que eu inclua esse hotel no roteiro ou ver mais detalhes?"))
    assert forca is not None and forca[1] == NOME_PROPOR and "lugar_ref=r1" in forca[0]
    assert executor.revisar(SaidaDoTurno(intencao="recomendacao", texto="x")) is None or executor.escolha_forcada  # só uma vez por turno


# ---------- R1 (revisão): escolha por posição só logo depois da lista e sem substantivo ----------

_LISTA = ["Ritz Leblon Hotel", "Janeiro Hotel", "Rio Hotel", "Hotel Ipanema Inn"]


def _recentes_de_hotel():
    return tuple(_por_area(nome, _LISTA, numero=i) for i, nome in enumerate(_LISTA, start=1))


@pytest.mark.parametrize("mensagem", [
    "quero o segundo dia livre", "no segundo dia quero ir à praia", "remova a primeira atividade do dia 3",
    "o primeiro restaurante não, prefiro outro", "item 3 do dia 1", "a 3 noite eu quero jantar fora", "o terceiro passeio sai muito cedo",
    "a primeira parada do dia 2 pode ser mais tarde", "opção 2 do almoço",
])
def test_R1_pedido_que_nao_e_sobre_hotel_nunca_escolhe_hotel_mesmo_logo_depois_da_lista(mensagem):
    from app.ia.composto.hospedagem import hotel_escolhido_da_lista

    assert hotel_escolhido_da_lista(_recentes_de_hotel(), mensagem, imediato=True) is None
    assert hotel_escolhido_da_lista(_recentes_de_hotel(), mensagem, imediato=False) is None


@pytest.mark.parametrize("mensagem", ["o segundo", "opção 2", "Inclua a opção 2 no roteiro", "pode ser a 2", "o segundo, por favor", "2º"])
def test_R1_escolhas_legitimas_por_posicao_logo_depois_da_lista_continuam_funcionando(mensagem):
    from app.ia.composto.hospedagem import hotel_escolhido_da_lista

    escolhido = hotel_escolhido_da_lista(_recentes_de_hotel(), mensagem, imediato=True)
    assert escolhido is not None and escolhido.nome == "Janeiro Hotel"


def test_R1_posicao_fora_do_turno_imediato_nao_escolhe_mas_o_nome_do_hotel_sim():
    from app.ia.composto.hospedagem import hotel_escolhido_da_lista

    assert hotel_escolhido_da_lista(_recentes_de_hotel(), "o segundo", imediato=False) is None
    assert hotel_escolhido_da_lista(_recentes_de_hotel(), "opção 2", imediato=False) is None
    assert hotel_escolhido_da_lista(_recentes_de_hotel(), "Hotel Ipanema Inn", imediato=False).nome == "Hotel Ipanema Inn"


def test_R1_imediato_so_quando_a_fala_anterior_do_assistente_e_a_lista_ou_a_pergunta():
    from app.ia.composto.hospedagem import lista_de_hotel_imediata

    recentes = _recentes_de_hotel()
    assert lista_de_hotel_imediata(recentes, "Posso trocar. Opções: 1. Ritz Leblon Hotel 2. Janeiro Hotel. Qual prefere?") is True
    assert lista_de_hotel_imediata(recentes, "Qual destes hotéis prefere? Escolha um e eu preparo a alteração.") is True
    assert lista_de_hotel_imediata(recentes, "Preparei a alteração do dia 2. Confirme pelo botão.") is False
    assert lista_de_hotel_imediata(recentes, None) is False
    assert lista_de_hotel_imediata((), "Ritz Leblon Hotel") is False  # sem lista de área em memória


def test_R1_turno_completo_dia_livre_depois_da_lista_nao_forca_hospedagem(monkeypatch):
    """A lista de hotéis continua nos recentes, mas a fala anterior do assistente foi outra coisa e a mensagem fala de dias."""

    from app.ia.composto.hospedagem import hotel_escolhido_da_lista, lista_de_hotel_imediata

    recentes = _recentes_de_hotel()
    mensagem = "quero o segundo dia livre"
    imediato = lista_de_hotel_imediata(recentes, "Pronto, ajustei o dia 1.")
    assert hotel_escolhido_da_lista(recentes, mensagem, imediato=imediato) is None


def test_R2_preposicao_nao_entra_na_area():
    from app.ia.destino_citado import area_pedida

    assert area_pedida("um hotel perto da praia no Leblon") is not None
    assert "no" not in area_pedida("um hotel perto da praia no Leblon") and "perto" not in area_pedida("um hotel perto da praia no Leblon")


# ---------- D8: o aeroporto achado sobrevive à pergunta de encaixe ----------


def test_D8_pedido_pendente_guarda_o_candidato_e_o_codigo_da_pergunta(monkeypatch):
    """O que sobrevive à pergunta: o PedidoPendente leva o código da recusa e o aeroporto verificado citado pelos itens."""

    import json

    from app.ia.ferramentas import ExecutorDeFerramentas, FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
    from tests.test_assistente_b2 import _plano_de

    contexto = _contexto_do_rio()
    sdu = _resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))
    executor, _ = _executor_de_pesquisa(contexto, [sdu], "Meu voo de volta sai do Santos Dumont às 18h")
    _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")
    asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00"))))

    pendente = executor.pedido_recusado
    assert pendente is not None and pendente.codigo == "saida_atividade_nao_cabe"
    assert [ref for ref, _c in pendente.candidatos] == ["b1"] and pendente.candidatos[0][1].nome == "Aeroporto Santos Dumont"


def test_D8_resposta_retirar_do_roteiro_reaplica_o_mesmo_aeroporto_e_hora_sem_novo_modelo_nem_busca(monkeypatch):
    import json

    from app.servicos import recomendacoes
    from app.ia.ferramentas import ExecutorDeFerramentas, NOME_PROPOR
    from app.ia.assistente import AssistenteServico
    from tests.test_assistente_b2 import _plano_de

    contexto = _contexto_do_rio()
    sdu = _resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))
    # turno 1 (como no reteste real): a busca acha o aeroporto e o plano pergunta o encaixe
    executor, _ = _executor_de_pesquisa(contexto, [sdu], "Meu voo de volta sai do Santos Dumont às 18h")
    _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")
    asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00"))))
    pendente = executor.pedido_recusado
    assert pendente.codigo == "saida_atividade_nao_cabe" and executor.plano is None

    # turno 2: só o servidor — sem modelo e sem busca
    servico = AssistenteServico.__new__(AssistenteServico)
    servico._configuracao = None
    servico._pesquisar = lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("nova busca"))
    turno2 = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem="Retirar do roteiro", recentes=(), pesquisar=servico._pesquisar)
    turno2.semear(pendente)
    refeito = servico._reaplicar_encaixe(pendente, turno2, contexto, "Retirar do roteiro", [])

    assert refeito is not None and refeito.plano is not None and refeito.pesquisas == 0
    tipos = [o.tipo for o in refeito.plano.operacoes]
    assert "definir_aeroporto_saida" in tipos and "remover_atividade" in tipos
    saida = next(o for o in refeito.plano.operacoes if o.tipo == "definir_aeroporto_saida")
    assert saida.hora_do_voo == time(18, 0) and "Santos Dumont" in saida.explicacao
    assert refeito.plano.situacao == "validada"


def test_D8_resposta_manter_tambem_reaplica_e_resposta_ambigua_cai_no_fluxo_normal():
    import json

    from app.ia.assistente import AssistenteServico
    from app.ia.ferramentas import ExecutorDeFerramentas, NOME_PROPOR
    from tests.test_assistente_b2 import _plano_de

    contexto = _contexto_do_rio()
    sdu = _resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))
    executor, _ = _executor_de_pesquisa(contexto, [sdu], "saio do Santos Dumont às 18h")
    _chamar_pesquisa(executor, categoria="aeroporto", texto="Santos Dumont", cidade="Rio de Janeiro")
    asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00"))))
    pendente = executor.pedido_recusado

    servico = AssistenteServico.__new__(AssistenteServico)
    servico._configuracao = None
    servico._pesquisar = None

    def novo(mensagem):
        e = ExecutorDeFerramentas(configuracao=None, contexto=contexto, mensagem=mensagem, recentes=(), pesquisar=None)
        e.semear(pendente)
        return e

    manter = servico._reaplicar_encaixe(pendente, novo("Manter e mudar o horário do voo"), contexto, "Manter e mudar o horário do voo", [])
    assert manter is None or manter.plano is not None  # manter pede outro horário: o fluxo normal (modelo) segue se não houver cartão
    assert servico._reaplicar_encaixe(pendente, novo("não sei"), contexto, "não sei", []) is None
    assert servico._reaplicar_encaixe(pendente, novo("retirar ou manter"), contexto, "retirar ou manter", []) is None  # ambígua
    assert servico._reaplicar_encaixe(None, novo("Retirar do roteiro"), contexto, "Retirar do roteiro", []) is None


def test_D8_lugar_de_busca_anterior_nunca_e_dito_como_nao_pesquisado():
    from app.servicos.recomendacoes import PedidoPendente

    contexto = _contexto_do_rio()
    pendente = PedidoPendente(pergunta="x", itens=({"operacao": "definir_aeroporto_saida", "lugar_ref": "b1", "hora_de_saida": "18:00"},), posicao=1, total=1,
                              codigo="saida_atividade_nao_cabe", candidatos=())  # o candidato se perdeu (cenário do reteste)
    executor, _ = _executor_de_pesquisa(contexto, [], "Retirar do roteiro")
    executor.semear(pendente)
    assert executor.busca_anterior is True
    import json

    from app.ia.ferramentas import NOME_PROPOR
    from tests.test_assistente_b2 import _plano_de

    asyncio.run(executor.executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00"))))
    plano = executor.plano_recusado
    assert plano.codigo == "lugar_desconhecido" and "ainda não foi pesquisado" not in plano.pergunta
    assert "Não encontrei esse lugar" in plano.pergunta


def test_D8_fluxo_de_2_turnos_pelo_servico_o_segundo_turno_nao_chama_o_modelo_nem_busca(monkeypatch):
    import json

    from app.servicos import recomendacoes
    from app.ia.assistente import AssistenteServico
    from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
    from tests.test_assistente_b2 import _Modelo, _configuracao, _fabrica, _plano_de, _saida
    from tests.test_assistente_b3 import _cenario, _falar

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    chamadas = []

    async def pesquisar(_configuracao, pedido):
        chamadas.append(pedido)
        if len(chamadas) == 1:
            return [_aeroporto_so_via()]  # 1ª tentativa: só a via
        return [_resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))]

    async def turno1(executar):
        args = {campo: None for campo in ferramenta["parameters"]["required"]} | {"categoria": "aeroporto", "texto": "Santos Dumont", "cidade": "Rio de Janeiro"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00")))
        return _saida("O jantar não cabe. O que prefere?", "esclarecimento")

    async def sem_modelo(_configuracao, **_k):
        raise AssertionError("o turno 2 não deve chamar o modelo")

    primeiro = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), turno=_Modelo(turno1), pesquisar=pesquisar), "Meu voo de volta sai do Santos Dumont às 18h.")
    assert primeiro.plano.codigo == "saida_atividade_nao_cabe" and len(chamadas) == 2  # 2ª tentativa achou o aeroporto

    segundo = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), turno=sem_modelo, pesquisar=pesquisar), "Retirar do roteiro")

    assert len(chamadas) == 2  # nenhuma busca nova
    assert segundo.plano.pode_executar is True and segundo.plano.codigo != "lugar_desconhecido"
    assert {"definir_aeroporto_saida", "remover_atividade"} <= {o.tipo for o in segundo.plano.operacoes}
    assert recomendacoes.pedido_pendente is not None


# ---------- E2: mensagens naturais por tipo de operação (tabela do contrato) e cancelar ----------


@pytest.mark.parametrize(
    ("tipo_da_linha", "operacoes", "esperado"),
    [
        ("plano_composto", [("adicionar_parada", dict(nome_novo="Museu do Azulejo", numero_do_dia=2))], "Pronto! Museu do Azulejo foi adicionado ao dia 2."),
        ("plano_composto", [("adicionar_parada", dict(nome_novo="A")), ("adicionar_parada", dict(nome_novo="B"))], "Pronto! 2 lugares foram adicionados ao seu roteiro."),
        ("remover_atividade", [("remover_atividade", dict(nome_da_parada="Jantar na Lapa"))], "Pronto! Jantar na Lapa saiu do seu roteiro."),
        ("plano_composto", [("remover_atividade", dict(nome_da_parada="A")), ("remover_atividade", dict(nome_da_parada="B"))], "Pronto! 2 atividades saíram do seu roteiro."),
        ("substituir_lugar", [("substituir_lugar", dict(nome_da_parada="Bar A", nome_novo="Bar B"))], "Pronto! Bar A foi trocado por Bar B."),
        ("alterar_horarios", [("alterar_horarios", dict(nome_da_parada="Almoço"))], "Pronto! O horário de Almoço foi atualizado."),
        ("plano_composto", [("alterar_horarios", dict(nome_da_parada="A")), ("alterar_horarios", dict(nome_da_parada="B"))], "Pronto! Os horários do dia 1 foram atualizados."),
        ("reorganizar_sequencia", [("reorganizar_sequencia", dict())], "Pronto! A ordem das atividades do dia 1 foi atualizada."),
        ("transferir_entre_dias", [("transferir_entre_dias", dict(nome_da_parada="Cristo", numero_do_dia_destino=3))], "Pronto! Cristo passou para o dia 3."),
        ("ajustar_chegada", [("alterar_horarios", dict())], "Pronto! O dia 1 foi ajustado à sua chegada."),
        ("deslocar_a_partir_de", [("alterar_horarios", dict())], "Pronto! Os horários do dia 1 foram deslocados."),
        ("ajustar_ritmo", [("alterar_horarios", dict())], "Pronto! O ritmo do dia 1 foi ajustado."),
        ("plano_composto", [("adicionar_parada", dict(nome_novo="X")), ("remover_atividade", dict(nome_da_parada="Y"))], "Pronto! As alterações foram aplicadas ao seu roteiro."),
        # horário que acompanha uma inclusão não vira "mistura": a fala é da inclusão
        ("plano_composto", [("adicionar_parada", dict(nome_novo="Museu", numero_do_dia=2)), ("alterar_horarios", dict(nome_da_parada="Almoço"))], "Pronto! Museu foi adicionado ao dia 2."),
    ],
)
def test_E2_mensagem_natural_de_sucesso_por_tipo_de_operacao(tipo_da_linha, operacoes, esperado):
    linha = SimpleNamespace(tipo=tipo_da_linha, explicacao="Resumo longo do cartão que NÃO deve aparecer.")
    itens = [_operacao_de_aeroporto(tipo, **campos) for tipo, campos in operacoes]
    mensagem = _mensagem_de_sucesso(linha, itens)
    assert mensagem == esperado and "Resumo longo" not in mensagem and "foi aplicada ao roteiro" not in mensagem


def test_E2_cancelar_usa_a_frase_curta():
    from app.servicos.execucao_de_alteracao import MENSAGEM_DE_CANCELAMENTO

    assert MENSAGEM_DE_CANCELAMENTO == "Tudo bem, não alterei o seu roteiro."


# ---------- D20 (Etapa 3): aviso neutro de horários sobrepostos no roteiro-completo ----------

_AVISO_DE_HORARIOS = "Os horários de algumas atividades deste dia se sobrepõem."


def test_D20_roteiro_completo_avisa_horarios_sobrepostos_so_no_dia_que_tem_e_sem_campo_novo():
    servico, _dias, _ids, (_hotel, a, b) = _servico_do_roteiro()
    a.hora_de_inicio, a.hora_de_fim = time(9, 0), time(11, 0)
    b.hora_de_inicio, b.hora_de_fim = time(10, 0), time(12, 0)  # começa antes de a terminar
    roteiro = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA))

    dia1, dia2 = roteiro.dias
    assert dia2.avisos == [_AVISO_DE_HORARIOS] and dia1.avisos == []
    assert set(roteiro.para_json()["dias"][1]) == set(roteiro.para_json()["dias"][0])  # nenhum campo novo no contrato


def test_D20_horarios_em_sequencia_ou_sem_horario_nao_geram_aviso():
    servico, _dias, _ids, (_hotel, a, b) = _servico_do_roteiro()
    a.hora_de_inicio, a.hora_de_fim = time(9, 0), time(10, 0)
    b.hora_de_inicio, b.hora_de_fim = time(10, 0), time(11, 0)  # encosta, não cruza
    assert asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA)).dias[1].avisos == []
    a.hora_de_inicio = a.hora_de_fim = b.hora_de_inicio = b.hora_de_fim = None
    assert asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA)).dias[1].avisos == []


def test_D20_o_aviso_soma_com_os_outros_avisos_do_dia_sem_duplicar():
    servico, _dias, _ids, (_hotel, a, b) = _servico_do_roteiro()
    longe = _lugar_orm(uuid.uuid4(), "-23.55", "-46.63", "Ibirapuera")
    servico._lugares.buscar_por_ids.return_value = [*servico._lugares.buscar_por_ids.return_value, longe]
    a.id_lugar = b.id_lugar = longe.id  # dia 2 em São Paulo, hotel no Rio: aviso de hospedagem
    a.hora_de_inicio, a.hora_de_fim = time(9, 0), time(11, 0)
    b.hora_de_inicio, b.hora_de_fim = time(10, 30), time(12, 0)

    avisos = asyncio.run(servico.buscar(_CONTA, _VIAGEM, _PROPOSTA)).dias[1].avisos

    assert avisos == ["Sem hospedagem definida nesta cidade; peça ao assistente para incluir o hotel.", _AVISO_DE_HORARIOS]
    assert len(avisos) == len(set(avisos))


def test_D20_o_calculo_tambem_leva_o_aviso_de_horarios_sobrepostos_sem_duplicar(monkeypatch):
    """O cliente SUBSTITUI os avisos do dia pelos do cálculo: o aviso do roteiro-completo não pode sumir depois de "Calcular"."""

    servico, _ids, (_hotel, _a1, c, d), id_do_dia = _cenario_do_calculo()
    c.hora_de_inicio, c.hora_de_fim = time(9, 0), time(11, 0)
    d.hora_de_inicio, d.hora_de_fim = time(10, 0), time(12, 0)  # cruza com C
    _medir_com(monkeypatch, [TrechoMedido(6400, 1080, "ida"), TrechoMedido(2000, 600, "meio"), TrechoMedido(7100, 1200, "volta")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert resultado.avisos.count(_AVISO_DE_HORARIOS) == 1
    # a mesma frase e a mesma regra do roteiro-completo (uma só função)
    from app.servicos.disponibilidade_de_deslocamento import AVISO_HORARIOS_SOBREPOSTOS, aviso_de_horarios_sobrepostos

    assert AVISO_HORARIOS_SOBREPOSTOS == _AVISO_DE_HORARIOS and aviso_de_horarios_sobrepostos([c, d]) == _AVISO_DE_HORARIOS


def test_D20_o_calculo_sem_cruzamento_nao_traz_o_aviso(monkeypatch):
    servico, _ids, (_hotel, _a1, c, d), id_do_dia = _cenario_do_calculo()
    c.hora_de_inicio, c.hora_de_fim = time(9, 0), time(10, 0)
    d.hora_de_inicio, d.hora_de_fim = time(10, 0), time(11, 0)
    _medir_com(monkeypatch, [TrechoMedido(6400, 1080, "ida"), TrechoMedido(2000, 600, "meio"), TrechoMedido(7100, 1200, "volta")])

    resultado = asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, id_do_dia, PedidoDoDia(), _configuracao()))

    assert _AVISO_DE_HORARIOS not in resultado.avisos
