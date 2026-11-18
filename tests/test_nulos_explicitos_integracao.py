"""Lote K: `null` explícito em campo opcional nunca vira 500 (viagem, perfil e preferências).

Regressão do 500 `erro_interno` em `POST /usuarios/{id}/viagens` com `"orcamento_por_pessoa": null`:
o limite `gt=0` era aplicado à união `Decimal | None` e estourava `TypeError` em vez de
`ValidationError`. Banco isolado `viagen_auditoria`; só mexe em contas com o prefixo `lote-k-`.
OpenAI e Google não são chamados.
"""

import importlib
import inspect
import os
import pkgutil
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

import app.esquemas as pacote
from app.configuracao import Configuracao
from app.main import criar_aplicacao

BANCO = "viagen_auditoria"
PREFIXO = "lote-k-"
SENHA = "uma-frase-segura-do-lote-k"


def _limpar() -> None:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        conexao.execute("DELETE FROM usuarios WHERE email ILIKE %s", (f"{PREFIXO}%",))


@pytest.fixture
def cliente():
    assert BANCO != "viagen"
    from tests.test_auditoria_persistencia import _garantir_banco

    _garantir_banco()
    _limpar()
    configuracao = Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
        viagen_jwt_segredo="k" * 32,
    )
    with TestClient(criar_aplicacao(configuracao)) as http:
        yield http
    _limpar()


def _conta(cliente) -> tuple[str, dict]:
    email = f"{PREFIXO}{uuid.uuid4().hex[:12]}@exemplo.com"
    criada = cliente.post(
        "/auth/registrar",
        json={"nome_completo": "Pessoa K", "email": email, "senha": SENHA, "aceitou_termos": True},
    )
    assert criada.status_code == 201, criada.text
    token = cliente.post("/auth/login", json={"email": email, "senha": SENHA}).json()["token_de_acesso"]
    return criada.json()["id"], {"Authorization": f"Bearer {token}"}


_VIAGEM = {
    "local_de_partida": "São Paulo",
    "quantidade_de_dias": 3,
    "quantidade_de_viajantes": 2,
    "data_de_inicio": "2027-03-10",
    "faixa_de_orcamento": "ate_3000",
}
_CAMPOS_DA_VIAGEM = [
    "id_lugar_partida", "orcamento_por_pessoa", "moeda", "atracoes", "observacoes",
    "link_da_imagem_de_capa", "meio_de_locomocao", "evitar_pedagios",
]


def _sem_5xx(resposta, contexto: str) -> None:
    assert resposta.status_code < 500, f"{contexto}: {resposta.status_code} {resposta.text}"
    assert resposta.status_code in (200, 201, 204, 422, 409), f"{contexto}: {resposta.status_code} {resposta.text}"


def test_orcamento_por_pessoa_nulo_na_criacao_e_aceito_como_ausente(cliente):
    usuario, h = _conta(cliente)

    resposta = cliente.post(f"/usuarios/{usuario}/viagens", headers=h, json={**_VIAGEM, "orcamento_por_pessoa": None})

    assert resposta.status_code == 201, resposta.text
    assert resposta.json()["orcamento_por_pessoa"] is None


def test_orcamento_nulo_com_faixa_personalizada_e_422_nao_500(cliente):
    usuario, h = _conta(cliente)

    resposta = cliente.post(
        f"/usuarios/{usuario}/viagens",
        headers=h,
        json={**_VIAGEM, "faixa_de_orcamento": "personalizado", "orcamento_por_pessoa": None},
    )

    assert resposta.status_code == 422, resposta.text
    assert resposta.json()["codigo"] == "dados_invalidos"
    # mesmo desfecho de omitir o campo: a regra "personalizado exige valor" é do corpo todo
    ausente = cliente.post(
        f"/usuarios/{usuario}/viagens",
        headers=h,
        json={**_VIAGEM, "faixa_de_orcamento": "personalizado"},
    )
    assert ausente.status_code == 422 and ausente.json()["campos"] == resposta.json()["campos"]


