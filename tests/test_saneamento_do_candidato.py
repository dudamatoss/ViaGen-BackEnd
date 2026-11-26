"""Saneamento por parada: uma parada ruim não derruba a geração paga (defeito `destino_extra`). Só fakes."""

import asyncio
import logging
import uuid
from datetime import time

import pytest

from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.validacao import CandidatoRejeitado, sanear_candidato
from app.repositorios.parada import ParadaRepository
from tests.test_geracao_locais import _identificar, _sub, _substitutas
from tests.test_ia_geracao_roteiro import (
    _CONTA,
    _VIAGEM,
    _Memoria,
    _configuracao,
    _contexto,
    _destinos_do_questionario,
    _fabrica,
    _ligar,
    _parada,
    _saida,
    _saida_de_sete_dias,
    _uso,
)

_HORAS = [("09:00:00", "10:30:00"), ("11:00:00", "12:30:00"), ("14:00:00", "15:30:00"), ("16:00:00", "17:30:00")]


def _dia_de_gramado(fora: dict | None = None) -> list[dict]:
    fora = fora or {}
    """4 paradas em Gramado; `fora` troca campos da parada de ordem dada (ex.: {3: {"cidade": "Canela"}})."""

    paradas = []
    for ordem, (inicio, fim) in enumerate(_HORAS, start=1):
        base = _parada(
            ordem_no_dia=ordem,
            nome_da_parada=f"Atração {ordem}",
            cidade="Gramado",
            pais="Brasil",
            hora_de_inicio=inicio,
            hora_de_fim=fim,
        )
        base.update(fora.get(ordem, {}))
        paradas.append(base)
    return paradas


def _gerar_em_gramado(monkeypatch, memoria, paradas, substituir):
    contexto = _contexto("Gramado")
    _ligar(monkeypatch, memoria, contexto)

    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(_saida(paradas))

    servico = GeracaoDeRoteiroServico(
        _fabrica(memoria), _configuracao(), solicitar=pedir, solicitar_substituicao=substituir
    )
    return asyncio.run(servico.gerar(_CONTA, _VIAGEM))


def _excluir_da_memoria(monkeypatch, memoria):
    async def excluir(self, identificador):
        # a fake só grava no commit: tira também do que ainda está na sessão
        memoria.paradas[:] = [p for p in memoria.paradas if p.id != identificador]
        self._sessao.novos[:] = [p for p in self._sessao.novos if getattr(p, "id", None) != identificador]
        return object()

    monkeypatch.setattr(ParadaRepository, "excluir", excluir)


# --- uma parada em cidade vizinha não derruba a geração -------------------------------------------------------


def test_parada_em_cidade_vizinha_e_retirada_e_a_geracao_conclui(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas()  # sem sugestão aproveitável
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), substituir)

    assert resultado.geracao.status_geracao == "concluida"
    nomes = [p.nome_da_parada for p in resultado.dias[0].paradas]
    assert nomes == ["Atração 1", "Atração 2", "Atração 4"]
    # a cidade vizinha continua PROIBIDA: nada em Canela foi gravado
    assert all(p.cidade == "Gramado" for p in memoria.paradas)
    assert "1 atividade(s) sugeridas pela IA foram retiradas" in resultado.avisos[0]
    assert resultado.geracao.codigo_erro is None


def test_a_vaga_da_parada_retirada_vira_segunda_tentativa_na_cidade_certa(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub(nome="Mini Mundo", ordem_no_dia=3))
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4", "Mini Mundo"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), substituir)

    assert len(substituir.chamadas) == 1
    pedido = substituir.chamadas[0]["entrada"][-1]["content"]
    assert "cidade_fora_do_destino" in pedido and '"cidade":"Gramado"' in pedido
    paradas = resultado.dias[0].paradas
    assert [p.nome_da_parada for p in paradas] == ["Atração 1", "Atração 2", "Mini Mundo", "Atração 4"]
    nova = paradas[2]
    assert (nova.cidade, nova.ordem_no_dia) == ("Gramado", 3)
    assert (nova.hora_de_inicio, nova.hora_de_fim) == (time(14), time(15, 30))  # horário da vaga
    assert nova.id_lugar is not None
    assert not any("retiradas do roteiro" in a for a in resultado.avisos)  # foi recuperada
    assert any(m.nome_da_parada == "Mini Mundo" and m.cidade == "Gramado" for m in memoria.paradas)
    assert [(c.ordem_da_chamada, c.motivo) for c in memoria.chamadas] == [(1, "gerar_roteiro"), (2, "corrigir_roteiro")]


