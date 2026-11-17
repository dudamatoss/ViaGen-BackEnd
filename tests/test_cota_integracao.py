"""Contagem de gerações por usuário no banco isolado `viagen_auditoria` (AUD-02).

Linhas criadas e apagadas no próprio teste. Não abre `viagen` nem `viagen_validacao`.
"""

import asyncio
import os
import uuid

import psycopg
import pytest

from app.configuracao import Configuracao
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.cota import ORIGEM_DO_ASSISTENTE, ORIGEM_DO_ROTEIRO, contar_geracoes_recentes

BANCO = "viagen_auditoria"
PREFIXO = "cota-lote-d-"


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
    )


def _limpar() -> None:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        conexao.execute("DELETE FROM usuarios WHERE email LIKE %s", (f"{PREFIXO}%",))


@pytest.fixture
def contas():
    assert BANCO != "viagen"
    from tests.test_auditoria_persistencia import _garantir_banco

    _garantir_banco()
    _limpar()
    yield
    _limpar()


def _criar_usuario_com_viagem(conexao) -> tuple[uuid.UUID, uuid.UUID]:
    usuario = conexao.execute(
        "INSERT INTO usuarios (nome_completo, email, senha_protegida, data_aceite_termos) "
        "VALUES ('Cota', %s, 'x', now()) RETURNING id",
        (f"{PREFIXO}{uuid.uuid4().hex}@exemplo.com",),
    ).fetchone()[0]
    viagem = conexao.execute(
        "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, "
        "data_de_inicio, faixa_de_orcamento) VALUES (%s, 'SP', 2, 1, current_date, 'nao_definido') RETURNING id",
        (usuario,),
    ).fetchone()[0]
    return usuario, viagem


def _geracao(conexao, viagem, origem, horas_atras=0):
    conexao.execute(
        "INSERT INTO geracoes (id_da_viagem, origem, status_geracao, data_pedido) "
        "VALUES (%s, %s, 'concluida', now() - make_interval(hours => %s))",
        (viagem, origem, horas_atras),
    )


def test_conta_so_do_usuario_da_origem_e_das_ultimas_24_horas(contas):
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        dona, viagem = _criar_usuario_com_viagem(conexao)
        outra, viagem_da_outra = _criar_usuario_com_viagem(conexao)
        for _ in range(3):
            _geracao(conexao, viagem, "ajuste_do_assistente")
        _geracao(conexao, viagem, "ajuste_do_assistente", horas_atras=25)  # fora da janela
        _geracao(conexao, viagem, "planejamento_inicial")
        _geracao(conexao, viagem_da_outra, "ajuste_do_assistente")

    async def contar():
        motor = criar_motor(_configuracao())
        try:
            fabrica = criar_fabrica_de_sessoes(motor)
            return (
                await contar_geracoes_recentes(fabrica, dona, ORIGEM_DO_ASSISTENTE),
                await contar_geracoes_recentes(fabrica, dona, ORIGEM_DO_ROTEIRO),
                await contar_geracoes_recentes(fabrica, outra, ORIGEM_DO_ASSISTENTE),
                await contar_geracoes_recentes(fabrica, uuid.uuid4(), ORIGEM_DO_ASSISTENTE),
            )
        finally:
            await motor.dispose()

    assistente, roteiro, da_outra, ninguem = asyncio.run(contar())

    assert (assistente.total, roteiro.total, da_outra.total, ninguem.total) == (3, 1, 1, 0)
    # a mais antiga da janela (pedida agora) sai daqui a ~24 h; sem uso, não há espera (O1)
    assert 23 * 3600 < assistente.espera <= 24 * 3600
    assert ninguem.espera is None
