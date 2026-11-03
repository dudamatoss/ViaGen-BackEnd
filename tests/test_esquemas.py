import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import pytest
from fastapi.testclient import TestClient
from pydantic import Field, ValidationError

from app.configuracao import Configuracao
from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.tipos import (
    Booleano,
    Deslocamento,
    Dia,
    Horario,
    Identificador,
    Instante,
    InteiroPositivo,
    LimiteDePagina,
    TextoOpcional,
    ValorDecimal,
)
from app.main import criar_aplicacao

_ID = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


class CadastroDeAmostra(EsquemaCadastro):
    nome: str = Field(min_length=1, description="Nome da amostra", examples=["Centro"])
    referencia: Identificador | None = None
    dia: Dia
    hora: Horario | None = None
    instante: Instante
    quantidade: InteiroPositivo
    valor: ValorDecimal
    observacao: TextoOpcional = None
    custo: Annotated[ValorDecimal, Field(ge=0, max_digits=12, decimal_places=6)] | None = None
    ativo: Booleano = True


class AtualizacaoDeAmostra(EsquemaAtualizacao):
    nome: str | None = Field(default=None, min_length=1)
    observacao: TextoOpcional = None
    hora: Horario | None = None
    id_lugar: Identificador | None = None


class AmostraSaida(EsquemaSaida):
    id: Identificador
    nome: str
    dia: Dia
    hora: Horario | None
    instante: Instante
    quantidade: int
    valor: ValorDecimal
    observacao: str | None
    ativo: Booleano


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
    )


def _pedido() -> dict[str, object]:
    return {
        "nome": "Centro",
        "dia": "2026-11-03",
        "instante": "2026-11-03T19:00:00Z",
        "quantidade": 2,
        "valor": "1.50",
    }


def _cliente() -> TestClient:
    aplicacao = criar_aplicacao(_configuracao())

    @aplicacao.post("/amostra-de-esquema", response_model=AmostraSaida)
    async def amostra(dados: CadastroDeAmostra) -> AmostraSaida:
        return AmostraSaida(
            id=_ID,
            nome=dados.nome,
            dia=dados.dia,
            hora=dados.hora,
            instante=dados.instante,
            quantidade=dados.quantidade,
            valor=dados.valor,
            observacao=dados.observacao,
            ativo=dados.ativo,
        )

    return TestClient(aplicacao)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_esquema_base_instancia_sem_campo():
    assert EsquemaCadastro().model_dump() == {}
    assert EsquemaAtualizacao().campos_informados() == {}
    assert EsquemaSaida().para_json() == {}


def test_cadastro_aceita_uuid_data_horario_e_numeros():
    pedido = CadastroDeAmostra(
        nome="  Centro  ",
        dia=date(2026, 11, 3),
        hora=time(9, 30),
        instante=_INSTANTE,
        quantidade=2,
        valor=Decimal("1.50"),
        observacao="  nota  ",
        referencia=_ID,
    )

    assert pedido.nome == "Centro"
    assert pedido.referencia == _ID
    assert pedido.dia == date(2026, 11, 3)
    assert pedido.hora == time(9, 30)
    assert pedido.instante == _INSTANTE
    assert pedido.quantidade == 2
    assert pedido.valor == Decimal("1.50")
    assert pedido.observacao == "nota"


def test_texto_json_vira_uuid_data_horario_instante_e_decimal():
    pedido = CadastroDeAmostra.model_validate(
        {
            **_pedido(),
            "hora": " 09:30:00 ",
            "valor": " 1.50 ",
            "observacao": "   ",
        }
    )

    assert pedido.dia == date(2026, 11, 3)
    assert pedido.hora == time(9, 30)
    assert pedido.hora.tzinfo is None
    assert pedido.instante == _INSTANTE
    assert isinstance(pedido.valor, Decimal)
    assert pedido.observacao is None


