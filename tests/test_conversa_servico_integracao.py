"""Grava conversas no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.conversa import ConversaServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco
from tests.apoio_de_conta import excluir_conta_de_teste

# Relativa a hoje: a criação de viagem só aceita data de início a partir de ontem (datas fixas venciam).
INICIO = date.today() + timedelta(days=30)


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert BANCO != "viagen"
    _garantir_banco()
    yield
    restantes = {tabela: qtd for tabela, qtd in _contar_linhas().items() if qtd}
    assert restantes == {}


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


def _conta(email: str) -> CadastroDeUsuario:
    return CadastroDeUsuario(
        nome_completo="Pessoa de teste",
        email=email,
        senha="segredo-de-teste",
        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
    )


def _pedido() -> CadastroDeViagem:
    return CadastroDeViagem(
        local_de_partida="São Paulo",
        quantidade_de_dias=4,
        quantidade_de_viajantes=2,
        data_de_inicio=INICIO,
        faixa_de_orcamento="ate_3000",
    )


def test_uma_conversa_por_viagem_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(identificadores: list[uuid.UUID]) -> None:
        async with fabrica() as sessao:
            contas = UsuarioServico(sessao)
            for identificador in identificadores:
                if await contas.existe(identificador, identificador):
                    await excluir_conta_de_teste(sessao, identificador)

    async def executar() -> None:
        criadas: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("conversa-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("conversa-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                servico = ConversaServico(sessao)

                assert await servico.buscar_da_viagem(dona.id, viagem.id) is None
                assert await servico.existe(dona.id, viagem.id) is False
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(uuid.uuid4(), uuid.uuid4())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(outra.id, viagem.id)

                salva = await servico.cadastrar(dona.id, viagem.id)
                assert salva.id_da_viagem == viagem.id
                assert await servico.existe(dona.id, viagem.id) is True
                assert await servico.existe(outra.id, viagem.id) is False
                with pytest.raises(Conflito):
                    await servico.cadastrar(dona.id, viagem.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, salva.id)

                mensagens = (
                    await sessao.execute(text("SELECT count(*) FROM mensagens"))
                ).scalar_one()
                assert mensagens == 0

                await servico.excluir(dona.id, viagem.id, salva.id)
                assert await servico.buscar_da_viagem(dona.id, viagem.id) is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(dona.id, viagem.id, salva.id)
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
