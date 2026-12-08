"""Tarefa 20: um hotel por destino na geração (realocação do check-in e reparo com âncora). Puro, só objetos em memória."""

import asyncio
import uuid
from datetime import date, time
from types import SimpleNamespace

from sqlalchemy.exc import IntegrityError

from app.ia.hospedagem_da_geracao import completar_hospedagens, realocar_check_in
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.prompts.roteiro import INSTRUCOES_DE_ROTEIRO
from app.ia.prompts.saida import DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.repositorios.parada import ParadaRepository
from app.servicos.contexto_da_viagem import DestinoDoContexto, PontoDoContexto
from tests.test_geracao_locais import _identificar, _sub, _substitutas
from tests.test_ia_geracao_roteiro import _CONTA, _VIAGEM, _Memoria, _configuracao, _contexto, _fabrica, _ligar, _uso
from tests.test_ia_geracao_roteiro import _parada as _parada_crua
from tests.test_ia_geracao_roteiro import _saida as _saida_crua


def _destino(ordem, cidade, dias):
    return SimpleNamespace(id=uuid.uuid4(), ordem_do_destino=ordem, nome_destino=cidade, cidade=cidade, pais=None, quantidade_de_dias=dias)


ROMA, BRUXELAS = _destino(1, "Roma", 3), _destino(2, "Bruxelles", 2)
DESTINOS = [ROMA, BRUXELAS]
MAPA = {1: ROMA, 2: ROMA, 3: ROMA, 4: BRUXELAS, 5: BRUXELAS}


def _parada(ordem, nome, cidade, inicio, fim, tipo="atracao"):
    return ParadaCandidata(
        ordem_no_dia=ordem, nome_da_parada=nome, cidade=cidade, pais="Bélgica" if cidade == "Bruxelles" else "Itália",
        hora_de_inicio=time(inicio), hora_de_fim=time(fim),
        tipo_da_parada=tipo,
    )


def _dia(numero, cidade, *extras):
    return DiaCandidato.model_construct(
        numero_do_dia=numero, paradas=[_parada(1, f"A{numero}", cidade, 9, 11), _parada(2, f"B{numero}", cidade, 14, 16), *extras]
    )


def _dias(hotel_no_dia_3=None, hotel_no_dia_4=None):
    return [
        _dia(1, "Roma", _parada(3, "Hotel Roma", "Roma", 17, 18, "hospedagem")),
        _dia(2, "Roma"),
        _dia(3, "Roma", *([hotel_no_dia_3] if hotel_no_dia_3 else [])),
        _dia(4, "Bruxelles", *([hotel_no_dia_4] if hotel_no_dia_4 else [])),
        _dia(5, "Bruxelles"),
    ]


def _nomes(dia):
    return [p.nome_da_parada for p in dia.paradas]


def test_check_in_da_cidade_seguinte_na_vespera_vai_para_o_primeiro_dia_dela():
    hotel = _parada(3, "Hotel Bruxelas", "Bruxelles", 18, 19, "hospedagem")
    novos = realocar_check_in(_dias(hotel_no_dia_3=hotel), MAPA)
    assert "Hotel Bruxelas" not in _nomes(novos[2])
    movido = next(p for p in novos[3].paradas if p.nome_da_parada == "Hotel Bruxelas")
    assert (movido.hora_de_inicio, movido.hora_de_fim) == (time(18), time(19))
    assert [p.ordem_no_dia for p in novos[3].paradas] == [1, 2, 3]


def test_horario_ocupado_no_destino_usa_uma_janela_livre_sem_sobrepor():
    hotel = _parada(3, "Hotel Bruxelas", "Bruxelles", 10, 11, "hospedagem")
    movido = next(p for p in realocar_check_in(_dias(hotel_no_dia_3=hotel), MAPA)[3].paradas if p.nome_da_parada == "Hotel Bruxelas")
    assert (movido.hora_de_inicio, movido.hora_de_fim) == (time(16), time(16, 30))  # depois da última parada do dia


def test_destino_que_ja_tem_hotel_nao_ganha_um_segundo():
    novos = realocar_check_in(
        _dias(
            hotel_no_dia_3=_parada(3, "Hotel X", "Bruxelles", 18, 19, "hospedagem"),
            hotel_no_dia_4=_parada(3, "Hotel Y", "Bruxelles", 17, 18, "hospedagem"),
        ),
        MAPA,
    )
    assert sum(p.tipo_da_parada == "hospedagem" for p in novos[3].paradas) == 1


