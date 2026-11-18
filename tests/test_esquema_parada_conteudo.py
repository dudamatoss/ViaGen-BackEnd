"""Contrato de tipo e conteúdo da parada (Tarefa 9). Sem banco e sem rede."""

import uuid

import pytest
from pydantic import ValidationError

from app.esquemas.geracao_roteiro import ParadaGerada
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida


def _cadastro(**extra) -> CadastroDeParada:
    return CadastroDeParada(ordem_no_dia=1, nome_da_parada="Museu", cidade="Paris", pais="França", **extra)


def test_campos_novos_sao_opcionais_e_a_parada_antiga_continua_valida():
    antiga = _cadastro()

    assert antiga.tipo_da_parada is None
    assert antiga.atividade_principal is None
    assert antiga.descricao is None
    assert antiga.destaques is None
    assert antiga.dicas is None


@pytest.mark.parametrize("tipo", ["atracao", "restaurante", "hospedagem", "deslocamento", "chegada", "livre"])
def test_tipos_aceitos(tipo):
    assert _cadastro(tipo_da_parada=tipo).tipo_da_parada == tipo


def test_tipo_fora_da_lista_e_recusado():
    with pytest.raises(ValidationError):
        _cadastro(tipo_da_parada="museu")


def test_limites_de_tamanho_da_api():
    assert _cadastro(atividade_principal="a" * 200, descricao="d" * 2000).descricao is not None
    with pytest.raises(ValidationError):
        _cadastro(atividade_principal="a" * 201)
    with pytest.raises(ValidationError):
        _cadastro(descricao="d" * 2001)
    assert len(_cadastro(destaques=["x"] * 8).destaques) == 8
    with pytest.raises(ValidationError):
        _cadastro(destaques=["x"] * 9)
    assert len(_cadastro(dicas=["x"] * 6).dicas) == 6
    with pytest.raises(ValidationError):
        _cadastro(dicas=["x"] * 7)
    with pytest.raises(ValidationError):
        _cadastro(destaques=["x" * 201])
    with pytest.raises(ValidationError):
        _cadastro(dicas=[""])


def test_atualizacao_ausente_conserva_e_nulo_apaga():
    assert AtualizacaoDeParada().campos_informados() == {}
    assert AtualizacaoDeParada(destaques=None).campos_informados() == {"destaques": None}
    assert AtualizacaoDeParada(atividade_principal="  ").campos_informados() == {"atividade_principal": None}


def test_saida_e_geracao_aceitam_parada_sem_os_campos_novos():
    base = {
        "id": uuid.uuid4(),
        "id_do_dia": uuid.uuid4(),
        "ordem_no_dia": 1,
        "id_lugar": None,
        "nome_da_parada": "Museu",
        "cidade": "Paris",
        "pais": "França",
        "hora_de_inicio": None,
        "hora_de_fim": None,
        "horario_visita": "ainda_nao_verificado",
        "comentario": None,
    }
    for classe in (ParadaSaida, ParadaGerada):
        saida = classe(**base)
        assert saida.para_json()["tipo_da_parada"] is None
        assert saida.para_json()["destaques"] is None
