"""Grava dias no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.dia_roteiro import DiaRoteiroServico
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


def test_data_da_proposta_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    inicio = INICIO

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
                dona = await contas.cadastrar(_conta("dia-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("dia-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagens = ViagemServico(sessao)
                viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                outra_viagem = await viagens.cadastrar(outra.id, outra.id, _pedido())
                propostas = PropostaServico(sessao)
                proposta = await propostas.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=4),
                )
                proposta_alheia = await propostas.cadastrar(
                    outra.id,
                    outra_viagem.id,
                    CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=4),
                )
                servico = DiaRoteiroServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        uuid.uuid4(),
                        CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio),
                    )
                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        CadastroDeDiaRoteiro(
                            numero_do_dia=2,
                            data_dia=inicio,
                        ),
                    )

                segundo = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    CadastroDeDiaRoteiro(
                        numero_do_dia=2,
                        data_dia=inicio + timedelta(days=1),
                        titulo_do_dia="Passeio",
                    ),
                )
                assert segundo.data_dia == INICIO + timedelta(days=1)
                primeiro = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio, titulo_do_dia="Chegada"),
                )
                listados = await servico.listar(dona.id, viagem.id, proposta.id, limite=10)
                assert [item.numero_do_dia for item in listados] == [1, 2]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, proposta.id, primeiro.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, outra_viagem.id, proposta_alheia.id, primeiro.id)
                assert await servico.pertence(outra.id, viagem.id, proposta.id, primeiro.id) is False

                await servico.excluir(dona.id, viagem.id, proposta.id, segundo.id)
                restantes = await servico.listar(dona.id, viagem.id, proposta.id, limite=10)
                assert [item.id for item in restantes] == [primeiro.id]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(dona.id, viagem.id, proposta.id, segundo.id)
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
