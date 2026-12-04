"""Grava paradas no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.parada import CadastroDeParada
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.lugar import Lugar
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.lugar import LugarRepository
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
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


def test_lugar_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    inicio = INICIO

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
                dona = await contas.cadastrar(_conta("parada-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("parada-outra@exemplo.com"))
                contas_criadas.extend((dona.id, outra.id))
                viagens = ViagemServico(sessao)
                viagem = await viagens.cadastrar(dona.id, dona.id, _pedido())
                propostas = PropostaServico(sessao)
                proposta = await propostas.cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=4),
                )
                dias = DiaRoteiroServico(sessao)
                dia = await dias.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio),
                )
                servico = ParadaServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        uuid.uuid4(),
                        CadastroDeParada(
                            ordem_no_dia=1,
                            nome_da_parada="Museu",
                            cidade="Paris",
                            pais="França",
                        ),
                    )

                sem_lugar = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeParada(
                        ordem_no_dia=2,
                        nome_da_parada="Café",
                        cidade="Paris",
                        pais="França",
                    ),
                )
                assert sem_lugar.id_lugar is None
                assert sem_lugar.horario_visita == "ainda_nao_verificado"
                assert sem_lugar.ordem_no_dia == 2

                lugar = Lugar(
                    id_google=f"lugar-teste-{uuid.uuid4()}",
                    nome_do_lugar="Louvre",
                    tipo_busca="busca_de_texto_no_google",
                )
                await LugarRepository(sessao).adicionar(lugar)
                lugar_id = lugar.id
                await sessao.commit()
                lugares_criados.append(lugar_id)

                com_lugar = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeParada(
                        ordem_no_dia=1,
                        nome_da_parada="Louvre",
                        cidade="Paris",
                        pais="França",
                        id_lugar=lugar_id,
                    ),
                )
                assert com_lugar.id_lugar == lugar_id
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        dia.id,
                        CadastroDeParada(
                            ordem_no_dia=3,
                            nome_da_parada="Ausente",
                            cidade="Paris",
                            pais="França",
                            id_lugar=uuid.uuid4(),
                        ),
                    )

                listadas = await servico.listar(dona.id, viagem.id, proposta.id, dia.id, limite=10)
                assert [item.ordem_no_dia for item in listadas] == [1, 2]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, proposta.id, dia.id, com_lugar.id)
                assert (
                    await servico.pertence(outra.id, viagem.id, proposta.id, dia.id, com_lugar.id)
                    is False
                )

                trajetos = (await sessao.execute(text("SELECT count(*) FROM trajetos"))).scalar_one()
                assert trajetos == 0
                await servico.excluir(dona.id, viagem.id, proposta.id, dia.id, sem_lugar.id)
                restantes = await servico.listar(dona.id, viagem.id, proposta.id, dia.id, limite=10)
                assert [item.id for item in restantes] == [com_lugar.id]
        finally:
            await limpar_contas(contas_criadas)
            await limpar_lugares(lugares_criados)
            await motor.dispose()

    asyncio.run(executar())
