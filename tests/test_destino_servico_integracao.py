"""Grava destinos no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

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


def test_ordem_lugar_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar_contas(identificadores: list[uuid.UUID]) -> None:
        async with fabrica() as sessao:
            contas = UsuarioServico(sessao)
            for identificador in identificadores:
                if await contas.existe(identificador, identificador):
                    await excluir_conta_de_teste(sessao, identificador)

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
                assert primeiro.pais is None
                assert primeiro.sigla_do_pais is None
                assert primeiro.cidade is None
                assert primeiro.id_google_cidade is None
                assert primeiro.quantidade_de_dias is None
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


def test_permanencia_e_autorizacao_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar() -> None:
        contas_criadas: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("destino-permanencia@exemplo.com"))
                outra = await contas.cadastrar(_conta("destino-permanencia-alheia@exemplo.com"))
                contas_criadas.extend((dona.id, outra.id))
                viagens = ViagemServico(sessao)
                viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                servico = DestinoServico(sessao)
                lugares_antes = (
                    await sessao.execute(text("SELECT count(*) FROM lugares"))
                ).scalar_one()

                antigo = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(nome_destino="Lisboa"),
                )
                completo = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(
                        nome_destino="Roma",
                        pais="Itália",
                        sigla_do_pais="it",
                        cidade="Roma",
                        id_google_cidade="ChIJpermanencia",
                        quantidade_de_dias=5,
                    ),
                )

                assert antigo.ordem_do_destino == 1
                assert antigo.cidade is None
                assert antigo.pontos == []
                assert completo.ordem_do_destino == 2
                assert completo.nome_destino == "Roma"
                assert completo.pais == "Itália"
                assert completo.sigla_do_pais == "IT"
                assert completo.cidade == "Roma"
                assert completo.id_google_cidade == "ChIJpermanencia"
                assert completo.quantidade_de_dias == 5
                assert completo.id_lugar is None

                consultado = await servico.buscar(dona.id, viagem.id, completo.id)
                assert consultado.id_google_cidade == "ChIJpermanencia"
                assert consultado.id_lugar is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, completo.id)

                parcial = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    completo.id,
                    AtualizacaoDeDestino(quantidade_de_dias=4),
                )
                assert parcial.quantidade_de_dias == 4
                assert parcial.pais == "Itália"
                assert parcial.cidade == "Roma"
                assert parcial.id_google_cidade == "ChIJpermanencia"
                assert parcial.nome_destino == "Roma"
                assert parcial.ordem_do_destino == 2

                listados = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.nome_destino for item in listados] == ["Lisboa", "Roma"]
                assert [item.ordem_do_destino for item in listados] == [1, 2]
                assert listados[1].id_google_cidade == "ChIJpermanencia"
                lugares_depois = (
                    await sessao.execute(text("SELECT count(*) FROM lugares"))
                ).scalar_one()
                assert lugares_depois == lugares_antes
        finally:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                for identificador in contas_criadas:
                    if await contas.existe(identificador, identificador):
                        await excluir_conta_de_teste(sessao, identificador)
            await motor.dispose()

    asyncio.run(executar())


def test_pontos_ficam_no_destino_certo_e_a_troca_remove_um():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    contas_criadas: list[uuid.UUID] = []

    async def executar() -> None:
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("pontos-dona@exemplo.com"))
                contas_criadas.append(dona.id)
                viagem = await ViagemServico(sessao).cadastrar(
                    dona.id,
                    dona.id,
                    _pedido(),
                )
                servico = DestinoServico(sessao)
                lugares_antes = (
                    await sessao.execute(text("SELECT count(*) FROM lugares"))
                ).scalar_one()
                roma = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(
                        nome_destino="Roma",
                        pais="Itália",
                        sigla_do_pais="IT",
                        cidade="Roma",
                        id_google_cidade="ChIJroma",
                        quantidade_de_dias=3,
                        pontos=[
                            {
                                "nome": "Coliseu",
                                "id_google": "ChIJcoliseu",
                                "cidade": "Roma",
                                "pais": "Itália",
                            },
                            {"nome": "Fontana di Trevi", "id_google": "ChIJfontana"},
                        ],
                    ),
                )
                paris = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(
                        nome_destino="Paris",
                        pais="França",
                        sigla_do_pais="FR",
                        cidade="Paris",
                        id_google_cidade="ChIJparis",
                        quantidade_de_dias=2,
                        pontos=[{"nome": "Louvre", "id_google": "ChIJlouvre"}],
                    ),
                )

                assert [ponto.nome for ponto in roma.pontos] == [
                    "Coliseu",
                    "Fontana di Trevi",
                ]
                assert [ponto.ordem for ponto in roma.pontos] == [1, 2]
                assert roma.pontos[0].id_google == "ChIJcoliseu"
                assert paris.pontos[0].id_google == "ChIJlouvre"
                assert paris.ordem_do_destino == 2
                lugares_depois = (
                    await sessao.execute(text("SELECT count(*) FROM lugares"))
                ).scalar_one()
                assert lugares_depois == lugares_antes

                consultados = await servico.listar(dona.id, viagem.id, limite=10)
                assert [item.pontos[0].id_google for item in consultados] == [
                    "ChIJcoliseu",
                    "ChIJlouvre",
                ]

                restante = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    roma.id,
                    AtualizacaoDeDestino(
                        pontos=[{"nome": "Fontana di Trevi", "id_google": "ChIJfontana"}]
                    ),
                )
                assert [ponto.id_google for ponto in restante.pontos] == ["ChIJfontana"]
                assert restante.cidade == "Roma"
                paris_lido = await servico.buscar(dona.id, viagem.id, paris.id)
                assert paris_lido.pontos[0].id_google == "ChIJlouvre"

                await servico.excluir(dona.id, viagem.id, roma.id)
                restantes = (
                    await sessao.execute(text("SELECT count(*) FROM pontos_destino"))
                ).scalar_one()
                assert restantes == 1
        finally:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                for identificador in contas_criadas:
                    if await contas.existe(identificador, identificador):
                        await excluir_conta_de_teste(sessao, identificador)
            await motor.dispose()

    asyncio.run(executar())
