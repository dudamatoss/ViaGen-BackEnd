"""Grava destinos no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.destino import AtualizacaoDeDestino, CadastroDeDestino, ReordenacaoDeDestinos
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.lugar import Lugar
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.lugar import LugarRepository
from app.servicos.destino import DestinoServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco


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
        data_de_inicio=date(2026, 12, 1),
        faixa_de_orcamento="ate_3000",
    )


def test_ordem_lugar_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar_contas(identificadores: list[uuid.UUID]) -> None:
        async with fabrica() as sessao:
            contas = UsuarioServico(sessao)
            for identificador in identificadores:
                if await contas.existe(identificador, identificador):
                    await contas.excluir(identificador, identificador)

    async def limpar_lugares(identificadores: list[uuid.UUID]) -> None:
        async with fabrica() as sessao:
            lugares = LugarRepository(sessao)
            for identificador in identificadores:
                await lugares.excluir(identificador)
            await sessao.commit()

    async def executar() -> None:
        contas_criadas: list[uuid.UUID] = []
        lugares_criados: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("destino-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("destino-outra@exemplo.com"))
                contas_criadas.extend((dona.id, outra.id))
                viagens = ViagemServico(sessao)
                viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                outra_viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                viagem_alheia = await viagens.cadastrar(outra.id, outra.id, _pedido())
                servico = DestinoServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        uuid.uuid4(),
                        CadastroDeDestino(nome_destino="Paris"),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        outra.id,
                        viagem.id,
                        CadastroDeDestino(nome_destino="Paris"),
                    )

                primeiro = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(nome_destino="Paris, Londres"),
                )
                assert primeiro.ordem_do_destino == 1
                assert primeiro.id_lugar is None
                segundo = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(nome_destino="Roma"),
                )
                assert segundo.ordem_do_destino == 2
                isolado = await servico.cadastrar(
                    dona.id,
                    outra_viagem.id,
                    CadastroDeDestino(nome_destino="Lisboa"),
                )
                assert isolado.ordem_do_destino == 1

                lugar = Lugar(
                    id_google=f"lugar-teste-{uuid.uuid4()}",
                    nome_do_lugar="Paris",
                    tipo_busca="busca_de_texto_no_google",
                )
                await LugarRepository(sessao).adicionar(lugar)
                lugar_id = lugar.id
                await sessao.commit()
                lugares_criados.append(lugar_id)

                com_lugar = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(nome_destino="Paris", id_lugar=lugar_id),
                )
                assert com_lugar.id_lugar == lugar_id
                assert com_lugar.ordem_do_destino == 3
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        CadastroDeDestino(nome_destino="Lyon", id_lugar=uuid.uuid4()),
                    )

                listados = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.nome_destino for item in listados] == [
                    "Paris, Londres",
                    "Roma",
                    "Paris",
                ]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.listar(outra.id, viagem.id, limite=10)
                assert await servico.pertence(dona.id, viagem.id, isolado.id) is False
                assert await servico.pertence(outra.id, viagem_alheia.id, primeiro.id) is False

                atualizado = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    segundo.id,
                    AtualizacaoDeDestino(nome_destino="Roma capital"),
                )
                assert atualizado.ordem_do_destino == 2
                assert atualizado.id_lugar is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        dona.id,
                        outra_viagem.id,
                        segundo.id,
                        AtualizacaoDeDestino(nome_destino="Nao deve gravar"),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(outra.id, viagem.id, primeiro.id)

                reordenados = await servico.reordenar(
                    dona.id,
                    viagem.id,
                    ReordenacaoDeDestinos(ids=[segundo.id, com_lugar.id, primeiro.id]),
                )
                assert [item.nome_destino for item in reordenados] == [
                    "Roma capital",
                    "Paris",
                    "Paris, Londres",
                ]
                assert [item.ordem_do_destino for item in reordenados] == [1, 2, 3]

                await servico.excluir(dona.id, viagem.id, segundo.id)
                restantes = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.nome_destino for item in restantes] == ["Paris", "Paris, Londres"]
                assert [item.ordem_do_destino for item in restantes] == [1, 2]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(dona.id, outra_viagem.id, com_lugar.id)

                quantidade = (
                    await sessao.execute(text("SELECT count(*) FROM lugares"))
                ).scalar_one()
                assert quantidade == 1
        finally:
            await limpar_contas(contas_criadas)
            await limpar_lugares(lugares_criados)
            await motor.dispose()

    asyncio.run(executar())
