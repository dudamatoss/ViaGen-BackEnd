"""Viagem antiga fora dos limites novos, no banco isolado `viagen_auditoria` (compatibilidade, Lote D).

Em `viagen_validacao` há viagens com até 1 000 000 000 dias, mais de 50 viajantes e datas além de
hoje + 2 anos (gravadas antes dos limites). Aqui o mesmo cenário, sem tocar esse banco:
- a leitura (GET de viagem e da lista) segue respondendo 200 com os valores antigos;
- a geração de roteiro e o turno do assistente recusam com `viagem_fora_dos_limites` **antes**
  de qualquer chamada à OpenAI (o `solicitar` do teste falha se for chamado).
OpenAI e Google não são chamados.
"""

import os
import uuid
from datetime import date

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.ia.assistente import AssistenteServico
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.main import criar_aplicacao
from app.rotas.assistente import obter_assistente, obter_geracao_de_roteiro
from app.tokens import criar_token_de_acesso

BANCO = "viagen_auditoria"
PREFIXO = "legado-lote-d-"
_SEGREDO = "l" * 32

LEGADOS = [
    ("um bilhão de dias", {"quantidade_de_dias": 1_000_000_000, "quantidade_de_viajantes": 2, "data_de_inicio": date(2026, 12, 1)}),
    ("viajantes acima de 50", {"quantidade_de_dias": 3, "quantidade_de_viajantes": 1_000_000_000, "data_de_inicio": date(2026, 12, 1)}),
    ("data além de hoje + 2 anos", {"quantidade_de_dias": 3, "quantidade_de_viajantes": 2, "data_de_inicio": date(2040, 1, 1)}),
    ("data 9999-12-31", {"quantidade_de_dias": 100000, "quantidade_de_viajantes": 2, "data_de_inicio": date(9999, 12, 31)}),
]


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
        viagen_jwt_segredo=_SEGREDO,
        openai_api_key="sk-teste-que-nao-sai",
        openai_model="modelo-de-teste",
        # limites altos de cota: o teste não é sobre elas
        viagen_limite_assistente_turnos_dia=1000,
        viagen_limite_geracoes_dia=1000,
    )


def _limpar() -> None:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        conexao.execute("DELETE FROM usuarios WHERE email LIKE %s", (f"{PREFIXO}%",))


@pytest.fixture
def banco():
    assert BANCO != "viagen"
    from tests.test_auditoria_persistencia import _garantir_banco

    _garantir_banco()
    _limpar()
    yield
    _limpar()


def _semear(**viagem) -> tuple[uuid.UUID, uuid.UUID]:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        usuario = conexao.execute(
            "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
            "VALUES ('Legado', %s, 'x', now()) RETURNING id",
            (f"{PREFIXO}{uuid.uuid4().hex}@exemplo.com",),
        ).fetchone()[0]
        id_da_viagem = conexao.execute(
            "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, "
            "data_de_inicio, faixa_de_orcamento) VALUES (%s, 'São Paulo', %s, %s, %s, 'nao_definido') RETURNING id",
            (usuario, viagem["quantidade_de_dias"], viagem["quantidade_de_viajantes"], viagem["data_de_inicio"]),
        ).fetchone()[0]
        conexao.execute(
            "INSERT INTO destinos (id_da_viagem, ordem_do_destino, nome_destino) VALUES (%s, 1, 'Paris')",
            (id_da_viagem,),
        )
    return usuario, id_da_viagem


def _proibido(*_args, **_kwargs):
    raise AssertionError("a OpenAI não pode ser chamada para viagem fora dos limites")


def _http():
    configuracao = _configuracao()
    aplicacao = criar_aplicacao(configuracao)
    return aplicacao, configuracao