def test_campo_obrigatorio_e_opcional():
    with pytest.raises(ValidationError) as falta_nome:
        CadastroDeAmostra.model_validate({k: v for k, v in _pedido().items() if k != "nome"})
    assert _tipo(falta_nome.value) == "missing"

    pedido = CadastroDeAmostra.model_validate(_pedido())
    assert pedido.hora is None
    assert pedido.observacao is None
    assert pedido.custo is None


def test_rejeita_uuid_data_horario_instante_e_numero_invalidos():
    casos = {
        "dia": "2026-13-03",
        "hora": "25:00",
        "instante": "2026-11-03T19:00:00",
        "quantidade": 0,
        "valor": "abc",
    }
    for campo, valor in casos.items():
        with pytest.raises(ValidationError):
            CadastroDeAmostra.model_validate({**_pedido(), campo: valor})

    with pytest.raises(ValidationError) as identificador:
        AtualizacaoDeAmostra.model_validate({"id_lugar": "nao-e-uuid"})
    assert _tipo(identificador.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as hora_com_fuso:
        CadastroDeAmostra.model_validate({**_pedido(), "hora": "09:30:00+00:00"})
    assert _tipo(hora_com_fuso.value) == "timezone_naive"

    with pytest.raises(ValidationError) as escala:
        CadastroDeAmostra.model_validate({**_pedido(), "custo": "1.1234567"})
    assert _tipo(escala.value) == "decimal_max_places"


def test_rejeita_tipos_que_o_json_nao_deve_coagir():
    with pytest.raises(ValidationError) as data:
        CadastroDeAmostra.model_validate({**_pedido(), "dia": 20261103})
    assert _tipo(data.value) == "date_type"

    with pytest.raises(ValidationError) as hora:
        CadastroDeAmostra.model_validate({**_pedido(), "hora": 1})
    assert _tipo(hora.value) == "time_type"

    with pytest.raises(ValidationError) as instante:
        CadastroDeAmostra.model_validate({**_pedido(), "instante": 1})
    assert _tipo(instante.value) == "datetime_type"

    with pytest.raises(ValidationError) as booleano_como_inteiro:
        CadastroDeAmostra.model_validate({**_pedido(), "quantidade": True})
    assert _tipo(booleano_como_inteiro.value) == "int_type"

    with pytest.raises(ValidationError) as fracao:
        CadastroDeAmostra.model_validate({**_pedido(), "quantidade": 1.5})
    assert _tipo(fracao.value) == "int_type"

    with pytest.raises(ValidationError) as decimal:
        CadastroDeAmostra.model_validate({**_pedido(), "valor": 1.5})
    assert _tipo(decimal.value) == "decimal_type"

    with pytest.raises(ValidationError) as logico:
        CadastroDeAmostra.model_validate({**_pedido(), "ativo": "true"})
    assert _tipo(logico.value) == "bool_type"

    with pytest.raises(ValidationError) as texto:
        CadastroDeAmostra.model_validate({**_pedido(), "observacao": 10})
    assert _tipo(texto.value) == "string_type"

    with pytest.raises(ValidationError) as lugar:
        AtualizacaoDeAmostra.model_validate({"id_lugar": 1})
    assert _tipo(lugar.value) == "uuid_type"


def test_pagina_aceita_o_intervalo_do_repositorio():
    class Pagina(EsquemaCadastro):
        limite: LimiteDePagina
        deslocamento: Deslocamento

    assert Pagina(limite="20", deslocamento="0").limite == 20
    with pytest.raises(ValidationError):
        Pagina(limite=0, deslocamento=0)
    with pytest.raises(ValidationError):
        Pagina(limite=101, deslocamento=0)
    with pytest.raises(ValidationError):
        Pagina(limite=20, deslocamento=-1)


def test_atualizacao_separa_campo_omitido_de_nulo_explicito():
    vazio = AtualizacaoDeAmostra()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("nome") is False
    assert vazio.foi_informado("id_lugar") is False

    nulo = AtualizacaoDeAmostra.model_validate(
        {"nome": None, "observacao": "", "id_lugar": None}
    )
    assert nulo.campos_informados() == {
        "nome": None,
        "observacao": None,
        "id_lugar": None,
    }
    assert nulo.foi_informado("hora") is False

    preenchido = AtualizacaoDeAmostra.model_validate(
        {"nome": "  Centro  ", "id_lugar": str(_ID)}
    )
    assert preenchido.campos_informados()["nome"] == "Centro"
    assert preenchido.campos_informados()["id_lugar"] == _ID
    assert preenchido.foi_informado("observacao") is False


def test_serializacao_converte_os_tipos_do_postgresql():
    saida = AmostraSaida(
        id=_ID,
        nome="Centro",
        dia=date(2026, 11, 3),
        hora=time(9, 30),
        instante=_INSTANTE,
        quantidade=2,
        valor=Decimal("1.50"),
        observacao=None,
        ativo=True,
    )

    corpo = saida.para_json()
    assert corpo == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "nome": "Centro",
        "dia": "2026-11-03",
        "hora": "09:30:00",
        "instante": "2026-11-03T19:00:00Z",
        "quantidade": 2,
        "valor": "1.50",
        "observacao": None,
        "ativo": True,
    }
    assert isinstance(saida.id, uuid.UUID)
    assert isinstance(saida.valor, Decimal)