def test_vaga_nao_confirmada_e_descartada_sem_marcador_e_sem_inventar_local(monkeypatch):
    memoria = _Memoria()
    _excluir_da_memoria(monkeypatch, memoria)
    substituir = _substitutas(_sub(nome="Lugar Que Nao Existe", ordem_no_dia=3))
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4"})  # a sugestão nova não é confirmada

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), substituir)

    assert [p.nome_da_parada for p in resultado.dias[0].paradas] == ["Atração 1", "Atração 2", "Atração 4"]
    assert "Lugar Que Nao Existe" not in [m.nome_da_parada for m in memoria.paradas]
    assert "1 atividade(s) sugeridas pela IA foram retiradas" in resultado.avisos[0]


def test_sugestao_nova_em_vaga_descartada_nao_pode_repetir_o_nome_recusado(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4", "Atração 3"})
    substituir = _substitutas(_sub(nome="Atração 3", ordem_no_dia=3))

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), substituir)

    assert [p.nome_da_parada for p in resultado.dias[0].paradas] == ["Atração 1", "Atração 2", "Atração 4"]


# --- problema estrutural continua bloqueando --------------------------------------------------------------------


def test_maioria_em_outra_cidade_bloqueia_e_o_log_diz_quais_cidades(monkeypatch, caplog):
    memoria = _Memoria()
    _identificar(monkeypatch, set())
    fora = {n: {"cidade": "Canela"} for n in (2, 3, 4)}

    with caplog.at_level(logging.WARNING, logger="viagen.ia"):
        resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado(fora), _substitutas())

    assert resultado.geracao.status_geracao == "bloqueada"
    assert resultado.geracao.codigo_erro == "destino_extra"
    assert memoria.paradas == []
    log = " ".join(registro.getMessage() for registro in caplog.records)
    assert "cidades_ofensoras=['canela']" in log
    assert "cidades_dos_destinos=['gramado']" in log
    assert "salvador" not in log  # D5: local_de_partida é texto livre e não vai ao log
    assert "ausencias=" in log


def test_dia_inteiro_fora_bloqueia():
    contexto = _contexto("Gramado")
    saida = _saida(_dia_de_gramado({n: {"cidade": "Canela"} for n in (1, 2, 3, 4)}))

    with pytest.raises(CandidatoRejeitado) as erro:
        sanear_candidato(contexto, saida)

    assert erro.value.codigo == "destino_extra"
    assert "canela" in erro.value.detalhe


def test_dia_com_menos_de_duas_paradas_continua_estrutural():
    with pytest.raises(CandidatoRejeitado) as erro:
        sanear_candidato(_contexto("Gramado"), _saida(_dia_de_gramado()[:1]))
    assert erro.value.codigo == "dia_ralo"


# --- outros defeitos pontuais ---------------------------------------------------------------------------------------


def test_formato_da_cidade_com_estado_continua_aceito():
    saida, descartes = sanear_candidato(
        _contexto("Gramado"),
        _saida(_dia_de_gramado({2: {"cidade": "Gramado - RS"}, 3: {"cidade": "Gramado, Rio Grande do Sul"}})),
    )
    assert descartes == []
    assert len(saida.candidato.dias[0].paradas) == 4


def test_horario_invalido_em_uma_parada_so_retira_essa_parada():
    saida, descartes = sanear_candidato(
        _contexto("Gramado"),
        _saida(_dia_de_gramado({2: {"hora_de_fim": None}})),
    )

    assert [(d.motivo, d.ordem_no_dia) for d in descartes] == [("horario", 2)]
    assert [p.ordem_no_dia for p in saida.candidato.dias[0].paradas] == [1, 3, 4]


def test_sobreposicao_em_uma_parada_so_retira_a_parada_que_sobrepoe():
    saida, descartes = sanear_candidato(
        _contexto("Gramado"),
        _saida(_dia_de_gramado({4: {"hora_de_inicio": "15:00:00", "hora_de_fim": "16:30:00"}})),
    )

    assert [(d.motivo, d.ordem_no_dia) for d in descartes] == [("sobreposicao", 4)]
    assert [p.ordem_no_dia for p in saida.candidato.dias[0].paradas] == [1, 2, 3]


