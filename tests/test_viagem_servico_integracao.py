"""Grava viagens no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco
from tests.apoio_de_conta import excluir_conta_de_teste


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
        faixa_de_orcamento="até 3.000",
        atracoes="museus",
    )


def test_faixa_isolamento_e_ausencia_de_filhos_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(sessao, contas: UsuarioServico, identificadores: list[uuid.UUID]) -> None:
        for identificador in identificadores:
            if await contas.existe(identificador, identificador):
                await excluir_conta_de_teste(sessao, identificador)

    async def executar() -> None:
        criadas: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("viagem-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("viagem-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                servico = ViagemServico(sessao)

                ausente = uuid.uuid4()
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(ausente, ausente, _pedido())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        dona.id,
                        CadastroDeViagem(
                            local_de_partida="São Paulo",
                            id_lugar_partida=uuid.uuid4(),
                            quantidade_de_dias=4,
                            quantidade_de_viajantes=2,
                            data_de_inicio=date(2026, 12, 1),
                            faixa_de_orcamento="até 3.000",
                        ),
                    )

                salva = await servico.cadastrar(dona.id, dona.id, _pedido())
                assert salva.faixa_de_orcamento == "ate_3000"
                assert salva.moeda == "BRL"
                assert await servico.pertence(dona.id, salva.id, dona.id) is True
                assert await servico.pertence(outra.id, salva.id, dona.id) is False

                linha = (
                    await sessao.execute(
                        text(
                            "SELECT faixa_de_orcamento, moeda "
                            "FROM viagens WHERE id = :id"
                        ),
                        {"id": salva.id},
                    )
                ).one()
                assert linha == ("ate_3000", "BRL")
                for tabela in ("destinos", "propostas", "geracoes", "conversas"):
                    quantidade = (
                        await sessao.execute(text(f"SELECT count(*) FROM {tabela}"))
                    ).scalar_one()
                    assert quantidade == 0

                listadas = await servico.listar(dona.id, dona.id, limite=10, deslocamento=0)
                assert [item.id for item in listadas] == [salva.id]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, salva.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.listar(outra.id, dona.id, limite=10)

                atualizada = await servico.atualizar(
                    dona.id,
                    salva.id,
                    AtualizacaoDeViagem(
                        local_de_partida="Curitiba",
                        quantidade_de_dias=4,
                        quantidade_de_viajantes=2,
                        data_de_inicio=date(2026, 12, 1),
                        faixa_de_orcamento="Ainda não defini",
                    ),
                )
                assert atualizada.local_de_partida == "Curitiba"
                assert atualizada.faixa_de_orcamento == "nao_definido"
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        outra.id,
                        salva.id,
                        AtualizacaoDeViagem(
                            local_de_partida="Rio",
                            quantidade_de_dias=1,
                            quantidade_de_viajantes=1,
                            data_de_inicio=date(2026, 12, 2),
                            faixa_de_orcamento="nao_definido",
                        ),
                    )
                preservada = await servico.buscar(dona.id, salva.id)
                assert preservada.local_de_partida == "Curitiba"

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(outra.id, salva.id)
                await servico.excluir(dona.id, salva.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, salva.id)

                antiga = (
                    await sessao.execute(
                        text(
                            "INSERT INTO viagens ("
                            "id_do_usuario, local_de_partida, quantidade_de_dias, "
                            "quantidade_de_viajantes, data_de_inicio, faixa_de_orcamento"
                            ") VALUES ("
                            ":dono, 'Casa', 2, 1, '2026-11-01', 'ate_3000'"
                            ") RETURNING id"
                        ),
                        {"dono": dona.id},
                    )
                ).scalar_one()
                lida = await servico.buscar(dona.id, antiga)
                assert lida.faixa_de_orcamento == "ate_3000"
                assert lida.orcamento_por_pessoa is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, antiga)
                await servico.excluir(dona.id, antiga)
        finally:
            async with fabrica() as sessao:
                await limpar(sessao, UsuarioServico(sessao), criadas)
            await motor.dispose()

    asyncio.run(executar())


def test_orcamento_personalizado_persiste_e_respeita_o_dono():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(sessao, contas: UsuarioServico, identificadores: list[uuid.UUID]) -> None:
        for identificador in identificadores:
            if await contas.existe(identificador, identificador):
                await excluir_conta_de_teste(sessao, identificador)

    async def executar() -> None:
        criadas: list[uuid.UUID] = []
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta("orcamento-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("orcamento-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                servico = ViagemServico(sessao)
                pedido = CadastroDeViagem(
                    local_de_partida="São Paulo",
                    quantidade_de_dias=4,
                    quantidade_de_viajantes=2,
                    data_de_inicio=date(2026, 12, 1),
                    faixa_de_orcamento="personalizado",
                    orcamento_por_pessoa="1999.99",
                )

                salva = await servico.cadastrar(dona.id, dona.id, pedido)
                assert salva.faixa_de_orcamento == "personalizado"
                assert salva.orcamento_por_pessoa == Decimal("1999.99")
                assert salva.moeda == "BRL"

                linha = (
                    await sessao.execute(
                        text(
                            "SELECT faixa_de_orcamento, orcamento_por_pessoa, moeda "
                            "FROM viagens WHERE id = :id"
                        ),
                        {"id": salva.id},
                    )
                ).one()
                assert linha[0] == "personalizado"
                assert linha[1] == Decimal("1999.99")
                assert linha[2] == "BRL"

                lida = await servico.buscar(dona.id, salva.id)
                assert lida.orcamento_por_pessoa == Decimal("1999.99")
                assert lida.para_json()["orcamento_por_pessoa"] == "1999.99"
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, salva.id)

                faixa = await servico.cadastrar(
                    dona.id,
                    dona.id,
                    CadastroDeViagem(
                        local_de_partida="São Paulo",
                        quantidade_de_dias=4,
                        quantidade_de_viajantes=2,
                        data_de_inicio=date(2026, 12, 1),
                        faixa_de_orcamento="ate_1000",
                    ),
                )
                assert faixa.faixa_de_orcamento == "ate_1000"
                assert faixa.orcamento_por_pessoa is None

                atualizada = await servico.atualizar(
                    dona.id,
                    salva.id,
                    AtualizacaoDeViagem(
                        faixa_de_orcamento="personalizado",
                        orcamento_por_pessoa="2500.10",
                    ),
                )
                assert atualizada.orcamento_por_pessoa == Decimal("2500.10")
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        outra.id,
                        salva.id,
                        AtualizacaoDeViagem(
                            faixa_de_orcamento="personalizado",
                            orcamento_por_pessoa="10.00",
                        ),
                    )
                preservada = await servico.buscar(dona.id, salva.id)
                assert preservada.orcamento_por_pessoa == Decimal("2500.10")

                sem_valor = await servico.atualizar(
                    dona.id,
                    salva.id,
                    AtualizacaoDeViagem(faixa_de_orcamento="acima_10000"),
                )
                assert sem_valor.faixa_de_orcamento == "acima_10000"
                assert sem_valor.orcamento_por_pessoa is None
                assert sem_valor.meio_de_locomocao is None

                for codigo in (
                    "carro",
                    "a_pe",
                    "bicicleta",
                    "transporte_publico",
                    "aplicativo_ou_taxi",
                    "moto",
                    "indeciso",
                ):
                    com_meio = await servico.atualizar(
                        dona.id,
                        salva.id,
                        AtualizacaoDeViagem(meio_de_locomocao=codigo),
                    )
                    assert com_meio.meio_de_locomocao == codigo
                    lido = await servico.buscar(dona.id, salva.id)
                    assert lido.meio_de_locomocao == codigo

                apagado = await servico.atualizar(
                    dona.id,
                    salva.id,
                    AtualizacaoDeViagem(meio_de_locomocao=None),
                )
                assert apagado.meio_de_locomocao is None
                antiga = await servico.buscar(dona.id, salva.id)
                assert antiga.meio_de_locomocao is None
        finally:
            async with fabrica() as sessao:
                await limpar(sessao, UsuarioServico(sessao), criadas)
            await motor.dispose()

    asyncio.run(executar())
