import uuid
from datetime import date, timedelta, datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida


_INICIO = date.today() + timedelta(days=30)  # a criação exige de hoje até hoje + 2 anos
_DONO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_LUGAR = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _pedido(**alteracoes: object) -> dict[str, object]:
    dados: dict[str, object] = {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": _INICIO.isoformat(),
        "faixa_de_orcamento": "até 3.000",
    }
    dados.update(alteracoes)
    return dados


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_pedido_valido_e_opcionais():
    pedido = CadastroDeViagem.model_validate(
        {
            **_pedido(),
            "local_de_partida": "  São Paulo  ",
            "id_lugar_partida": str(_LUGAR),
            "atracoes": "  museus  ",
            "observacoes": "",
            "link_da_imagem_de_capa": "   ",
        }
    )

    assert pedido.local_de_partida == "São Paulo"
    assert pedido.id_lugar_partida == _LUGAR
    assert pedido.quantidade_de_dias == 4
    assert pedido.quantidade_de_viajantes == 2
    assert pedido.data_de_inicio == _INICIO
    assert pedido.faixa_de_orcamento == "ate_3000"
    assert pedido.orcamento_por_pessoa is None
    assert pedido.moeda == "BRL"
    assert pedido.atracoes == "museus"
    assert pedido.observacoes is None
    assert pedido.link_da_imagem_de_capa is None
    assert pedido.resumo_do_roteiro is None

    rotulo = CadastroDeViagem(
        local_de_partida="Rio",
        quantidade_de_dias=1,
        quantidade_de_viajantes=1,
        data_de_inicio=_INICIO,
        faixa_de_orcamento="acima de 12.000",
    )
    assert rotulo.faixa_de_orcamento == "acima_12000"
    assert rotulo.moeda == "BRL"


def test_cadastro_exige_os_campos_obrigatorios():
    for campo in (
        "local_de_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
    ):
        dados = _pedido()
        dados.pop(campo)
        with pytest.raises(ValidationError) as erro:
            CadastroDeViagem.model_validate(dados)
        assert _tipo(erro.value) == "missing"
        assert erro.value.errors()[0]["loc"] == (campo,)


def test_rejeita_faixa_moeda_limites_e_tipos():
    with pytest.raises(ValidationError) as faixa:
        CadastroDeViagem.model_validate(_pedido(faixa_de_orcamento="barato"))
    assert _tipo(faixa.value) == "literal_error"

    with pytest.raises(ValidationError) as moeda:
        CadastroDeViagem.model_validate(_pedido(moeda="USD"))
    assert _tipo(moeda.value) == "literal_error"

    with pytest.raises(ValidationError) as dias:
        CadastroDeViagem.model_validate(_pedido(quantidade_de_dias=0))
    assert _tipo(dias.value) == "greater_than"

    with pytest.raises(ValidationError) as pessoas:
        CadastroDeViagem.model_validate(_pedido(quantidade_de_viajantes=True))
    assert _tipo(pessoas.value) == "int_type"

    with pytest.raises(ValidationError) as partida:
        CadastroDeViagem.model_validate(_pedido(local_de_partida="   "))
    assert _tipo(partida.value) == "string_too_short"

    with pytest.raises(ValidationError) as dia:
        CadastroDeViagem.model_validate(_pedido(data_de_inicio=_INICIO.isoformat() + "T10:00:00Z"))
    assert _tipo(dia.value) == "date_from_datetime_inexact"

    texto = "a" * 2000
    assert CadastroDeViagem.model_validate(_pedido(atracoes=texto)).atracoes == texto


