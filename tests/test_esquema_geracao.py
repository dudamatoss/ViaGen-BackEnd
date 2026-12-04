import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.geracao import AtualizacaoDeGeracao, CadastroDeGeracao, GeracaoSaida

_GERACAO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_MENSAGEM = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_PROPOSTA = uuid.UUID("9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_papeis_e_campos():
    assert issubclass(CadastroDeGeracao, EsquemaCadastro)
    assert issubclass(AtualizacaoDeGeracao, EsquemaAtualizacao)
    assert issubclass(GeracaoSaida, EsquemaSaida)
    assert set(CadastroDeGeracao.model_fields) == {
        "origem",
        "id_mensagem",
        "id_proposta_gerada",
    }
    assert set(AtualizacaoDeGeracao.model_fields) == {
        "status_geracao",
        "id_mensagem",
        "id_proposta_gerada",
        "codigo_erro",
        "data_inicio",
        "data_fim",
    }
    assert set(GeracaoSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "origem",
        "id_mensagem",
        "status_geracao",
        "id_proposta_gerada",
        "codigo_erro",
        "data_pedido",
        "data_inicio",
        "data_fim",
        "completa",
        "pendencias",
        "total_de_locais",
        "locais_confirmados",
        "obrigatorios",
        "conflitos",
    }


def test_cadastro_aceita_origem_e_vinculos_opcionais():
    so_origem = CadastroDeGeracao(origem="  planejamento_inicial  ")
    assert so_origem.origem == "planejamento_inicial"
    assert so_origem.id_mensagem is None
    assert so_origem.id_proposta_gerada is None
    assert "id_proposta_gerada" not in so_origem.model_fields_set

    completo = CadastroDeGeracao.model_validate(
        {
            "origem": "ajuste_do_assistente",
            "id_mensagem": str(_MENSAGEM),
            "id_proposta_gerada": str(_PROPOSTA),
        }
    )
    assert completo.origem == "ajuste_do_assistente"
    assert completo.id_mensagem == _MENSAGEM
    assert completo.id_proposta_gerada == _PROPOSTA

    sem_proposta = CadastroDeGeracao.model_validate(
        {
            "origem": "planejamento_inicial",
            "id_mensagem": None,
            "id_proposta_gerada": None,
        }
    )
    assert sem_proposta.id_proposta_gerada is None
    assert "id_proposta_gerada" in sem_proposta.model_fields_set


def test_rejeita_origem_status_no_cadastro_e_dados_de_chamada():
    with pytest.raises(ValidationError) as falta:
        CadastroDeGeracao.model_validate({})
    assert _tipo(falta.value) == "missing"

    with pytest.raises(ValidationError) as origem:
        CadastroDeGeracao(origem="inicial")
    assert _tipo(origem.value) == "literal_error"

    with pytest.raises(ValidationError) as numero:
        CadastroDeGeracao.model_validate({"origem": 1})
    assert _tipo(numero.value) == "literal_error"

    with pytest.raises(ValidationError) as proposta:
        CadastroDeGeracao.model_validate(
            {"origem": "planejamento_inicial", "id_proposta_gerada": "nao-e-uuid"}
        )
    assert _tipo(proposta.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as mensagem:
        CadastroDeGeracao.model_validate(
            {"origem": "planejamento_inicial", "id_mensagem": 1}
        )
    assert _tipo(mensagem.value) == "uuid_type"

    with pytest.raises(ValidationError) as protegido:
        CadastroDeGeracao.model_validate(
            {
                "origem": "planejamento_inicial",
                "id_da_viagem": str(_VIAGEM),
                "status_geracao": "pendente",
                "codigo_erro": "tempo_esgotado",
                "texto_enviado": "prompt",
                "historico": [],
            }
        )
    assert _tipo(protegido.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_recusa_a_viagem():
    vazio = AtualizacaoDeGeracao()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("status_geracao") is False
    assert vazio.status_geracao is None

    andamento = AtualizacaoDeGeracao.model_validate(
        {
            "status_geracao": "  em_andamento  ",
            "codigo_erro": "  tempo_esgotado  ",
            "data_inicio": "2026-11-03T19:00:00Z",
        }
    )
    assert andamento.campos_informados() == {
        "status_geracao": "em_andamento",
        "codigo_erro": "tempo_esgotado",
        "data_inicio": _INSTANTE,
    }
    assert andamento.foi_informado("id_proposta_gerada") is False
    assert andamento.id_proposta_gerada is None

    apaga = AtualizacaoDeGeracao.model_validate(
        {"id_mensagem": None, "id_proposta_gerada": None, "codigo_erro": None, "data_fim": None}
    )
    assert apaga.campos_informados() == {
        "id_mensagem": None,
        "id_proposta_gerada": None,
        "codigo_erro": None,
        "data_fim": None,
    }

    codigo = "a" * 64
    assert AtualizacaoDeGeracao(status_geracao="falhou", codigo_erro=codigo).codigo_erro == codigo

    with pytest.raises(ValidationError) as status:
        AtualizacaoDeGeracao(status_geracao="concluída")
    assert _tipo(status.value) == "literal_error"

    with pytest.raises(ValidationError) as nulo:
        AtualizacaoDeGeracao.model_validate({"status_geracao": None})
    assert _tipo(nulo.value) == "literal_error"

    with pytest.raises(ValidationError) as longo:
        AtualizacaoDeGeracao(codigo_erro="a" * 65)
    assert _tipo(longo.value) == "literal_error"

    with pytest.raises(ValidationError) as frase:
        AtualizacaoDeGeracao(codigo_erro="a pessoa escreveu isso")
    assert _tipo(frase.value) == "literal_error"

    with pytest.raises(ValidationError) as ingenuo:
        AtualizacaoDeGeracao(data_inicio=datetime(2026, 11, 3, 19, 0))
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as viagem:
        AtualizacaoDeGeracao.model_validate(
            {
                "status_geracao": "concluida",
                "id_da_viagem": str(_VIAGEM),
                "origem": "planejamento_inicial",
                "data_pedido": "2026-11-03T19:00:00Z",
            }
        )
    assert _tipo(viagem.value) == "extra_forbidden"


def test_saida_serializa_viagem_proposta_e_instantes():
    saida = GeracaoSaida(
        id=_GERACAO,
        id_da_viagem=_VIAGEM,
        origem="ajuste_do_assistente",
        id_mensagem=_MENSAGEM,
        status_geracao="concluida",
        id_proposta_gerada=_PROPOSTA,
        codigo_erro=None,
        data_pedido=_INSTANTE,
        data_inicio=_INSTANTE,
        data_fim=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "origem": "ajuste_do_assistente",
        "id_mensagem": "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d",
        "status_geracao": "concluida",
        "id_proposta_gerada": "9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e",
        "codigo_erro": None,
        "data_pedido": "2026-11-03T19:00:00Z",
        "data_inicio": "2026-11-03T19:00:00Z",
        "data_fim": None,
        "completa": None,
        "pendencias": [],
        "total_de_locais": None,
        "locais_confirmados": None,
        "obrigatorios": [],
        "conflitos": [],
    }

    with pytest.raises(ValidationError) as aninhada:
        GeracaoSaida.model_validate(
            {**saida.para_json(), "proposta": {}, "mensagem": {}, "chamadas": [], "prompt": "texto"}
        )
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco():
    texto = Path("app/esquemas/geracao.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
