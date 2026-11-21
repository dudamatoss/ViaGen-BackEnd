"""BATERIA C — matriz de disponibilidade de deslocamento (D5'/D9), SEM banco, SEM rede, SEM Google.

Executa a função única do Backend (`avaliar_dia`) sobre dias sintéticos e confere cada linha de `cenarios_c.MATRIZ`
(contrato: etapas/contratos.md §2). Não substitui os testes de HTTP/422 do Backend; cobre a regra de negócio completa."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timezone
from decimal import Decimal

import pytest

from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.persistencia import registrar_modelos
from app.servicos.disponibilidade_de_deslocamento import avaliar_dia, esquecer_falhas, registrar_falha_de_identificacao

from tests.assistente_bateria.cenarios_c import MATRIZ, PROPRIEDADES_DE_DESLOCAMENTO, TABELA_DO_FRONTEND

registrar_modelos()
_DIA = uuid.uuid4()
_AGORA = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _limpo():
    esquecer_falhas()
    yield
    esquecer_falhas()


def _lugar(lat="38.7", lng="-9.1") -> Lugar:
    i = uuid.uuid4()
    return Lugar(id=i, id_google=f"t11-{i.hex[:8]}", nome_do_lugar="L", tipo_busca="busca_de_texto_no_google",
                 latitude=Decimal(lat), longitude=Decimal(lng), data_consulta=_AGORA)


def montar(linha):
    paradas, lugares, falhadas = [], {}, []
    for ordem, estado in enumerate(linha.paradas, start=1):
        tipo = {"sem": "chegada"}.get(estado, "atracao")
        id_lugar = None
        if estado == "loc":
            lg = _lugar(str(38 + ordem / 100), str(-9 - ordem / 100))
            lugares[lg.id], id_lugar = lg, lg.id
        elif estado == "coordinv":
            lg = _lugar("95", "-9.1")          # latitude fora da faixa
            lugares[lg.id], id_lugar = lg, lg.id
        minutos = 6 * 60 + ordem * 30                       # sequência crescente sem sobreposição (até 28 paradas)
        ini, fim = time(minutos // 60, minutos % 60), time((minutos + 25) // 60, (minutos + 25) % 60)
        if linha.cruzam_horarios and ordem <= 2:
            ini, fim = (time(10, 0), time(11, 30)) if ordem == 1 else (time(11, 0), time(12, 0))
        p = Parada(id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=ordem, id_lugar=id_lugar, nome_da_parada=f"Parada {ordem}",
                   cidade="Lisboa", pais="Portugal", tipo_da_parada=tipo, hora_de_inicio=ini, hora_de_fim=fim)
        paradas.append(p)
        if estado == "falha" or (estado == "coordinv" and "falha" in linha.id):
            falhadas.append(p.id)
    return paradas, lugares, falhadas


def _avaliar(linha):
    paradas, lugares, falhadas = montar(linha)
    # linha M15: as paradas "coordinv" também falharam (a terceira já é "falha"); registramos as duas primeiras
    if linha.id == "M15":
        falhadas += [p.id for p in paradas[:2]]
    registrar_falha_de_identificacao(falhadas)
    return avaliar_dia(_DIA, 1, paradas, lugares).disponibilidade


@pytest.mark.parametrize("linha", MATRIZ, ids=lambda l: l.id)
def test_linha_da_matriz(linha):
    d = _avaliar(linha)
    assert d.pode_calcular is linha.calcular, (linha.id, d.codigo_calcular)
    assert d.pode_propor is linha.propor, (linha.id, d.codigo_propor)
    assert d.codigo_calcular == linha.codigo_calcular and d.codigo_propor == linha.codigo_propor
    assert d.parcial is linha.parcial
    if linha.calcular:
        assert d.trechos_possiveis == linha.trechos
    if linha.propor:
        assert d.segmentos_otimizaveis == linha.segmentos
    # só mostra botão com condição; indisponível sempre explica (frase discreta não vazia) — exceto dia vazio/1 parada
    if not (d.pode_calcular or d.pode_propor):
        assert (d.motivo or "").strip(), f"{linha.id}: indisponível sem motivo para mostrar"
    for esperado in ("falha",):
        nomes = [p.nome for p in d.paradas_sem_localizacao]
        n_falha = sum(1 for e in linha.paradas if e == "falha")
        if linha.id != "M15":
            assert len(nomes) == n_falha
            for nome in nomes:
                assert nome in (d.motivo or ""), f"{linha.id}: o motivo não cita {nome!r}"


def test_chegada_livre_e_deslocamento_nunca_bloqueiam_nem_viram_ponto_mesmo_com_lugar_herdado():
    paradas, lugares = [], {}
    for ordem, tipo in enumerate(["chegada", "atracao", "atracao", "livre", "deslocamento"], start=1):
        lg = _lugar(str(38 + ordem / 100), str(-9 - ordem / 100))
        lugares[lg.id] = lg
        paradas.append(Parada(id=uuid.uuid4(), id_do_dia=_DIA, ordem_no_dia=ordem, id_lugar=lg.id, nome_da_parada=f"P{ordem}",
                              cidade="Lisboa", pais="Portugal", tipo_da_parada=tipo, hora_de_inicio=time(8 + ordem, 0), hora_de_fim=time(8 + ordem, 30)))
    r = avaliar_dia(_DIA, 1, paradas, lugares)
    assert r.disponibilidade.trechos_possiveis == 1 and r.disponibilidade.pode_calcular is True
    assert r.disponibilidade.paradas_sem_localizacao == [] and r.disponibilidade.paradas_a_identificar == []


def test_a_consulta_nao_usa_rede_nem_sessao(monkeypatch):
    """P1: qualquer tentativa de rede/banco na avaliação falha o teste."""
    import socket

    def sem_rede(*_a, **_k):
        raise AssertionError("a disponibilidade não pode abrir conexão")

    monkeypatch.setattr(socket, "socket", sem_rede)
    monkeypatch.setattr(socket, "create_connection", sem_rede)
    linha = next(l for l in MATRIZ if l.id == "M08")
    assert _avaliar(linha).pode_calcular is True


def test_a_matriz_e_a_lista_de_propriedades_estao_completas():
    assert len({l.id for l in MATRIZ}) == len(MATRIZ) >= 18
    assert len(PROPRIEDADES_DE_DESLOCAMENTO) >= 10 and len(TABELA_DO_FRONTEND) >= 8
    for l in MATRIZ:
        assert not (l.propor and not (l.calcular or l.segmentos >= 1))
        if not l.calcular:
            assert l.codigo_calcular
        if not l.propor:
            assert l.codigo_propor