def test_dono_e_datas_do_banco_nao_entram_no_corpo():
    with pytest.raises(ValidationError) as erro:
        CadastroDeViagem.model_validate(
            {
                **_pedido(),
                "id": str(_VIAGEM),
                "id_do_usuario": str(_DONO),
                "data_criacao": "2026-11-03T19:00:00Z",
                "data_atualizacao": "2026-11-03T19:00:00Z",
            }
        )
    assert {item["type"] for item in erro.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in erro.value.errors()} == {
        ("id",),
        ("id_do_usuario",),
        ("data_criacao",),
        ("data_atualizacao",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeViagem()
    assert vazio.campos_informados() == {}
    assert vazio.moeda == "BRL"
    assert vazio.foi_informado("local_de_partida") is False
    assert vazio.foi_informado("moeda") is False
    assert vazio.local_de_partida is None

    apaga = AtualizacaoDeViagem.model_validate(
        {
            "id_lugar_partida": None,
            "atracoes": "",
            "observacoes": "  ",
        }
    )
    assert apaga.campos_informados() == {
        "id_lugar_partida": None,
        "atracoes": None,
        "observacoes": None,
    }
    assert apaga.foi_informado("faixa_de_orcamento") is False
    assert apaga.moeda == "BRL"

    troca = AtualizacaoDeViagem.model_validate(
        {"faixa_de_orcamento": "Ainda não defini", "quantidade_de_dias": "3"}
    )
    assert troca.campos_informados() == {
        "faixa_de_orcamento": "nao_definido",
        "quantidade_de_dias": 3,
    }

    with pytest.raises(ValidationError) as partida:
        AtualizacaoDeViagem.model_validate({"local_de_partida": None})
    assert _tipo(partida.value) == "string_type"

    with pytest.raises(ValidationError) as dias:
        AtualizacaoDeViagem.model_validate({"quantidade_de_dias": None})
    assert _tipo(dias.value) == "int_type"

    with pytest.raises(ValidationError) as faixa:
        AtualizacaoDeViagem.model_validate({"faixa_de_orcamento": None})
    assert _tipo(faixa.value) == "literal_error"

    with pytest.raises(ValidationError) as moeda:
        AtualizacaoDeViagem.model_validate({"moeda": None})
    assert _tipo(moeda.value) == "literal_error"

    with pytest.raises(ValidationError) as dono:
        AtualizacaoDeViagem.model_validate({"id_do_usuario": str(_DONO)})
    assert _tipo(dono.value) == "extra_forbidden"


def test_saida_serializa_o_pedido_e_o_dono():
    assert set(ViagemSaida.model_fields) == {
        "id",
        "id_do_usuario",
        "local_de_partida",
        "id_lugar_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
        "orcamento_por_pessoa",
        "moeda",
        "atracoes",
        "observacoes",
        "link_da_imagem_de_capa",
        "resumo_do_roteiro",
        "data_criacao",
        "data_atualizacao",
        "aeroporto_de_chegada",
        "aeroporto_de_saida",
    }

    saida = ViagemSaida(
        id=_VIAGEM,
        id_do_usuario=_DONO,
        local_de_partida="São Paulo",
        id_lugar_partida=None,
        quantidade_de_dias=4,
        quantidade_de_viajantes=2,
        data_de_inicio=_INICIO,
        faixa_de_orcamento="ate_3000",
        orcamento_por_pessoa=None,
        moeda="BRL",
        atracoes="museus",
        observacoes=None,
        link_da_imagem_de_capa=None,
        resumo_do_roteiro=None,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )

    assert saida.para_json() == {
        "id": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "id_do_usuario": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "local_de_partida": "São Paulo",
        "id_lugar_partida": None,
        "quantidade_de_dias": 4,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": _INICIO.isoformat(),
        "faixa_de_orcamento": "ate_3000",
        "orcamento_por_pessoa": None,
        "moeda": "BRL",
        "atracoes": "museus",
        "observacoes": None,
        "link_da_imagem_de_capa": None,
        "resumo_do_roteiro": None,
        "data_criacao": "2026-11-03T19:00:00Z",
        "data_atualizacao": "2026-11-03T19:00:00Z",
        "aeroporto_de_chegada": None,
        "aeroporto_de_saida": None,
    }

    with pytest.raises(ValidationError) as extra:
        ViagemSaida.model_validate({**saida.para_json(), "destinos": []})
    assert _tipo(extra.value) == "extra_forbidden"


def test_faixa_predefinida_nova_nao_recebe_valor_inventado():
    pedido = CadastroDeViagem.model_validate(
        _pedido(faixa_de_orcamento="R$ 2.500 a R$ 5.000 por pessoa")
    )
    assert pedido.faixa_de_orcamento == "de_2500_a_5000"
    assert pedido.orcamento_por_pessoa is None
    assert pedido.moeda == "BRL"

    antiga = CadastroDeViagem.model_validate(_pedido(faixa_de_orcamento="ate_3000"))
    assert antiga.faixa_de_orcamento == "ate_3000"
    assert antiga.orcamento_por_pessoa is None


def test_personalizado_grava_o_valor_por_pessoa_com_duas_casas():
    pedido = CadastroDeViagem.model_validate(
        _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa="1999.9")
    )
    assert pedido.faixa_de_orcamento == "personalizado"
    assert pedido.orcamento_por_pessoa == Decimal("1999.90")

    inteiro = CadastroDeViagem.model_validate(
        _pedido(faixa_de_orcamento="Personalizado", orcamento_por_pessoa=1500)
    )
    assert inteiro.orcamento_por_pessoa == Decimal("1500.00")

    saida = ViagemSaida(
        id=_VIAGEM,
        id_do_usuario=_DONO,
        local_de_partida="São Paulo",
        id_lugar_partida=None,
        quantidade_de_dias=4,
        quantidade_de_viajantes=2,
        data_de_inicio=_INICIO,
        faixa_de_orcamento=pedido.faixa_de_orcamento,
        orcamento_por_pessoa=pedido.orcamento_por_pessoa,
        moeda=pedido.moeda,
        atracoes=None,
        observacoes=None,
        link_da_imagem_de_capa=None,
        resumo_do_roteiro=None,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )
    assert saida.para_json()["faixa_de_orcamento"] == "personalizado"
    assert saida.para_json()["orcamento_por_pessoa"] == "1999.90"
    assert saida.para_json()["moeda"] == "BRL"


def test_rejeita_valor_invalido_zero_negativo_e_faixa_misturada():
    with pytest.raises(ValidationError) as negativo:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa="-1.00")
        )
    assert _tipo(negativo.value) == "greater_than"

    with pytest.raises(ValidationError) as zero:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa="0.00")
        )
    assert _tipo(zero.value) == "greater_than"

    with pytest.raises(ValidationError) as casas:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa="10.999")
        )
    assert _tipo(casas.value) == "decimal_max_places"

    with pytest.raises(ValidationError) as texto:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa="1.500,50")
        )
    assert _tipo(texto.value) == "decimal_parsing"

    with pytest.raises(ValidationError) as flutuante:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="personalizado", orcamento_por_pessoa=10.5)
        )
    assert _tipo(flutuante.value) == "decimal_type"

    with pytest.raises(ValidationError) as ausente:
        CadastroDeViagem.model_validate(_pedido(faixa_de_orcamento="personalizado"))
    assert _tipo(ausente.value) == "missing"

    with pytest.raises(ValidationError) as mistura:
        CadastroDeViagem.model_validate(
            _pedido(faixa_de_orcamento="ate_1000", orcamento_por_pessoa="1000.00")
        )
    assert _tipo(mistura.value) == "value_error"

    with pytest.raises(ValidationError) as so_valor:
        AtualizacaoDeViagem.model_validate({"orcamento_por_pessoa": "80.00"})
    assert _tipo(so_valor.value) == "value_error"

    troca = AtualizacaoDeViagem.model_validate(
        {"faixa_de_orcamento": "personalizado", "orcamento_por_pessoa": "80.10"}
    )
    assert troca.campos_informados()["orcamento_por_pessoa"] == Decimal("80.10")
    assert troca.campos_informados()["faixa_de_orcamento"] == "personalizado"


def test_meio_e_pedagio_sao_obsoletos_aceitos_e_ignorados():
    # Tarefa 9: o cliente antigo ainda os envia. Qualquer valor (inclusive inválido e nulo) é aceito
    # sem 422, nada vira dado do pedido e nada é devolvido.
    for valor in ("carro", "a_pe", "indeciso", "helicoptero", "", None, 7):
        pedido = CadastroDeViagem.model_validate(
            _pedido(meio_de_locomocao=valor, evitar_pedagios=valor)
        )
        assert "meio_de_locomocao" not in pedido.model_dump()
        assert "evitar_pedagios" not in pedido.model_dump()

    omitido = CadastroDeViagem.model_validate(_pedido())
    assert "meio_de_locomocao" not in omitido.model_dump()  # sem acessar o atributo obsoleto (DeprecationWarning)

    antigo = AtualizacaoDeViagem.model_validate(
        {"local_de_partida": "Lisboa", "meio_de_locomocao": "moto", "evitar_pedagios": None}
    )
    assert antigo.campos_informados() == {"local_de_partida": "Lisboa"}
    so_obsoleto = AtualizacaoDeViagem.model_validate({"meio_de_locomocao": None, "evitar_pedagios": True})
    assert so_obsoleto.campos_informados() == {}
