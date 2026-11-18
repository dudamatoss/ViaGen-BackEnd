"""Alteração do assistente com tipo e conteúdo da parada (Tarefa 9). Só fakes: sem rede e sem banco."""

import asyncio
import uuid
from dataclasses import replace
from datetime import date, time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.esquemas.alteracao import OperacaoPlanejada
from app.repositorios.parada import ParadaRepository
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar
from app.servicos.estado_do_roteiro import estado_do_roteiro
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao, _alvos

_PROPOSTA = uuid.uuid4()
_DIA1 = uuid.uuid4()
_DIA2 = uuid.uuid4()
_CONTEUDO = {
    "tipo_da_parada": "restaurante",
    "atividade_principal": "Almoçar a cozinha capixaba",
    "descricao": "Casa tradicional com moquecas.",
    "destaques": ["Moqueca", "Torta capixaba"],
    "dicas": ["Chegue antes do meio-dia."],
}


def _parada(ordem=1, nome="Restaurante Antigo", dia=_DIA1, inicio=time(12), fim=time(13), **conteudo) -> ParadaAlvo:
    return ParadaAlvo(
        id=uuid.uuid4(),
        id_do_dia=dia,
        ordem_no_dia=ordem,
        nome_da_parada=nome,
        cidade="Vitória",
        pais="Brasil",
        id_lugar=uuid.uuid4(),
        hora_de_inicio=inicio,
        hora_de_fim=fim,
        comentario="Estimativa de planejamento. Almoço.",
        **conteudo,
    )


def _dias(*paradas, extra=None) -> list[DiaAlvo]:
    dia1 = DiaAlvo(id=_DIA1, numero_do_dia=1, data_dia=date(2026, 12, 1), paradas=list(paradas))
    dia2 = DiaAlvo(id=_DIA2, numero_do_dia=2, data_dia=date(2026, 12, 2), paradas=list(extra or []))
    return [dia1, dia2]


def _operacao(tipo, **campos) -> OperacaoPlanejada:
    base = {
        "referencia": f"{tipo}:1:1",
        "tipo": tipo,
        "entidade": "parada",
        "explicacao": "teste",
        "valida": True,
    }
    base.update(campos)
    return OperacaoPlanejada(**base)


# --- substituir ----------------------------------------------------------------------------------


def test_substituir_limpa_o_conteudo_do_local_antigo_e_a_lista_original_nao_muda():
    parada = _parada(**_CONTEUDO)
    dias = _dias(parada)
    operacao = _operacao(
        "substituir_lugar",
        id_do_dia=_DIA1,
        id_da_parada=parada.id,
        nome_novo="Restaurante Novo",
        cidade="Vitória",
        pais="Brasil",
        id_do_lugar=None,
    )

    efeito = aplicar(operacao, dias)

    trocada = efeito.dias[0].paradas[0]
    assert trocada.nome_da_parada == "Restaurante Novo"
    assert trocada.id_lugar is None
    # Nada do restaurante antigo pode ficar no card do novo (F15): texto e comentário saem. O TIPO é
    # herdado (M5): o novo local ainda precisa ser classificado como restaurante pelo Google.
    assert trocada.tipo_da_parada == "restaurante"
    assert (trocada.atividade_principal, trocada.descricao) == (None, None)
    assert trocada.destaques is None and trocada.dicas is None and trocada.comentario is None
    # horário e ordem ficam
    assert (trocada.hora_de_inicio, trocada.ordem_no_dia) == (time(12), 1)
    # `aplicar` não muda o que recebeu
    assert dias[0].paradas[0].nome_da_parada == "Restaurante Antigo"
    assert dias[0].paradas[0].descricao == "Casa tradicional com moquecas."


# --- mover / transferir / horários preservam ------------------------------------------------------


def test_transferir_entre_dias_leva_o_conteudo_junto():
    parada = _parada(**_CONTEUDO)
    operacao = _operacao(
        "transferir_entre_dias",
        id_do_dia=_DIA1,
        id_da_parada=parada.id,
        numero_do_dia_destino=2,
        ordem_no_dia_destino=1,
    )

    efeito = aplicar(operacao, _dias(parada))

    movida = efeito.dias[1].paradas[0]
    assert movida.id == parada.id and movida.id_do_dia == _DIA2
    assert movida.tipo_da_parada == "restaurante"
    assert movida.descricao == "Casa tradicional com moquecas."
    assert movida.destaques == ["Moqueca", "Torta capixaba"]
    assert movida.dicas == ["Chegue antes do meio-dia."]
    assert movida.comentario == "Estimativa de planejamento. Almoço."


def test_alterar_horarios_e_remover_outra_mantem_o_conteudo_da_que_fica():
    ficou = _parada(ordem=1, nome="Museu", inicio=time(9), fim=time(10), **_CONTEUDO)
    sai = _parada(ordem=2, nome="Praça", inicio=time(15), fim=time(16))
    efeito = aplicar(_operacao("remover_atividade", id_do_dia=_DIA1, id_da_parada=sai.id), _dias(ficou, sai))

    restante = efeito.dias[0].paradas[0]
    assert restante.nome_da_parada == "Museu" and restante.atividade_principal == "Almoçar a cozinha capixaba"