def test_documentacao_do_campo_entra_no_esquema_json():
    propriedade = CadastroDeAmostra.model_json_schema()["properties"]["nome"]

    assert propriedade["description"] == "Nome da amostra"
    assert propriedade["examples"] == ["Centro"]


def test_camada_nao_importa_modelo_repositorio_nem_servico():
    raiz = Path(__file__).resolve().parents[1]
    for relativo in ("app/esquemas/base.py", "app/esquemas/tipos.py"):
        texto = (raiz / relativo).read_text()
        assert "sqlalchemy" not in texto
        assert "app.modelos" not in texto
        assert "app.repositorios" not in texto
        assert "app.servicos" not in texto
        assert "app.banco" not in texto


def test_requisicao_usa_as_mensagens_padrao_sem_repetir_o_valor():
    with _cliente() as cliente:
        resposta = cliente.post(
            "/amostra-de-esquema",
            json={**_pedido(), "nome": "  Centro  "},
        )
        invalido = cliente.post(
            "/amostra-de-esquema",
            json={**_pedido(), "dia": "03/11/2026"},
        )
        decimal = cliente.post(
            "/amostra-de-esquema",
            json={**_pedido(), "valor": "segredo-1.50"},
        )
        tipo = cliente.post(
            "/amostra-de-esquema",
            json={**_pedido(), "instante": 1, "valor": "1.50"},
        )
        sem_nome = cliente.post(
            "/amostra-de-esquema",
            json={k: v for k, v in _pedido().items() if k != "nome"},
        )

    assert resposta.status_code == 200
    assert resposta.json()["id"] == "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b"
    assert resposta.json()["nome"] == "Centro"
    assert resposta.json()["valor"] == "1.50"
    assert resposta.json()["instante"] == "2026-11-03T19:00:00Z"

    assert invalido.status_code == 422
    assert invalido.json()["campos"] == [{"campo": "dia", "mensagem": "formato inválido"}]
    assert "03/11/2026" not in invalido.text

    assert decimal.status_code == 422
    assert decimal.json()["campos"] == [{"campo": "valor", "mensagem": "formato inválido"}]
    assert "segredo-1.50" not in decimal.text

    assert tipo.status_code == 422
    assert tipo.json()["campos"][0] == {"campo": "instante", "mensagem": "tipo inválido"}

    assert sem_nome.status_code == 422
    assert sem_nome.json()["campos"][0] == {"campo": "nome", "mensagem": "campo obrigatório"}