def _ancoras(*hoteis):
    return SimpleNamespace(
        por_ref={
            f"h{n}": SimpleNamespace(
                ref=f"h{n}", tipo_da_parada="hospedagem", cidade=cidade, resultado=SimpleNamespace(nome_do_lugar=nome, latitude=50)
            )
            for n, (nome, cidade) in enumerate(hoteis, start=1)
        }
    )


def _saida(dias):
    return SaidaDeGeracao.model_construct(candidato=SimpleNamespace(dias=dias, model_copy=lambda update: SimpleNamespace(**update)))


def test_destino_sem_hotel_recebe_o_confirmado_pelo_mapa_no_primeiro_dia():
    saida, incluidas, avisos = completar_hospedagens(_saida(_dias()), DESTINOS, _ancoras(("Hotel Real", "Bruxelles")))
    dias = saida.candidato.dias
    assert "Hotel Real" in _nomes(dias[3]) and "Hotel Real" not in _nomes(dias[4])
    assert list(incluidas) == [(4, "hotel real")] and avisos == []
    assert sum(p.tipo_da_parada == "hospedagem" for d in dias for p in d.paradas) == 2


def test_sem_hotel_confirmado_nada_e_inventado_e_a_pessoa_e_avisada():
    saida, incluidas, avisos = completar_hospedagens(_saida(_dias()), DESTINOS, _ancoras(("Hotel de Roma", "Roma")))
    assert incluidas == {} and avisos == ["Sem hospedagem definida em Bruxelles."]
    assert sum(p.tipo_da_parada == "hospedagem" for d in saida.candidato.dias for p in d.paradas) == 1


def test_check_in_reparado_vem_depois_da_ultima_parada_com_pais_real():
    saida, _incluidas, _avisos = completar_hospedagens(_saida(_dias()), DESTINOS, _ancoras(("Hotel Real", "Bruxelles")))
    hotel = next(p for p in saida.candidato.dias[3].paradas if p.nome_da_parada == "Hotel Real")
    assert (hotel.hora_de_inicio, hotel.pais) == (time(16), "Bélgica")


def test_dia_cheio_ate_tarde_usa_intervalo_a_partir_das_14h():
    dias = _dias()
    dias[3] = DiaCandidato.model_construct(
        numero_do_dia=4,
        paradas=[_parada(1, "A4", "Bruxelles", 9, 11), _parada(2, "B4", "Bruxelles", 17, 23),
                 _parada(3, "C4", "Bruxelles", 23, 23).model_copy(update={"hora_de_fim": time(23, 50)})],
    )
    saida, _i, _a = completar_hospedagens(_saida(dias), DESTINOS, _ancoras(("Hotel Real", "Bruxelles")))
    assert next(p for p in saida.candidato.dias[3].paradas if p.nome_da_parada == "Hotel Real").hora_de_inicio == time(14)


def test_o_prompt_pede_hotel_em_todo_destino_com_pernoite():
    assert "mais de uma noite" not in INSTRUCOES_DE_ROTEIRO
    assert "o último dia de um destino fica inteiro nele" in INSTRUCOES_DE_ROTEIRO


