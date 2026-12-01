import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.esquemas.base import EsquemaAtualizacao, EsquemaCadastro, EsquemaSaida
from app.esquemas.mensagem import AtualizacaoDeMensagem, CadastroDeMensagem, MensagemSaida

_MENSAGEM = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_CONVERSA = uuid.UUID("7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c")
_GERACAO = uuid.UUID("8d1e3e40-0b6c-4f30-9c5d-3e4f5a6b7c8d")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)


def _tipo(erro: ValidationError) -> str:
    return str(erro.errors()[0]["type"])


def test_papeis_e_campos():
    assert issubclass(CadastroDeMensagem, EsquemaCadastro)
    assert issubclass(AtualizacaoDeMensagem, EsquemaAtualizacao)
    assert issubclass(MensagemSaida, EsquemaSaida)
    assert set(CadastroDeMensagem.model_fields) == {
        "quem_escreveu",
        "texto_da_mensagem",
        "id_da_geracao",
    }
    assert set(AtualizacaoDeMensagem.model_fields) == {
        "quem_escreveu",
        "texto_da_mensagem",
    }
    assert set(MensagemSaida.model_fields) == {
        "id",
        "id_da_conversa",
        "ordem_da_mensagem",
        "quem_escreveu",
        "texto_da_mensagem",
        "data_envio",
        "fontes",  # Tarefa 17
        "fontes_consultadas_em",
    }


def test_cadastro_aceita_os_dois_remetentes_e_geracao_opcional():
    sem_geracao = CadastroDeMensagem(quem_escreveu="  usuario  ", texto_da_mensagem="  Olá  ")
    assert sem_geracao.quem_escreveu == "usuario"
    assert sem_geracao.texto_da_mensagem == "Olá"
    assert sem_geracao.id_da_geracao is None
    assert "id_da_geracao" not in sem_geracao.model_fields_set

    com_geracao = CadastroDeMensagem.model_validate(
        {
            "quem_escreveu": "assistente",
            "texto_da_mensagem": "Tudo bem?",
            "id_da_geracao": str(_GERACAO),
        }
    )
    assert com_geracao.quem_escreveu == "assistente"
    assert com_geracao.id_da_geracao == _GERACAO

    texto = "a" * 4000
    assert CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem=texto).texto_da_mensagem == texto

    nula = CadastroDeMensagem.model_validate(
        {"quem_escreveu": "usuario", "texto_da_mensagem": "Olá", "id_da_geracao": None}
    )
    assert nula.id_da_geracao is None
    assert "id_da_geracao" in nula.model_fields_set


def test_rejeita_conteudo_remetente_e_vinculos_do_cadastro():
    with pytest.raises(ValidationError) as falta:
        CadastroDeMensagem.model_validate({"quem_escreveu": "usuario"})
    assert _tipo(falta.value) == "missing"

    with pytest.raises(ValidationError) as vazio:
        CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="   ")
    assert _tipo(vazio.value) == "string_too_short"

    with pytest.raises(ValidationError) as papel:
        CadastroDeMensagem(quem_escreveu="Usuário", texto_da_mensagem="Olá")
    assert _tipo(papel.value) == "literal_error"

    with pytest.raises(ValidationError) as sistema:
        CadastroDeMensagem(quem_escreveu="sistema", texto_da_mensagem="Olá")
    assert _tipo(sistema.value) == "literal_error"

    with pytest.raises(ValidationError) as numero:
        CadastroDeMensagem.model_validate(
            {"quem_escreveu": 1, "texto_da_mensagem": "Olá"}
        )
    assert _tipo(numero.value) == "literal_error"

    with pytest.raises(ValidationError) as geracao:
        CadastroDeMensagem.model_validate(
            {
                "quem_escreveu": "usuario",
                "texto_da_mensagem": "Olá",
                "id_da_geracao": "nao-e-uuid",
            }
        )
    assert _tipo(geracao.value) == "uuid_parsing"

    with pytest.raises(ValidationError) as tipo:
        CadastroDeMensagem.model_validate(
            {"quem_escreveu": "usuario", "texto_da_mensagem": "Olá", "id_da_geracao": 1}
        )
    assert _tipo(tipo.value) == "uuid_type"

    with pytest.raises(ValidationError) as conversa:
        CadastroDeMensagem.model_validate(
            {
                "quem_escreveu": "usuario",
                "texto_da_mensagem": "Olá",
                "id_da_conversa": str(_CONVERSA),
                "ordem_da_mensagem": 1,
            }
        )
    assert _tipo(conversa.value) == "extra_forbidden"