@pytest.mark.parametrize("rotulo,viagem", LEGADOS, ids=[r for r, _ in LEGADOS])
def test_leitura_de_viagem_legada_segue_respondendo_200(banco, rotulo, viagem):
    usuario, id_da_viagem = _semear(**viagem)
    aplicacao, configuracao = _http()
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(usuario, configuracao)}"}

    with TestClient(aplicacao) as cliente:
        uma = cliente.get(f"/viagens/{id_da_viagem}", headers=cabecalho)
        lista = cliente.get(f"/usuarios/{usuario}/viagens", headers=cabecalho)
        destinos = cliente.get(f"/viagens/{id_da_viagem}/destinos", headers=cabecalho)

    assert uma.status_code == 200, uma.text
    assert uma.json()["quantidade_de_dias"] == viagem["quantidade_de_dias"]
    assert uma.json()["quantidade_de_viajantes"] == viagem["quantidade_de_viajantes"]
    assert uma.json()["data_de_inicio"] == viagem["data_de_inicio"].isoformat()
    assert lista.status_code == 200, lista.text
    assert [item["id"] for item in lista.json()] == [str(id_da_viagem)]
    assert destinos.status_code == 200


def test_viagem_legada_aceita_patch_de_outro_campo_e_recusa_reenviar_valor_acima_do_teto(banco):
    usuario, id_da_viagem = _semear(**LEGADOS[0][1])
    aplicacao, configuracao = _http()
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(usuario, configuracao)}"}

    with TestClient(aplicacao) as cliente:
        outro_campo = cliente.patch(f"/viagens/{id_da_viagem}", headers=cabecalho, json={"observacoes": "ajuste"})
        reenvio = cliente.patch(
            f"/viagens/{id_da_viagem}", headers=cabecalho, json={"quantidade_de_dias": 1_000_000_000}
        )
        corrigindo = cliente.patch(f"/viagens/{id_da_viagem}", headers=cabecalho, json={"quantidade_de_dias": 5})

    assert outro_campo.status_code == 200
    assert reenvio.status_code == 422
    assert corrigindo.status_code == 200
    assert corrigindo.json()["quantidade_de_dias"] == 5


@pytest.mark.parametrize("rotulo,viagem", LEGADOS, ids=[r for r, _ in LEGADOS])
def test_geracao_de_roteiro_em_viagem_legada_bloqueia_antes_da_openai(banco, rotulo, viagem):
    usuario, id_da_viagem = _semear(**viagem)
    aplicacao, configuracao = _http()
    servico = GeracaoDeRoteiroServico(None, configuracao, solicitar=_proibido)
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(usuario, configuracao)}"}

    with TestClient(aplicacao) as cliente:
        servico = GeracaoDeRoteiroServico(cliente.app.state.fabrica_de_sessoes, configuracao, solicitar=_proibido)
        cliente.app.dependency_overrides[obter_geracao_de_roteiro] = lambda: servico
        resposta = cliente.post(f"/viagens/{id_da_viagem}/geracoes/roteiro", headers=cabecalho)

    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["geracao"]["status_geracao"] == "bloqueada"
    assert corpo["geracao"]["codigo_erro"] == "viagem_fora_dos_limites"
    assert corpo["proposta"] is None
    assert corpo["chamada"] is None


@pytest.mark.parametrize("rotulo,viagem", LEGADOS, ids=[r for r, _ in LEGADOS])
def test_turno_do_assistente_em_viagem_legada_bloqueia_antes_da_openai(banco, rotulo, viagem):
    usuario, id_da_viagem = _semear(**viagem)
    aplicacao, configuracao = _http()
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(usuario, configuracao)}"}

    with TestClient(aplicacao) as cliente:
        servico = AssistenteServico(
            cliente.app.state.fabrica_de_sessoes,
            configuracao,
            solicitar=_proibido,
            solicitar_alteracao=_proibido,
            consultar=_proibido, modo="legado")
        cliente.app.dependency_overrides[obter_assistente] = lambda: servico
        resposta = cliente.post(
            f"/viagens/{id_da_viagem}/assistente", headers=cabecalho, json={"texto": "O que fazer no primeiro dia?"}
        )

    assert resposta.status_code == 201, resposta.text
    corpo = resposta.json()
    assert corpo["geracao"]["status_geracao"] == "bloqueada"
    assert corpo["geracao"]["codigo_erro"] == "viagem_fora_dos_limites"
    assert corpo["mensagem_do_assistente"] is None
    assert set(corpo["chamada"]) == {"id", "resultado", "codigo_erro"}
