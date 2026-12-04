"""Grava avisos no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.aviso_roteiro import AtualizacaoDeAvisoRoteiro, CadastroDeAvisoRoteiro
from app.esquemas.chamada_ia import CadastroDeChamadaIA
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.geracao import CadastroDeGeracao
from app.esquemas.parada import CadastroDeParada
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.aviso_roteiro import AvisoRoteiroServico
from app.servicos.chamada_ia import ChamadaIAServico
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.geracao import GeracaoServico
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco
from tests.apoio_de_conta import excluir_conta_de_teste

# Relativa a hoje: a criação de viagem só aceita data de início a partir de ontem (datas fixas venciam).
INICIO = date.today() + timedelta(days=30)

registrar_modelos()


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


def _aviso(**alteracoes) -> CadastroDeAvisoRoteiro:
    dados = {
        "conferencia": "formato",
        "decisao": "mostrar_com_aviso",
        "problema": "formato_incompleto",
        "mensagem": "Falta um dia no roteiro.",
    }
    dados.update(alteracoes)
    return CadastroDeAvisoRoteiro(**dados)


def test_posse_vinculos_e_exclusao_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("aviso-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("aviso-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                proposta = await PropostaServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=INICIO, quantidade_de_dias=4),
                )
                geracao = await GeracaoServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeGeracao(origem="planejamento_inicial"),
                )
                chamada = await ChamadaIAServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    geracao.id,
                    CadastroDeChamadaIA(
                        ordem_da_chamada=1,
                        fornecedor="openai",
                        modelo="modelo-gravado",
                        motivo="gerar_roteiro",
                        resultado="concluida",
                        data_inicio=datetime(2026, 10, 30, 12, tzinfo=timezone.utc),
                    ),
                )
                dia = await DiaRoteiroServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=INICIO),
                )
                parada = await ParadaServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeParada(
                        ordem_no_dia=1,
                        nome_da_parada="Museu",
                        cidade="São Paulo",
                        pais="Brasil",
                    ),
                )
                servico = AvisoRoteiroServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(outra.id, viagem.id, proposta.id, _aviso())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(dona.id, viagem.id, uuid.uuid4(), _aviso())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        _aviso(id_chamada=uuid.uuid4()),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        dona.id,
                        viagem.id,
                        proposta.id,
                        _aviso(id_parada=uuid.uuid4()),
                    )

                solto = await servico.cadastrar(dona.id, viagem.id, proposta.id, _aviso())
                assert solto.id_chamada is None
                assert solto.id_parada is None
                assert solto.data_criacao is not None
                com_chamada = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    _aviso(
                        conferencia="trajeto",
                        problema="sem_tempo",
                        mensagem="Não dá tempo de ir.",
                        id_chamada=chamada.id,
                    ),
                )
                com_parada = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    _aviso(
                        conferencia="lugar",
                        decisao="nao_mostrar",
                        problema="lugar_ausente",
                        mensagem="O lugar não foi reconhecido.",
                        id_parada=parada.id,
                    ),
                )
                pagina = await servico.listar(dona.id, viagem.id, proposta.id, limite=10)
                assert {item.id for item in pagina} == {solto.id, com_chamada.id, com_parada.id}
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, proposta.id, solto.id)

                atualizado = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    com_chamada.id,
                    AtualizacaoDeAvisoRoteiro(
                        conferencia="trajeto",
                        decisao="nao_mostrar",
                        problema="sem_tempo",
                        mensagem="O deslocamento não cabe no dia.",
                        id_chamada=chamada.id,
                    ),
                )
                assert atualizado.id_proposta == proposta.id
                assert atualizado.id_chamada == chamada.id
                assert atualizado.data_criacao == com_chamada.data_criacao
                assert atualizado.decisao == "nao_mostrar"

                await ChamadaIAServico(sessao).excluir(dona.id, viagem.id, geracao.id, chamada.id)
                id_chamada = (
                    await sessao.execute(
                        text("SELECT id_chamada FROM avisos_roteiro WHERE id = :id"),
                        {"id": com_chamada.id},
                    )
                ).scalar_one()
                assert id_chamada is None

                await ParadaServico(sessao).excluir(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    parada.id,
                )
                avisos_da_parada = (
                    await sessao.execute(
                        text("SELECT count(*) FROM avisos_roteiro WHERE id = :id"),
                        {"id": com_parada.id},
                    )
                ).scalar_one()
                assert avisos_da_parada == 0

                await servico.excluir(dona.id, viagem.id, proposta.id, solto.id)
                proposta_restante = await PropostaServico(sessao).buscar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                )
                assert proposta_restante.id == proposta.id
                conservado = await servico.buscar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    com_chamada.id,
                )
                assert conservado.id_chamada is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, viagem.id, proposta.id, solto.id)
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
