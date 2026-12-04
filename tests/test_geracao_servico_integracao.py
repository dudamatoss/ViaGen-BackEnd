"""Grava gerações no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.geracao import AtualizacaoDeGeracao, CadastroDeGeracao
from app.esquemas.mensagem import CadastroDeMensagem
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.chamada_ia import ChamadaIA
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.chamada_ia import ChamadaIARepository
from app.servicos.conversa import ConversaServico
from app.servicos.geracao import GeracaoServico
from app.servicos.mensagem import MensagemServico
from app.servicos.proposta import PropostaServico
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


def test_vinculos_unicidade_e_cascata_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("geracao-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("geracao-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                conversa = await ConversaServico(sessao).cadastrar(dona.id, viagem.id)
                mensagem = await MensagemServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    conversa.id,
                    CadastroDeMensagem(quem_escreveu="usuario", texto_da_mensagem="Ajuste o dia"),
                )
                proposta = await PropostaServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=INICIO, quantidade_de_dias=4),
                )
                servico = GeracaoServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(dona.id, uuid.uuid4(), CadastroDeGeracao(origem="planejamento_inicial"))
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        CadastroDeGeracao(origem="ajuste_do_assistente", id_mensagem=uuid.uuid4()),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        CadastroDeGeracao(
                            origem="planejamento_inicial",
                            id_proposta_gerada=uuid.uuid4(),
                        ),
                    )

                salva = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeGeracao(
                        origem="ajuste_do_assistente",
                        id_mensagem=mensagem.id,
                        id_proposta_gerada=proposta.id,
                    ),
                )
                assert salva.status_geracao == "pendente"
                atual_da_proposta = (
                    await sessao.execute(
                        text("SELECT atual FROM propostas WHERE id = :id"),
                        {"id": proposta.id},
                    )
                ).scalar_one()
                assert atual_da_proposta is False

                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        CadastroDeGeracao(
                            origem="planejamento_inicial",
                            id_proposta_gerada=proposta.id,
                        ),
                    )

                concluida = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    salva.id,
                    AtualizacaoDeGeracao(status_geracao="concluida"),
                )
                assert concluida.id_proposta_gerada is None
                assert concluida.id_mensagem is None
                assert concluida.origem == "ajuste_do_assistente"

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, salva.id)

                chamada = ChamadaIA(
                    id_geracao=salva.id,
                    ordem_da_chamada=1,
                    fornecedor="openai",
                    modelo="modelo-de-teste",
                    motivo="gerar_roteiro",
                    resultado="concluida",
                    data_inicio=datetime(2026, 10, 30, tzinfo=timezone.utc),
                )
                await ChamadaIARepository(sessao).adicionar(chamada)
                await sessao.commit()

                listadas = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.id for item in listadas] == [salva.id]

                await servico.excluir(dona.id, viagem.id, salva.id)
                chamadas = (
                    await sessao.execute(text("SELECT count(*) FROM chamadas_ia"))
                ).scalar_one()
                propostas = (
                    await sessao.execute(text("SELECT count(*) FROM propostas"))
                ).scalar_one()
                mensagens = (
                    await sessao.execute(text("SELECT count(*) FROM mensagens"))
                ).scalar_one()
                assert chamadas == 0
                assert propostas == 1
                assert mensagens == 1
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, viagem.id, salva.id)
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
