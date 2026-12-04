"""Grava trajetos no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from pydantic import ValidationError

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.parada import CadastroDeParada
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.trajeto import CadastroDeTrajeto
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.trajeto import TrajetoServico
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


def _parada(ordem: int, nome: str) -> CadastroDeParada:
    return CadastroDeParada(
        ordem_no_dia=ordem,
        nome_da_parada=nome,
        cidade="Paris",
        pais="França",
    )


def test_sequencia_e_isolamento_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("trajeto-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("trajeto-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                proposta = await PropostaServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=4),
                )
                dia = await DiaRoteiroServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio),
                )
                paradas = ParadaServico(sessao)
                primeira = await paradas.cadastrar(
                    dona.id, viagem.id, proposta.id, dia.id, _parada(1, "Museu")
                )
                segunda = await paradas.cadastrar(
                    dona.id, viagem.id, proposta.id, dia.id, _parada(2, "Café")
                )
                terceira = await paradas.cadastrar(
                    dona.id, viagem.id, proposta.id, dia.id, _parada(3, "Parque")
                )
                servico = TrajetoServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        dia.id,
                        CadastroDeTrajeto(id_saida=primeira.id, id_chegada=uuid.uuid4()),
                    )
                with pytest.raises(ValidationError):
                    CadastroDeTrajeto(id_saida=primeira.id, id_chegada=primeira.id)
                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        dia.id,
                        CadastroDeTrajeto(id_saida=primeira.id, id_chegada=terceira.id),
                    )

                salvo = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeTrajeto(
                        id_saida=primeira.id,
                        id_chegada=segunda.id,
                        transporte="a pé",
                        distancia_em_metros=400,
                    ),
                )
                assert salvo.servico == "rotas_do_google"
                assert salvo.data_calculo is None
                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        dia.id,
                        CadastroDeTrajeto(id_saida=primeira.id, id_chegada=segunda.id),
                    )

                por_saida = await servico.listar_por_saida(
                    dona.id, viagem.id, proposta.id, dia.id, primeira.id
                )
                por_chegada = await servico.listar_por_chegada(
                    dona.id, viagem.id, proposta.id, dia.id, segunda.id
                )
                assert [item.id for item in por_saida] == [salvo.id]
                assert [item.id for item in por_chegada] == [salvo.id]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, proposta.id, dia.id, salvo.id)

                await servico.excluir(dona.id, viagem.id, proposta.id, dia.id, salvo.id)
                assert (
                    await servico.listar_por_saida(
                        dona.id, viagem.id, proposta.id, dia.id, primeira.id
                    )
                    == []
                )
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
