"""Grava mensagens no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.mensagem import AtualizacaoDeMensagem, CadastroDeMensagem
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.geracao import Geracao
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.geracao import GeracaoRepository
from app.servicos.conversa import ConversaServico
from app.servicos.mensagem import MensagemServico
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


def test_ordem_geracao_e_isolamento_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("mensagem-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("mensagem-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                conversa = await ConversaServico(sessao).cadastrar(dona.id, viagem.id)
                servico = MensagemServico(sessao)

                geracao = Geracao(
                    id_da_viagem=viagem.id,
                    origem="ajuste_do_assistente",
                )
                await GeracaoRepository(sessao).adicionar(geracao)
                await sessao.commit()

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        uuid.uuid4(),
                        CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="Olá"),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        conversa.id,
                        CadastroDeMensagem(
                            quem_escreveu="usuario",
                            texto_da_mensagem="Olá",
                            id_da_geracao=uuid.uuid4(),
                        ),
                    )

                primeira = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    conversa.id,
                    CadastroDeMensagem(
                        quem_escreveu="usuario",
                        texto_da_mensagem="Olá",
                        id_da_geracao=geracao.id,
                    ),
                )
                ligada = (
                    await sessao.execute(
                        text("SELECT id_mensagem FROM geracoes WHERE id = :id"),
                        {"id": geracao.id},
                    )
                ).scalar_one()
                assert ligada == primeira.id
                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        conversa.id,
                        CadastroDeMensagem(
                            quem_escreveu="usuario",
                            texto_da_mensagem="Outra",
                            id_da_geracao=geracao.id,
                        ),
                    )

                segunda = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    conversa.id,
                    CadastroDeMensagem(quem_escreveu="assistente", texto_da_mensagem="Oi"),
                )
                assert [primeira.ordem_da_mensagem, segunda.ordem_da_mensagem] == [1, 2]
                ajustada = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    conversa.id,
                    primeira.id,
                    AtualizacaoDeMensagem(quem_escreveu="usuario", texto_da_mensagem="Olá de novo"),
                )
                assert ajustada.ordem_da_mensagem == 1
                assert ajustada.data_envio == primeira.data_envio
                assert ajustada.texto_da_mensagem == "Olá de novo"

                listadas = await servico.listar(dona.id, viagem.id, conversa.id, limite=10)
                assert [item.quem_escreveu for item in listadas] == ["usuario", "assistente"]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, conversa.id, primeira.id)

                await servico.excluir(dona.id, viagem.id, conversa.id, primeira.id)
                ligada = (
                    await sessao.execute(
                        text("SELECT id_mensagem FROM geracoes WHERE id = :id"),
                        {"id": geracao.id},
                    )
                ).scalar_one()
                assert ligada is None
                restantes = await servico.listar(dona.id, viagem.id, conversa.id, limite=10)
                assert [item.id for item in restantes] == [segunda.id]
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