def test_parada_adicionada_pelo_assistente_nasce_sem_tipo_e_sem_conteudo():
    existente = _parada(nome="Museu", inicio=time(9), fim=time(10))
    operacao = _operacao(
        "adicionar_parada",
        id_do_dia=_DIA1,
        nome_da_parada="Mirante Novo",
        cidade="Vitória",
        pais="Brasil",
        ordem_no_dia=2,
        hora_de_inicio=time(15),
        hora_de_fim=time(16),
    )

    nova = next(p for p in aplicar(operacao, _dias(existente)).dias[0].paradas if p.nome_da_parada == "Mirante Novo")

    assert (nova.tipo_da_parada, nova.atividade_principal, nova.descricao, nova.destaques, nova.dicas) == (
        None,
        None,
        None,
        None,
        None,
    )


# --- snapshot a partir do ORM e gravação de volta --------------------------------------------------


def _orm(**campos):
    base = dict(
        id=uuid.uuid4(),
        id_do_dia=_DIA1,
        ordem_no_dia=1,
        nome_da_parada="Museu",
        cidade="Vitória",
        pais="Brasil",
        id_lugar=None,
        hora_de_inicio=time(9),
        hora_de_fim=time(10),
        horario_visita="ainda_nao_verificado",
        comentario="Estimativa de planejamento. Manhã.",
        tipo_da_parada=None,
        atividade_principal=None,
        descricao=None,
        destaques=None,
        dicas=None,
    )
    base.update(campos)
    return SimpleNamespace(**base)


def test_snapshot_copia_os_campos_novos_do_orm():
    orm = _orm(**_CONTEUDO)
    dia = SimpleNamespace(id=_DIA1, numero_do_dia=1, data_dia=date(2026, 12, 1))

    alvo = _alvos([dia], [orm])[0].paradas[0]

    assert (alvo.tipo_da_parada, alvo.atividade_principal, alvo.descricao) == (
        "restaurante",
        "Almoçar a cozinha capixaba",
        "Casa tradicional com moquecas.",
    )
    assert alvo.destaques == ["Moqueca", "Torta capixaba"] and alvo.dicas == ["Chegue antes do meio-dia."]


def test_sincronizar_grava_de_volta_o_conteudo_ao_mover_e_ao_substituir(monkeypatch):
    monkeypatch.setattr(ParadaRepository, "adicionar", AsyncMock())
    monkeypatch.setattr(ParadaRepository, "excluir", AsyncMock())
    movida_orm = _orm(**_CONTEUDO)
    trocada_orm = _orm(nome_da_parada="Outro", ordem_no_dia=2, hora_de_inicio=time(15), hora_de_fim=time(16), **_CONTEUDO)
    movida = _parada(**_CONTEUDO)
    movida.id = movida_orm.id
    movida.ordem_no_dia = 3
    trocada = _parada(nome="Restaurante Novo", ordem=2, inicio=time(15), fim=time(16))
    trocada.id = trocada_orm.id
    trocada.id_lugar = None
    trocada.comentario = None  # o que `_substituir` deixa
    efeito = SimpleNamespace(dias=_dias(movida, trocada), afetados=[_DIA1])
    sessao = AsyncMock()

    asyncio.run(ExecucaoDeAlteracao(None, None)._sincronizar(sessao, [movida_orm, trocada_orm], efeito))

    # a movida conserva o conteúdo; a trocada perde o do local antigo (e o comentário)
    assert movida_orm.descricao == "Casa tradicional com moquecas." and movida_orm.tipo_da_parada == "restaurante"
    assert movida_orm.ordem_no_dia == 3
    assert trocada_orm.nome_da_parada == "Restaurante Novo"
    assert (trocada_orm.atividade_principal, trocada_orm.descricao) == (None, None)
    assert trocada_orm.destaques is None and trocada_orm.dicas is None and trocada_orm.comentario is None


# --- resumo do roteiro (plano velho) ---------------------------------------------------------------


def test_resumo_nao_muda_para_parada_sem_os_campos_novos():
    # Confirmações pendentes criadas antes da migration continuam válidas.
    antigo = _parada()
    sem_campos = SimpleNamespace(
        id=antigo.id,
        id_do_dia=antigo.id_do_dia,
        ordem_no_dia=antigo.ordem_no_dia,
        nome_da_parada=antigo.nome_da_parada,
        cidade=antigo.cidade,
        pais=antigo.pais,
        id_lugar=antigo.id_lugar,
        hora_de_inicio=antigo.hora_de_inicio,
        hora_de_fim=antigo.hora_de_fim,
        comentario=antigo.comentario,
    )
    dia_antigo = SimpleNamespace(id=_DIA1, numero_do_dia=1, data_dia=date(2026, 12, 1), paradas=[sem_campos])

    assert estado_do_roteiro(_PROPOSTA, [dia_antigo]) == estado_do_roteiro(_PROPOSTA, _dias(antigo)[:1])


def test_resumo_muda_quando_o_conteudo_muda():
    com = _parada(**_CONTEUDO)  # mesmo id nas três: só o conteúdo difere
    base = estado_do_roteiro(_PROPOSTA, _dias(com)[:1])

    assert estado_do_roteiro(_PROPOSTA, _dias(com)[:1]) == base
    assert estado_do_roteiro(_PROPOSTA, _dias(replace(com, descricao="Texto diferente."))[:1]) != base
    assert estado_do_roteiro(_PROPOSTA, _dias(replace(com, destaques=["Outro"]))[:1]) != base
    assert estado_do_roteiro(_PROPOSTA, _dias(replace(com, tipo_da_parada=None))[:1]) != base