def test_dois_defeitos_em_quatro_paradas_sao_estruturais():
    with pytest.raises(CandidatoRejeitado) as erro:
        sanear_candidato(
            _contexto("Gramado"),
            _saida(
                _dia_de_gramado(
                    {
                        2: {"hora_de_fim": None},
                        4: {"hora_de_inicio": "15:00:00", "hora_de_fim": "16:30:00"},
                    }
                )
            ),
        )
    assert erro.value.codigo in {"horario_ausente", "horarios_sobrepostos"}


def test_comentario_sem_o_marcador_e_corrigido_em_vez_de_derrubar_a_geracao():
    saida, descartes = sanear_candidato(
        _contexto("Gramado"),
        _saida(_dia_de_gramado({2: {"comentario": "Visita rápida."}, 3: {"comentario": None}})),
    )

    assert descartes == []
    comentarios = [p.comentario for p in saida.candidato.dias[0].paradas]
    assert comentarios[1] == "Estimativa de planejamento. Visita rápida."
    assert comentarios[2] == "Estimativa de planejamento."
    assert all(c.startswith("Estimativa de planejamento") for c in comentarios)


def test_parada_sem_tipo_na_geracao_e_retirada_e_conta_no_mesmo_limite():
    # D3: sem tipo não há como exigir o tipo do Google; ela sairia associada só por nome. Sai, sem vaga.
    saida, descartes = sanear_candidato(_contexto("Gramado"), _saida(_dia_de_gramado({2: {"tipo_da_parada": None}})))
    assert [(d.motivo, d.ordem_no_dia) for d in descartes] == [("tipo", 2)]
    assert [p.ordem_no_dia for p in saida.candidato.dias[0].paradas] == [1, 3, 4]
    assert descartes[0].cidade_alvo is None  # nunca vira vaga

    with pytest.raises(CandidatoRejeitado) as erro:
        sanear_candidato(
            _contexto("Gramado"),
            _saida(_dia_de_gramado({n: {"tipo_da_parada": None} for n in (1, 2, 3)})),
        )
    assert erro.value.codigo == "tipo_ausente"


def test_limite_unico_soma_descartes_e_tipo_nulo():
    # D4: em 4 paradas o limite é 1. Um sem tipo + um fora da cidade = 2 > 1: estrutural.
    with pytest.raises(CandidatoRejeitado):
        sanear_candidato(
            _contexto("Gramado"),
            _saida(_dia_de_gramado({2: {"tipo_da_parada": None}, 3: {"cidade": "Canela"}})),
        )


def test_geracao_nao_associa_por_nome_parada_sem_tipo(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4"})

    resultado = _gerar_em_gramado(
        monkeypatch, memoria, _dia_de_gramado({3: {"tipo_da_parada": None}}), _substitutas()
    )

    assert resultado.geracao.status_geracao == "concluida"
    assert [p.nome_da_parada for p in resultado.dias[0].paradas] == ["Atração 1", "Atração 2", "Atração 4"]
    assert all(p.tipo_da_parada is not None for p in memoria.paradas)


def test_ponto_escolhido_retirado_vira_aviso_e_nao_bloqueia():
    # D6: o ponto escolhido pela pessoa saiu por defeito; em vez de `ponto_omitido` (que perderia a geração),
    # a validação aceita o aviso `ponto_nao_incluido`.
    from app.servicos.contexto_da_viagem import PontoDoContexto
    from app.ia.validacao import validar_candidato

    contexto = _contexto("Gramado")
    contexto.destinos[0].pontos = [
        PontoDoContexto(ordem=1, nome="Atração 3", place_id="ChIJx", cidade="Gramado", pais="Brasil", lugar=None)
    ]
    saida, descartes = sanear_candidato(contexto, _saida(_dia_de_gramado({3: {"hora_de_fim": None}})))

    assert [d.ordem_no_dia for d in descartes] == [3]
    assert any(a.problema == "ponto_nao_incluido" and "Atração 3" in a.mensagem for a in saida.candidato.avisos)
    validar_candidato(contexto, saida, parcial=True)  # não levanta `ponto_omitido`


# --- D1: ordens 1..n -------------------------------------------------------------------------------------------


def test_descarte_nao_recuperado_deixa_ordens_de_1_a_n_na_sequencia_do_horario(monkeypatch):
    memoria = _Memoria()
    _excluir_da_memoria(monkeypatch, memoria)
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), _substitutas())

    paradas = resultado.dias[0].paradas
    assert [(p.ordem_no_dia, p.nome_da_parada) for p in paradas] == [(1, "Atração 1"), (2, "Atração 2"), (3, "Atração 4")]
    # gravado: sem a lacuna 1,2,4 (que daria 409 no cálculo do deslocamento entre as paradas 2 e 4)
    gravadas = sorted(memoria.paradas, key=lambda p: p.ordem_no_dia)
    assert [(p.ordem_no_dia, p.nome_da_parada) for p in gravadas] == [(1, "Atração 1"), (2, "Atração 2"), (3, "Atração 4")]
    assert all(b.ordem_no_dia == a.ordem_no_dia + 1 for a, b in zip(gravadas, gravadas[1:]))  # o que o trecho exige


