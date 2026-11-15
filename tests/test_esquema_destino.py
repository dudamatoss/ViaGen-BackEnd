import uuid

import pytest
from pydantic import ValidationError

from app.esquemas.destino import (
    AtualizacaoDeDestino,
    CadastroDeDestino,
    DestinoSaida,
    ReordenacaoDeDestinos,
)

_DESTINO = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_VIAGEM = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_LUGAR = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_OUTRO = uuid.UUID("9e2f4f51-1c7d-4031-ad6e-4f5a6b7c8d9e")


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_cadastro_aceita_nome_com_lugar_e_sem_lugar():
    com_lugar = CadastroDeDestino.model_validate(
        {"nome_destino": "  Paris  ", "id_lugar": str(_LUGAR)}
    )
    assert com_lugar.nome_destino == "Paris"
    assert com_lugar.id_lugar == _LUGAR

    sem_lugar = CadastroDeDestino(nome_destino="Paris, Londres")
    assert sem_lugar.nome_destino == "Paris, Londres"
    assert sem_lugar.id_lugar is None

    texto = "a" * 10000
    assert CadastroDeDestino(nome_destino=texto).nome_destino == texto


def test_rejeita_nome_vazio_e_identificadores_protegidos():
    with pytest.raises(ValidationError) as vazio:
        CadastroDeDestino(nome_destino="   ")
    assert _tipo(vazio.value) == "string_too_short"

    with pytest.raises(ValidationError) as lugar:
        CadastroDeDestino.model_validate({"nome_destino": "Paris", "id_lugar": "nao-e-uuid"})
    assert _tipo(lugar.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as protegido:
        CadastroDeDestino.model_validate(
            {
                "nome_destino": "Paris",
                "id": str(_DESTINO),
                "id_da_viagem": str(_VIAGEM),
                "ordem_do_destino": 1,
            }
        )
    assert {item["type"] for item in protegido.value.errors()} == {"extra_forbidden"}
    assert {item["loc"] for item in protegido.value.errors()} == {
        ("id",),
        ("id_da_viagem",),
        ("ordem_do_destino",),
    }


def test_atualizacao_separa_omitido_de_nulo():
    vazio = AtualizacaoDeDestino()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("nome_destino") is False
    assert vazio.foi_informado("id_lugar") is False
    assert vazio.nome_destino is None
    assert vazio.id_lugar is None

    apaga_lugar = AtualizacaoDeDestino.model_validate({"id_lugar": None})
    assert apaga_lugar.campos_informados() == {"id_lugar": None}
    assert apaga_lugar.foi_informado("nome_destino") is False

    troca = AtualizacaoDeDestino.model_validate(
        {"nome_destino": "  Roma  ", "id_lugar": str(_LUGAR)}
    )
    assert troca.campos_informados() == {
        "nome_destino": "Roma",
        "id_lugar": _LUGAR,
    }

    with pytest.raises(ValidationError) as nome:
        AtualizacaoDeDestino.model_validate({"nome_destino": None})
    assert _tipo(nome.value) == "string_type"

    with pytest.raises(ValidationError) as viagem:
        AtualizacaoDeDestino.model_validate(
            {"nome_destino": "Lisboa", "id_da_viagem": str(_VIAGEM)}
        )
    assert _tipo(viagem.value) == "extra_forbidden"

    with pytest.raises(ValidationError) as ordem:
        AtualizacaoDeDestino.model_validate({"ordem_do_destino": 1})
    assert _tipo(ordem.value) == "extra_forbidden"


def test_reordenacao_aceita_identificadores_e_rejeita_texto():
    pedido = ReordenacaoDeDestinos(ids=[_OUTRO, _DESTINO])
    assert pedido.ids == [_OUTRO, _DESTINO]
    assert ReordenacaoDeDestinos(ids=[]).ids == []

    with pytest.raises(ValidationError) as erro:
        ReordenacaoDeDestinos.model_validate({"ids": ["nao-e-uuid"]})
    assert _tipo(erro.value) == "uuid_parsing"


def test_cadastro_antigo_continua_valido_e_o_completo_grava_os_campos():
    antigo = CadastroDeDestino(nome_destino="Paris")
    assert antigo.pais is None
    assert antigo.sigla_do_pais is None
    assert antigo.cidade is None
    assert antigo.id_google_cidade is None
    assert antigo.quantidade_de_dias is None
    assert antigo.id_lugar is None

    completo = CadastroDeDestino.model_validate(
        {
            "nome_destino": "  Roma  ",
            "pais": " Itália ",
            "sigla_do_pais": " it ",
            "cidade": " Roma ",
            "id_google_cidade": " ChIJpermanencia ",
            "quantidade_de_dias": "5",
        }
    )
    assert completo.nome_destino == "Roma"
    assert completo.pais == "Itália"
    assert completo.sigla_do_pais == "IT"
    assert completo.cidade == "Roma"
    assert completo.id_google_cidade == "ChIJpermanencia"
    assert completo.quantidade_de_dias == 5
    assert completo.id_lugar is None


def test_sigla_dias_e_place_id_nao_entram_como_uuid():
    with pytest.raises(ValidationError) as sigla:
        CadastroDeDestino.model_validate({"nome_destino": "Roma", "sigla_do_pais": "ITA"})
    assert _tipo(sigla.value) == "string_pattern_mismatch"

    with pytest.raises(ValidationError) as desconhecida:
        CadastroDeDestino.model_validate({"nome_destino": "Roma", "sigla_do_pais": "XX"})
    assert _tipo(desconhecida.value) == "value_error"

    for invalido in (0, -1, True, 1.5):
        with pytest.raises(ValidationError):
            CadastroDeDestino.model_validate(
                {"nome_destino": "Roma", "quantidade_de_dias": invalido}
            )

    with pytest.raises(ValidationError) as lugar:
        CadastroDeDestino.model_validate(
            {"nome_destino": "Roma", "id_lugar": "ChIJpermanencia"}
        )
    assert _tipo(lugar.value) == "uuid_parsing"

    pedido = CadastroDeDestino.model_validate(
        {
            "nome_destino": "Roma",
            "id_google_cidade": "ChIJpermanencia",
            "id_lugar": str(_LUGAR),
        }
    )
    assert pedido.id_google_cidade == "ChIJpermanencia"
    assert pedido.id_lugar == _LUGAR
    assert str(pedido.id_lugar) != pedido.id_google_cidade


def test_atualizacao_parcial_conserva_o_omitido_e_aceita_apagar():
    parcial = AtualizacaoDeDestino.model_validate({"cidade": "Florença"})
    assert parcial.campos_informados() == {"cidade": "Florença"}
    assert parcial.foi_informado("pais") is False
    assert parcial.foi_informado("quantidade_de_dias") is False

    apaga = AtualizacaoDeDestino.model_validate(
        {"sigla_do_pais": None, "quantidade_de_dias": None, "id_google_cidade": ""}
    )
    assert apaga.campos_informados() == {
        "sigla_do_pais": None,
        "quantidade_de_dias": None,
        "id_google_cidade": None,
    }

    with pytest.raises(ValidationError) as dias:
        AtualizacaoDeDestino.model_validate({"quantidade_de_dias": 0})
    assert _tipo(dias.value) == "greater_than"


def test_saida_serializa_viagem_ordem_e_lugar_opcional():
    assert set(DestinoSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "ordem_do_destino",
        "nome_destino",
        "id_lugar",
        "pais",
        "sigla_do_pais",
        "cidade",
        "id_google_cidade",
        "quantidade_de_dias",
        "pontos",
    }

    saida = DestinoSaida(
        id=_DESTINO,
        id_da_viagem=_VIAGEM,
        ordem_do_destino=1,
        nome_destino="Paris",
        id_lugar=None,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_viagem": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "ordem_do_destino": 1,
        "nome_destino": "Paris",
        "id_lugar": None,
        "pais": None,
        "sigla_do_pais": None,
        "cidade": None,
        "id_google_cidade": None,
        "quantidade_de_dias": None,
        "pontos": [],
    }

    com_lugar = DestinoSaida(
        id=_DESTINO,
        id_da_viagem=_VIAGEM,
        ordem_do_destino=2,
        nome_destino="Roma",
        id_lugar=_LUGAR,
    )
    assert com_lugar.para_json()["id_lugar"] == "8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d"

    with pytest.raises(ValidationError) as extra:
        DestinoSaida.model_validate({**saida.para_json(), "viagem": {}})
    assert _tipo(extra.value) == "extra_forbidden"


def test_openapi_publica_os_campos_do_destino():
    from app.configuracao import Configuracao
    from app.main import criar_aplicacao

    documento = criar_aplicacao(
        Configuracao(
            _env_file=None,
            viagen_ambiente="local",
            viagen_banco_host="localhost",
            viagen_banco_porta=5432,
            viagen_banco_nome="viagen",
            viagen_banco_usuario="usuario_de_teste",
            viagen_banco_senha="segredo-de-teste",
        )
    ).openapi()
    cadastro = documento["components"]["schemas"]["CadastroDeDestino"]
    saida = documento["components"]["schemas"]["DestinoSaida"]["properties"]
    assert cadastro["required"] == ["nome_destino"]
    assert {
        "pais",
        "sigla_do_pais",
        "cidade",
        "id_google_cidade",
        "quantidade_de_dias",
        "id_lugar",
        "pontos",
    } <= set(cadastro["properties"])
    assert {
        "pais",
        "sigla_do_pais",
        "cidade",
        "id_google_cidade",
        "quantidade_de_dias",
        "pontos",
    } <= set(saida)
    caminho = documento["paths"]["/viagens/{id_da_viagem}/destinos"]["post"]
    assert caminho["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/CadastroDeDestino"
    )


def test_ponto_rejeita_uuid_duplicata_e_aceita_place_id():
    pedido = CadastroDeDestino(
        nome_destino="Roma",
        pais="Itália",
        sigla_do_pais="it",
        cidade="Roma",
        id_google_cidade="ChIJroma",
        quantidade_de_dias=3,
        pontos=[
            {
                "nome": "Coliseu",
                "id_google": "ChIJcoliseu",
                "texto": "Coliseu, Roma",
                "local": "Roma, Itália",
                "cidade": "Roma",
                "pais": "Itália",
            },
            {"nome": "Fontana di Trevi", "id_google": "ChIJfontana"},
        ],
    )
    assert [ponto.id_google for ponto in pedido.pontos] == ["ChIJcoliseu", "ChIJfontana"]
    assert pedido.sigla_do_pais == "IT"

    with pytest.raises(ValidationError):
        CadastroDeDestino(
            nome_destino="Roma",
            pontos=[
                {"nome": "Coliseu", "id_google": "ChIJcoliseu"},
                {"nome": "Outro", "id_google": "ChIJcoliseu"},
            ],
        )
    with pytest.raises(ValidationError):
        CadastroDeDestino(
            nome_destino="Roma",
            pontos=[{"nome": "Coliseu", "id_google": str(_LUGAR)}],
        )
    with pytest.raises(ValidationError):
        CadastroDeDestino(nome_destino="Roma", id_google_cidade=str(_LUGAR))
    with pytest.raises(ValidationError):
        AtualizacaoDeDestino.model_validate({"pontos": None})

    vazio = AtualizacaoDeDestino.model_validate({"pontos": []})
    assert vazio.foi_informado("pontos") is True
    assert vazio.pontos == []
    conservado = AtualizacaoDeDestino(nome_destino="Roma")
    assert conservado.foi_informado("pontos") is False