def test_atualizacao_separa_omitido_de_nulo_e_recusa_o_vinculo():
    vazio = AtualizacaoDeMensagem()
    assert vazio.campos_informados() == {}
    assert vazio.foi_informado("quem_escreveu") is False
    assert vazio.foi_informado("texto_da_mensagem") is False

    so_texto = AtualizacaoDeMensagem.model_validate({"texto_da_mensagem": "  Certo  "})
    assert so_texto.campos_informados() == {"texto_da_mensagem": "Certo"}
    assert so_texto.quem_escreveu is None

    with pytest.raises(ValidationError) as remetente:
        AtualizacaoDeMensagem.model_validate({"quem_escreveu": None})
    assert _tipo(remetente.value) == "literal_error"

    with pytest.raises(ValidationError) as texto:
        AtualizacaoDeMensagem.model_validate({"texto_da_mensagem": None})
    assert _tipo(texto.value) == "string_type"

    with pytest.raises(ValidationError) as curto:
        AtualizacaoDeMensagem(texto_da_mensagem=" ")
    assert _tipo(curto.value) == "string_too_short"

    with pytest.raises(ValidationError) as papel:
        AtualizacaoDeMensagem(quem_escreveu="sistema")
    assert _tipo(papel.value) == "literal_error"

    with pytest.raises(ValidationError) as vinculo:
        AtualizacaoDeMensagem.model_validate(
            {
                "texto_da_mensagem": "Certo",
                "id_da_conversa": str(_CONVERSA),
                "id_da_geracao": str(_GERACAO),
                "ordem_da_mensagem": 2,
                "data_envio": "2026-11-03T19:00:00Z",
            }
        )
    assert _tipo(vinculo.value) == "extra_forbidden"


def test_saida_serializa_conversa_ordem_e_envio():
    saida = MensagemSaida(
        id=_MENSAGEM,
        id_da_conversa=_CONVERSA,
        ordem_da_mensagem=1,
        quem_escreveu="usuario",
        texto_da_mensagem="Olá",
        data_envio=_INSTANTE,
    )
    assert saida.para_json() == {
        "id": "6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b",
        "id_da_conversa": "7c0d2d3f-9a5b-4e2f-8b4c-2d3e4f5a6b7c",
        "ordem_da_mensagem": 1,
        "quem_escreveu": "usuario",
        "texto_da_mensagem": "Olá",
        "data_envio": "2026-11-03T19:00:00Z",
        "fontes": [],
        "fontes_consultadas_em": None,
    }

    with pytest.raises(ValidationError) as ingenuo:
        MensagemSaida(
            id=_MENSAGEM,
            id_da_conversa=_CONVERSA,
            ordem_da_mensagem=1,
            quem_escreveu="usuario",
            texto_da_mensagem="Olá",
            data_envio=datetime(2026, 11, 3, 19, 0),
        )
    assert _tipo(ingenuo.value) == "timezone_aware"

    with pytest.raises(ValidationError) as aninhada:
        MensagemSaida.model_validate({**saida.para_json(), "conversa": {}, "geracao": {}})
    assert _tipo(aninhada.value) == "extra_forbidden"


def test_modulo_nao_consulta_banco():
    texto = Path("app/esquemas/mensagem.py").read_text()
    assert "sqlalchemy" not in texto
    assert "app.modelos" not in texto
    assert "app.repositorios" not in texto
    assert "app.servicos" not in texto
    assert "app.banco" not in texto
