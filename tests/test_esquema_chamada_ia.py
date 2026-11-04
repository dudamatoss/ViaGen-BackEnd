import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.chamada_ia import AtualizacaoDeChamadaIA, CadastroDeChamadaIA, ChamadaIASaida

_CHAMADA = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_GERACAO = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_FIM = datetime(2026, 11, 3, 19, 1, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def _minimo() -> dict[str, object]:
    return {
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "gpt-6-luna",
        "motivo": "gerar_roteiro",
        "resultado": "concluida",
        "data_inicio": "2026-11-03T19:00:00Z",
    }


def test_papeis_e_campos():
    assert issubclass(CadastroDeChamadaIA, EsquemaCadastro)
    assert issubclass(AtualizacaoDeChamadaIA, EsquemaAtualizacao)
    assert issubclass(ChamadaIASaida, EsquemaSaida)
    assert "id_geracao" not in CadastroDeChamadaIA.model_fields
    assert "id_geracao" not in AtualizacaoDeChamadaIA.model_fields
    assert set(AtualizacaoDeChamadaIA.model_fields) == {
        "resultado",
        "texto_enviado_para_ia",
        "texto_reusado",
        "texto_resposta",
        "custo_dolar",
        "codigo_erro",
        "data_fim",
    }
    assert set(ChamadaIASaida.model_fields) == {
        "id",
        "id_geracao",
        "ordem_da_chamada",
        "fornecedor",
        "modelo",
        "esforco",
        "modo_de_raciocinio",
        "motivo",
        "resultado",
        "texto_enviado_para_ia",
        "texto_reusado",
        "texto_resposta",
        "custo_dolar",
        "codigo_erro",
        "data_inicio",
        "data_fim",
    }


def test_cadastro_aceita_contagens_custo_e_codigos():
    chamada = CadastroDeChamadaIA.model_validate(
        {
            **_minimo(),
            "motivo": "  extrair_dados  ",
            "resultado": " recusada ",
            "esforco": "  ",
            "modo_de_raciocinio": "  baixo  ",
            "ordem_da_chamada": "1",
            "texto_enviado_para_ia": "12",
            "texto_reusado": 0,
            "texto_resposta": 8,
            "custo_dolar": "0.001200",
            "codigo_erro": "  tempo_esgotado  ",
            "data_fim": "2026-11-03T19:01:00Z",
        }
    )
    assert chamada.motivo == "extrair_dados"
    assert chamada.resultado == "recusada"
    assert chamada.esforco is None
    assert chamada.modo_de_raciocinio == "baixo"
    assert chamada.ordem_da_chamada == 1
    assert chamada.texto_enviado_para_ia == 12
    assert chamada.texto_reusado == 0
    assert chamada.custo_dolar == Decimal("0.001200")
    assert chamada.codigo_erro == "tempo_esgotado"
    assert chamada.data_inicio == _INSTANTE
    assert chamada.data_fim == _FIM

    teto = CadastroDeChamadaIA(
        ordem_da_chamada=1,
        fornecedor="openai",
        modelo="a" * 10000,
        motivo="corrigir_roteiro",
        resultado="concluida",
        custo_dolar=Decimal("999999.999999"),
        data_inicio=_INSTANTE,
    )
    assert teto.modelo == "a" * 10000
    assert teto.custo_dolar == Decimal("999999.999999")
    assert teto.texto_enviado_para_ia is None


def test_rejeita_consumo_codigos_e_a_geracao_no_cadastro():
    with pytest.raises(ValidationError) as falta:
        CadastroDeChamadaIA.model_validate({k: v for k, v in _minimo().items() if k != "data_inicio"})
    assert _tipo(falta.value) == "missing"

    with pytest.raises(ValidationError) as ordem:
        CadastroDeChamadaIA.model_validate({**_minimo(), "ordem_da_chamada": 0})
    assert _tipo(ordem.value) == "greater_than"

    with pytest.raises(ValidationError) as fracao:
        CadastroDeChamadaIA.model_validate({**_minimo(), "texto_resposta": 1.5})
    assert _tipo(fracao.value) == "int_type"

    with pytest.raises(ValidationError) as logico:
        CadastroDeChamadaIA.model_validate({**_minimo(), "texto_enviado_para_ia": True})
    assert _tipo(logico.value) == "int_type"

    with pytest.raises(ValidationError) as negativa:
        CadastroDeChamadaIA.model_validate({**_minimo(), "texto_reusado": -1})
    assert _tipo(negativa.value) == "greater_than_equal"

    with pytest.raises(ValidationError) as custo:
        CadastroDeChamadaIA.model_validate({**_minimo(), "custo_dolar": 1.5})
    assert _tipo(custo.value) == "decimal_type"

    with pytest.raises(ValidationError) as escala:
        CadastroDeChamadaIA.model_validate({**_minimo(), "custo_dolar": "0.0000001"})
    assert _tipo(escala.value) == "decimal_max_places"

    with pytest.raises(ValidationError) as digitos:
        CadastroDeChamadaIA.model_validate({**_minimo(), "custo_dolar": "1000000"})
    assert _tipo(digitos.value) == "decimal_whole_digits"

    with pytest.raises(ValidationError) as motivo:
        CadastroDeChamadaIA.model_validate({**_minimo(), "motivo": "escrever"})
    assert _tipo(motivo.value) == "literal_error"

    with pytest.raises(ValidationError) as resultado:
        CadastroDeChamadaIA.model_validate({**_minimo(), "resultado": "pendente"})
    assert _tipo(resultado.value) == "literal_error"

    with pytest.raises(ValidationError) as branco:
        CadastroDeChamadaIA.model_validate({**_minimo(), "fornecedor": "   "})
    assert _tipo(branco.value) == "string_too_short"

    with pytest.raises(ValidationError) as ingenuo:
        CadastroDeChamadaIA.model_validate({**_minimo(), "data_inicio": "2026-11-03T19:00:00"})
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as geracao:
        CadastroDeChamadaIA.model_validate(
            {
                **_minimo(),
                "id_geracao": str(_GERACAO),
                "prompt": "texto enviado ao modelo",
                "resposta": "roteiro integral",
            }
        )
    assert _tipo(geracao.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_recusa_a_geracao():
    vazio = AtualizacaoDeChamadaIA()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("resultado") is False
    assert vazio.resultado is None

    consumo = AtualizacaoDeChamadaIA.model_validate(
        {
            "resultado": "  falhou  ",
            "texto_enviado_para_ia": "30",
            "custo_dolar": "0.020000",
            "codigo_erro": " roteiro_recusado ",
            "data_fim": "2026-11-03T19:01:00Z",
        }
    )
    assert consumo.campos_informados()["resultado"] == "falhou"
    assert consumo.campos_informados()["custo_dolar"] == Decimal("0.020000")
    assert consumo.codigo_erro == "roteiro_recusado"
    assert consumo.data_fim == _FIM
    assert consumo.foi_informado("texto_reusado") is False

    apaga = AtualizacaoDeChamadaIA.model_validate(
        {
            "texto_enviado_para_ia": None,
            "texto_reusado": None,
            "texto_resposta": None,
            "custo_dolar": None,
            "codigo_erro": None,
            "data_fim": None,
        }
    )
    assert apaga.campos_informados()["custo_dolar"] is None
    assert apaga.codigo_erro is None

    assert AtualizacaoDeChamadaIA(codigo_erro="a" * 64).codigo_erro == "a" * 64

    with pytest.raises(ValidationError) as resultado:
        AtualizacaoDeChamadaIA.model_validate({"resultado": None})
    assert _tipo(resultado.value) == "literal_error"

    with pytest.raises(ValidationError) as longo:
        AtualizacaoDeChamadaIA(codigo_erro="a" * 65)
    assert _tipo(longo.value) == "literal_error"

    with pytest.raises(ValidationError) as frase:
        AtualizacaoDeChamadaIA(codigo_erro="a pessoa escreveu isso")
    assert _tipo(frase.value) == "literal_error"

    with pytest.raises(ValidationError) as vinculo:
        AtualizacaoDeChamadaIA.model_validate(
            {
                "resultado": "concluida",
                "id_geracao": str(_GERACAO),
                "fornecedor": "outro",
                "ordem_da_chamada": 2,
                "data_inicio": "2026-11-03T19:00:00Z",
                "modelo": "outro",
            }
        )
    assert _tipo(vinculo.value) == "extra_forbidden"


def test_saida_serializa_geracao_custo_e_instantes():
    saida = ChamadaIASaida(
        id=_CHAMADA,
        id_geracao=_GERACAO,
        ordem_da_chamada=1,
        fornecedor="openai",
        modelo="gpt-6-luna",
        esforco=None,
        modo_de_raciocinio=None,
        motivo="gerar_roteiro",
        resultado="concluida",
        texto_enviado_para_ia=12,
        texto_reusado=0,
        texto_resposta=8,
        custo_dolar=Decimal("0.001200"),
        codigo_erro=None,
        data_inicio=_INSTANTE,
        data_fim=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_geracao": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "gpt-6-luna",
        "esforco": None,
        "modo_de_raciocinio": None,
        "motivo": "gerar_roteiro",
        "resultado": "concluida",
        "texto_enviado_para_ia": 12,
        "texto_reusado": 0,
        "texto_resposta": 8,
        "custo_dolar": "0.001200",
        "codigo_erro": None,
        "data_inicio": "2026-11-03T19:00:00Z",
        "data_fim": None,
    }

    with pytest.raises(ValidationError) as flutuante:
        ChamadaIASaida(**{**saida.model_dump(), "custo_dolar": 0.1})
    assert _tipo(flutuante.value) == "decimal_type"

    with pytest.raises(ValidationError) as aninhada:
        ChamadaIASaida.model_validate({**saida.para_json(), "geracao": {}, "avisos": [], "prompt": "texto"})
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco():
    texto = Path("app/esquemas/chamada_ia.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