def test_geracao_completa_move_o_check_in_e_nao_pede_hotel_na_cidade_errada(monkeypatch):
    """O caso relatado, pelo fluxo real da geração (dublês de IA, mapa e banco)."""

    destinos = [
        DestinoDoContexto(id=uuid.uuid4(), ordem_do_destino=n, nome_destino=cidade, cidade=cidade, quantidade_de_dias=2)
        for n, cidade in enumerate(("Roma", "Bruxelles"), start=1)
    ]
    base = _contexto()
    contexto = base.model_copy(
        update={
            "destinos": destinos,
            "viagem": base.viagem.model_copy(update={"quantidade_de_dias": 4, "data_de_termino": date(2026, 12, 4), "atracoes": None}),
        }
    )

    def parada(ordem, nome, cidade, inicio, fim, tipo="atracao"):
        return _parada_crua(
            ordem_no_dia=ordem, nome_da_parada=nome, cidade=cidade, hora_de_inicio=f"{inicio}:00:00", hora_de_fim=f"{fim}:00:00",
            tipo_da_parada=tipo,
        )

    roteiro = {
        1: [parada(1, "Hotel Roma", "Roma", "08", "09", "hospedagem"), parada(2, "Coliseu", "Roma", "10", "12")],
        2: [parada(1, "Panteão", "Roma", "09", "11"), parada(2, "Hotel Bruxelas", "Bruxelles", "18", "19", "hospedagem"),
            parada(3, "Fontana di Trevi", "Roma", "12", "13")],
        3: [parada(1, "Grand-Place", "Bruxelles", "09", "11"), parada(2, "Atomium", "Bruxelles", "12", "14")],
        4: [parada(1, "Manneken Pis", "Bruxelles", "09", "11"), parada(2, "Mont des Arts", "Bruxelles", "12", "14")],
    }
    resposta = _saida_crua(
        quantidade_de_dias=4,
        data_de_termino="2026-12-04",
        dias=[{"numero_do_dia": n, "data_dia": f"2026-12-0{n}", "titulo_do_dia": "Dia", "paradas": p} for n, p in roteiro.items()],
    )
    memoria = _Memoria()
    _ligar(monkeypatch, memoria, contexto)
    _identificar(monkeypatch, {p["nome_da_parada"] for dia in roteiro.values() for p in dia})
    substituir = _substitutas()

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(resposta)

    servico = GeracaoDeRoteiroServico(_fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=substituir)
    resultado = asyncio.run(servico.gerar(_CONTA, _VIAGEM))

    por_dia = {dia.numero_do_dia: [p.nome_da_parada for p in dia.paradas] for dia in resultado.dias}
    assert "Hotel Bruxelas" in por_dia[3] and "Hotel Bruxelas" not in por_dia[2]
    assert substituir.chamadas == []
    assert not any("retiradas" in aviso or "Sem hospedagem" in aviso for aviso in resultado.avisos)


def test_segunda_rodada_nao_repete_a_ordem_ja_ocupada(monkeypatch):
    """07/12, 18:20: `indice_unico_ordem_no_dia` (dia 3, ordem 3) derrubou a rodada. Depois do saneamento, o servidor inseriu um
    ponto obrigatório (Pantheon) e renumerou o dia; a parada mantida passou a ocupar a ordem que a vaga ainda pedia."""

    base = _contexto("Gramado")
    destino = base.destinos[0].model_copy(update={"pontos": [PontoDoContexto(ordem=1, nome="Lago Negro", place_id="g-lago", cidade="Gramado", pais="Brasil")]})
    memoria = _Memoria()
    _ligar(monkeypatch, memoria, base.model_copy(update={"destinos": [destino]}))
    paradas = [
        _parada_crua(ordem_no_dia=ordem, nome_da_parada=nome, cidade=cidade, pais="Brasil", hora_de_inicio=f"{h}:00:00", hora_de_fim=f"{h}:45:00")
        for ordem, nome, cidade, h in ((1, "Atração 1", "Gramado", "11"), (2, "Atração 2", "Gramado", "12"), (3, "Fora", "Canela", "16"))
    ]
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Lago Negro", "Mini Mundo"})
    adicionar = ParadaRepository.adicionar
    colisoes = []

    async def com_a_restricao_do_banco(self, parada):
        """`indice_unico_ordem_no_dia`: o dublê de banco não a aplica sozinho."""

        chave = (parada.id_do_dia, parada.ordem_no_dia)
        if any(chave == (getattr(p, "id_do_dia", None), getattr(p, "ordem_no_dia", None)) for p in [*memoria.paradas, *self._sessao.novos]):
            colisoes.append(chave)
            raise IntegrityError("indice_unico_ordem_no_dia", None, Exception())
        return await adicionar(self, parada)

    monkeypatch.setattr(ParadaRepository, "adicionar", com_a_restricao_do_banco)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(_saida_crua(paradas))

    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=_substitutas(_sub(nome="Mini Mundo", ordem_no_dia=3))
    )
    resultado = asyncio.run(servico.gerar(_CONTA, _VIAGEM))

    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    ordens = [p.ordem_no_dia for p in memoria.paradas]
    assert colisoes == []
    assert "Lago Negro" in nomes and "Mini Mundo" in nomes
    assert len(ordens) == len(set(ordens))