def test_orcamento_invalido_continua_recusado_com_422(cliente):
    usuario, h = _conta(cliente)
    for valor in ("0", "-5", "1.234", "abc", True, 10**13):
        resposta = cliente.post(
            f"/usuarios/{usuario}/viagens",
            headers=h,
            json={**_VIAGEM, "faixa_de_orcamento": "personalizado", "orcamento_por_pessoa": valor},
        )
        assert resposta.status_code == 422, (valor, resposta.text)
    boa = cliente.post(
        f"/usuarios/{usuario}/viagens",
        headers=h,
        json={**_VIAGEM, "faixa_de_orcamento": "personalizado", "orcamento_por_pessoa": "1500.50"},
    )
    assert boa.status_code == 201 and boa.json()["orcamento_por_pessoa"] == "1500.50"


def test_nulo_explicito_em_cada_campo_opcional_da_viagem_nunca_e_500(cliente):
    usuario, h = _conta(cliente)
    for campo in _CAMPOS_DA_VIAGEM:
        criada = cliente.post(f"/usuarios/{usuario}/viagens", headers=h, json={**_VIAGEM, campo: None})
        _sem_5xx(criada, f"POST viagem {campo}=null")
    base = cliente.post(f"/usuarios/{usuario}/viagens", headers=h, json=_VIAGEM)
    assert base.status_code == 201
    identificador = base.json()["id"]
    for campo in ["local_de_partida", "quantidade_de_dias", "quantidade_de_viajantes", "data_de_inicio",
                  "faixa_de_orcamento", *_CAMPOS_DA_VIAGEM]:
        editada = cliente.patch(f"/viagens/{identificador}", headers=h, json={campo: None})
        _sem_5xx(editada, f"PATCH viagem {campo}=null")


def test_nulo_explicito_no_perfil_e_nas_preferencias_nunca_e_500(cliente):
    usuario, h = _conta(cliente)
    for campo in ["nome_completo", "email", "telefone", "pais_onde_mora", "caminho_da_foto", "senha_atual"]:
        _sem_5xx(cliente.patch(f"/usuarios/{usuario}", headers=h, json={campo: None}), f"PATCH usuario {campo}=null")
    for recurso in ("preferencias", "notificacoes", "configuracao"):
        modelos = {
            "preferencias": ("CadastroDePreferencia", "preferencia"),
            "notificacoes": ("CadastroDeNotificacao", "notificacao"),
            "configuracao": ("CadastroDeConfiguracao", "configuracao"),
        }[recurso]
        classe = getattr(importlib.import_module(f"app.esquemas.{modelos[1]}"), modelos[0])
        for campo in classe.model_fields:
            cliente.delete(f"/usuarios/{usuario}/{recurso}", headers=h)
            _sem_5xx(cliente.post(f"/usuarios/{usuario}/{recurso}", headers=h, json={campo: None}), f"POST {recurso} {campo}=null")
            _sem_5xx(cliente.patch(f"/usuarios/{usuario}/{recurso}", headers=h, json={campo: None}), f"PATCH {recurso} {campo}=null")


def test_nenhum_esquema_de_entrada_estoura_excecao_com_nulo_explicito():
    """Varredura: `{campo: null}` em qualquer esquema só pode dar `ValidationError`, nunca `TypeError` etc."""

    estouros = []
    for modulo in pkgutil.iter_modules(pacote.__path__):
        corpo = importlib.import_module(f"app.esquemas.{modulo.name}")
        for nome, classe in inspect.getmembers(corpo, inspect.isclass):
            if not issubclass(classe, BaseModel) or classe.__module__ != corpo.__name__:
                continue
            for campo in classe.model_fields:
                try:
                    classe.model_validate({campo: None})
                except ValidationError:
                    pass
                except Exception as erro:  # noqa: BLE001 - é isto que se quer pegar
                    estouros.append((modulo.name, nome, campo, type(erro).__name__))
    assert estouros == []