def test_paradas_ja_contiguas_nao_geram_escrita_extra(monkeypatch):
    memoria = _Memoria()
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 3", "Atração 4"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado(), _substitutas())

    assert [p.ordem_no_dia for p in resultado.dias[0].paradas] == [1, 2, 3, 4]
    assert memoria.commits == 4  # abrir, gravar o rascunho, confirmar a última ligação (B1) e fechar a geração: nenhum commit de renumeração


def test_vaga_recuperada_tambem_fica_em_sequencia(monkeypatch):
    memoria = _Memoria()
    substituir = _substitutas(_sub(nome="Mini Mundo", ordem_no_dia=3))
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4", "Mini Mundo"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, _dia_de_gramado({3: {"cidade": "Canela"}}), substituir)

    assert [(p.ordem_no_dia, p.nome_da_parada) for p in resultado.dias[0].paradas] == [
        (1, "Atração 1"),
        (2, "Atração 2"),
        (3, "Mini Mundo"),
        (4, "Atração 4"),
    ]


# --- D2: a vaga não pode colidir com parada mantida --------------------------------------------------------------


def test_vaga_que_colide_com_parada_mantida_nao_e_criada(monkeypatch):
    memoria = _Memoria()
    # a parada 3 (retirada por cidade) ocupa 14:00-16:00 e colide com a 4, mantida das 15:30 às 17:00
    paradas = _dia_de_gramado({3: {"cidade": "Canela"}, 4: {"hora_de_inicio": "15:30:00", "hora_de_fim": "17:00:00"}})
    paradas[2]["hora_de_inicio"], paradas[2]["hora_de_fim"] = "14:00:00", "16:00:00"
    substituir = _substitutas(_sub(nome="Mini Mundo", ordem_no_dia=3))
    _identificar(monkeypatch, {"Atração 1", "Atração 2", "Atração 4", "Mini Mundo"})

    resultado = _gerar_em_gramado(monkeypatch, memoria, paradas, substituir)

    assert substituir.chamadas == []  # nenhuma vaga: nada a pedir
    assert [p.nome_da_parada for p in resultado.dias[0].paradas] == ["Atração 1", "Atração 2", "Atração 4"]
    assert "1 atividade(s) sugeridas pela IA foram retiradas" in resultado.avisos[0]
    janelas = sorted((p.hora_de_inicio, p.hora_de_fim) for p in memoria.paradas)
    assert all(a[1] <= b[0] for a, b in zip(janelas, janelas[1:]))  # sem sobreposição gravada


def test_parada_na_cidade_errada_do_dia_em_viagem_de_dois_destinos_e_retirada():
    rio, paulo = _destinos_do_questionario()
    contexto = _contexto().model_copy(
        update={
            "viagem": _contexto().viagem.model_copy(
                update={"quantidade_de_dias": 7, "quantidade_de_viajantes": 1, "local_de_partida": "Niterói"}
            ),
            "destinos": [rio, paulo],
        }
    )
    saida = _saida_de_sete_dias()
    dia1 = saida.candidato.dias[0]
    # parada do dia 1 (Rio) posta em São Paulo: cidade permitida pela viagem, mas não pelo destino do dia
    dia1.paradas[0].cidade = "São Paulo"
    dia1.paradas[0].nome_da_parada = "MASP"

    sanada, descartes = sanear_candidato(contexto, saida)

    assert [(d.motivo, d.numero_do_dia, d.cidade_alvo) for d in descartes] == [("permanencia", 1, "Rio de Janeiro")]
    assert len(sanada.candidato.dias[0].paradas) == 1
