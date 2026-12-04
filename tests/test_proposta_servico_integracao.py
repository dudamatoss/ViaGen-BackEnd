"""Grava propostas no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.proposta import AtualizacaoDeProposta, CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.dia_roteiro import DiaRoteiro
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.dia_roteiro import DiaRoteiroRepository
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


def _versao(**alteracoes) -> CadastroDeProposta:
    dados = {
        "data_inicio": INICIO,
        "quantidade_de_dias": 4,
    }
    dados.update(alteracoes)
    return CadastroDeProposta(**dados)


def test_historico_e_uma_unica_proposta_atual_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("proposta-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("proposta-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagens = ViagemServico(sessao)
                viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                outra_viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                servico = PropostaServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(dona.id, uuid.uuid4(), _versao())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(outra.id, viagem.id, _versao())

                primeira = await servico.cadastrar(dona.id, viagem.id, _versao())
                assert primeira.numero_da_proposta == 1
                assert primeira.status_exibicao == "rascunho"
                assert primeira.atual is False
                assert await servico.buscar_atual(dona.id, viagem.id) is None

                segunda = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    _versao(status_exibicao="aprovado"),
                )
                terceira = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    _versao(status_exibicao="aprovado_com_ressalvas"),
                )
                assert [segunda.numero_da_proposta, terceira.numero_da_proposta] == [2, 3]
                assert segunda.atual is False
                assert terceira.atual is False

                with pytest.raises(Conflito):
                    await servico.definir_atual(dona.id, viagem.id, primeira.id)
                assert await servico.buscar_atual(dona.id, viagem.id) is None

                await servico.definir_atual(dona.id, viagem.id, segunda.id)
                await servico.definir_atual(dona.id, viagem.id, terceira.id)
                atual = await servico.buscar_atual(dona.id, viagem.id)
                assert atual is not None
                assert atual.id == terceira.id
                guardada = await servico.buscar(dona.id, viagem.id, segunda.id)
                assert guardada.atual is False
                assert guardada.numero_da_proposta == 2
                quantidade = (
                    await sessao.execute(
                        text(
                            "SELECT count(*) FROM propostas "
                            "WHERE id_da_viagem = :id AND atual"
                        ),
                        {"id": viagem.id},
                    )
                ).scalar_one()
                assert quantidade == 1

                with pytest.raises(Conflito):
                    await servico.atualizar(
                        dona.id,
                        viagem.id,
                        terceira.id,
                        AtualizacaoDeProposta(
                            data_inicio=INICIO,
                            quantidade_de_dias=4,
                            status_exibicao="bloqueado",
                        ),
                    )
                assert (await servico.buscar(dona.id, viagem.id, terceira.id)).status_exibicao == (
                    "aprovado_com_ressalvas"
                )

                listadas = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.numero_da_proposta for item in listadas] == [1, 2, 3]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, outra_viagem.id, primeira.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.listar(outra.id, viagem.id, limite=10)
                assert await servico.pertence(outra.id, viagem.id, primeira.id) is False

                dia = DiaRoteiro(
                    id_proposta=segunda.id,
                    numero_do_dia=1,
                    data_dia=INICIO,
                    titulo_do_dia="Chegada",
                )
                await DiaRoteiroRepository(sessao).adicionar(dia)
                detalhe = await servico.detalhar(dona.id, viagem.id, segunda.id)
                assert [item.titulo_do_dia for item in detalhe.dias] == ["Chegada"]
                assert (await servico.detalhar(dona.id, viagem.id, primeira.id)).dias == []

                await servico.excluir(dona.id, viagem.id, primeira.id)
                restantes = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.numero_da_proposta for item in restantes] == [2, 3]
                assert (await servico.buscar_atual(dona.id, viagem.id)).id == terceira.id
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
