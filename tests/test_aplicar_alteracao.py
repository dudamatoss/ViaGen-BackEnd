"""Aplicação em memória das operações do assistente. Não abre banco nem mapa."""

import uuid
from datetime import date, time

import pytest

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.servicos.aplicar_alteracao import (
    MENSAGEM_DIA,
    MENSAGEM_HORARIO,
    MENSAGEM_ORDEM,
    MENSAGEM_PARADA,
    DiaAlvo,
    ParadaAlvo,
    aplicar,
)

_DIA = uuid.UUID("11111111-1111-1111-1111-111111111111")
_OUTRO = uuid.UUID("22222222-2222-2222-2222-222222222222")
_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
_C = uuid.UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")


def _parada(identificador, ordem, nome, inicio=time(9, 0), fim=time(10, 0), dia=_DIA):
    return ParadaAlvo(
        id=identificador,
        id_do_dia=dia,
        ordem_no_dia=ordem,
        nome_da_parada=nome,
        cidade="Rio de Janeiro",
        pais="Brasil",
        id_lugar=None,
        hora_de_inicio=inicio,
        hora_de_fim=fim,
    )


def _dias():
    return [
        DiaAlvo(
            id=_DIA,
            numero_do_dia=1,
            data_dia=date(2026, 11, 16),
            paradas=[
                _parada(_A, 1, "Pão de Açúcar", time(9, 0), time(11, 0)),
                _parada(_B, 2, "Centro Histórico", time(12, 0), time(14, 0)),
                _parada(_C, 3, "Mirante", time(15, 0), time(16, 0)),
            ],
        ),
        DiaAlvo(
            id=_OUTRO,
            numero_do_dia=2,
            data_dia=date(2026, 11, 17),
            paradas=[_parada(uuid.uuid4(), 1, "Praia", dia=_OUTRO)],
        ),
    ]


def _operacao(**campos) -> OperacaoPlanejada:
    base = {
        "referencia": "teste",
        "tipo": "remover_atividade",
        "entidade": "parada",
        "explicacao": "Aplicar.",
        "valida": True,
        "id_do_dia": _DIA,
    }
    base.update(campos)
    return OperacaoPlanejada(**base)


def test_adiciona_uma_parada_sem_apagar_as_existentes():
    efeito = aplicar(
        _operacao(
            tipo="adicionar_parada",
            ordem_no_dia=4,
            nome_da_parada="Jardim",
            cidade="Rio de Janeiro",
            pais="Brasil",
            hora_de_inicio=time(17, 0),
            hora_de_fim=time(18, 0),
        ),
        _dias(),
    )

    nomes = [parada.nome_da_parada for parada in efeito.dias[0].paradas]
    assert nomes == ["Pão de Açúcar", "Centro Histórico", "Mirante", "Jardim"]
    assert efeito.retirar_trajetos is True
    assert len(_dias()[0].paradas) == 3


def test_remove_e_preserva_as_outras_na_ordem():
    efeito = aplicar(_operacao(tipo="remover_atividade", id_da_parada=_B), _dias())

    nomes = [parada.nome_da_parada for parada in efeito.dias[0].paradas]
    assert nomes == ["Pão de Açúcar", "Mirante"]
    assert [parada.ordem_no_dia for parada in efeito.dias[0].paradas] == [1, 2]
    assert efeito.dias[1].paradas[0].nome_da_parada == "Praia"


def test_substituicao_ambigua_nao_entra_aqui_e_parada_ausente_recusa():
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar(_operacao(tipo="remover_atividade", id_da_parada=uuid.uuid4()), _dias())

    assert str(erro.value) == MENSAGEM_PARADA


def test_substitui_o_lugar_e_solta_coordenada_quando_nao_ha_catalogo():
    efeito = aplicar(
        _operacao(
            tipo="substituir_lugar",
            id_da_parada=_A,
            nome_novo="Parque",
            cidade="Rio de Janeiro",
            pais="Brasil",
            id_do_lugar=None,
        ),
        _dias(),
    )

    parada = efeito.dias[0].paradas[0]
    assert parada.nome_da_parada == "Parque"
    assert parada.id_lugar is None
    assert parada.id == _A


def test_altera_horario_sem_pedir_novo_deslocamento():
    efeito = aplicar(
        _operacao(
            tipo="alterar_horarios",
            id_da_parada=_A,
            hora_de_inicio=time(8, 0),
            hora_de_fim=time(9, 0),
        ),
        _dias(),
    )

    assert efeito.dias[0].paradas[0].hora_de_inicio == time(8, 0)
    assert efeito.retirar_trajetos is False


def test_horario_sobreposto_nao_grava():
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar(
            _operacao(
                tipo="alterar_horarios",
                id_da_parada=_A,
                hora_de_inicio=time(12, 30),
                hora_de_fim=time(13, 0),
            ),
            _dias(),
        )

    assert str(erro.value) == MENSAGEM_HORARIO


def test_reorganiza_sem_perder_atividade():
    dias = _dias()
    for parada in dias[0].paradas:
        parada.hora_de_inicio = parada.hora_de_fim = None
    efeito = aplicar(
        _operacao(
            tipo="reorganizar_sequencia",
            entidade="dia",
            nova_ordem=[3, 1, 2],
        ),
        dias,
    )

    ordenadas = sorted(efeito.dias[0].paradas, key=lambda parada: parada.ordem_no_dia)
    assert [parada.nome_da_parada for parada in ordenadas] == [
        "Mirante",
        "Pão de Açúcar",
        "Centro Histórico",
    ]
    assert [parada.ordem_no_dia for parada in ordenadas] == [1, 2, 3]


def test_ordem_incompativel_recusa():
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar(
            _operacao(tipo="reorganizar_sequencia", entidade="dia", nova_ordem=[1, 2]),
            _dias(),
        )

    assert str(erro.value) == MENSAGEM_ORDEM


def test_transfere_para_o_outro_dia_e_nao_mexe_na_cidade():
    efeito = aplicar(
        _operacao(
            tipo="transferir_entre_dias",
            id_da_parada=_C,
            numero_do_dia_destino=2,
            ordem_no_dia_destino=2,
        ),
        _dias(),
    )

    assert [parada.nome_da_parada for parada in efeito.dias[0].paradas] == [
        "Pão de Açúcar",
        "Centro Histórico",
    ]
    assert [parada.nome_da_parada for parada in efeito.dias[1].paradas] == ["Praia", "Mirante"]
    assert efeito.dias[1].paradas[1].cidade == "Rio de Janeiro"
    assert set(efeito.afetados) == {_DIA, _OUTRO}


def test_dia_de_outra_proposta_nao_recebe_a_parada():
    with pytest.raises(ExecucaoRecusada) as erro:
        aplicar(
            _operacao(tipo="remover_atividade", id_do_dia=uuid.uuid4(), id_da_parada=_A),
            _dias(),
        )

    assert str(erro.value) == MENSAGEM_DIA
