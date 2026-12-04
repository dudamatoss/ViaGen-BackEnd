"""Grava chamadas no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.chamada_ia import AtualizacaoDeChamadaIA, CadastroDeChamadaIA
from app.esquemas.geracao import CadastroDeGeracao
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.aviso_roteiro import AvisoRoteiro
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.repositorios.aviso_roteiro import AvisoRoteiroRepository
from app.servicos.chamada_ia import ChamadaIAServico
from app.servicos.geracao import GeracaoServico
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


def _chamada(**alteracoes) -> CadastroDeChamadaIA:
    dados = {
        "ordem_da_chamada": 1,
        "fornecedor": "openai",
        "modelo": "modelo-gravado",
        "motivo": "gerar_roteiro",
        "resultado": "falhou",
        "codigo_erro": "tempo_esgotado",
        "data_inicio": datetime(2026, 10, 30, 12, tzinfo=timezone.utc),
    }
    dados.update(alteracoes)
    return CadastroDeChamadaIA(**dados)


def test_posse_consumo_unicidade_e_aviso_no_banco_isolado():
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
                dona = await contas.cadastrar(_conta("chamada-dona@exemplo.com"))
                outra = await contas.cadastrar(_conta("chamada-outra@exemplo.com"))
                criadas.extend((dona.id, outra.id))
                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                geracao = await GeracaoServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeGeracao(origem="planejamento_inicial"),
                )
                proposta = await PropostaServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeProposta(data_inicio=INICIO, quantidade_de_dias=4),
                )
                servico = ChamadaIAServico(sessao)

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(outra.id, viagem.id, geracao.id, _chamada())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(dona.id, viagem.id, uuid.uuid4(), _chamada())

                primeira = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    geracao.id,
                    _chamada(ordem_da_chamada=1),
                )
                segunda = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    geracao.id,
                    _chamada(
                        ordem_da_chamada=2,
                        motivo="corrigir_roteiro",
                        data_inicio=datetime(2026, 10, 30, 12, 5, tzinfo=timezone.utc),
                    ),
                )
                fim = datetime(2026, 10, 30, 12, 6, tzinfo=timezone.utc)
                atualizada = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    geracao.id,
                    segunda.id,
                    AtualizacaoDeChamadaIA(
                        resultado="concluida",
                        texto_enviado_para_ia=30,
                        texto_reusado=4,
                        texto_resposta=12,
                        custo_dolar=Decimal("0.020000"),
                        data_fim=fim,
                    ),
                )
                assert atualizada.resultado == "concluida"
                assert atualizada.fornecedor == "openai"
                assert atualizada.ordem_da_chamada == 2
                assert atualizada.motivo == "corrigir_roteiro"
                assert atualizada.codigo_erro is None
                assert atualizada.custo_dolar == Decimal("0.020000")

                encontrada = await servico.buscar(dona.id, viagem.id, geracao.id, primeira.id)
                assert encontrada.resultado == "falhou"
                pagina = await servico.listar(dona.id, viagem.id, geracao.id, limite=10)
                assert [item.ordem_da_chamada for item in pagina] == [1, 2]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(outra.id, viagem.id, geracao.id, primeira.id)

                aviso = AvisoRoteiro(
                    id_proposta=proposta.id,
                    id_chamada=segunda.id,
                    conferencia="formato",
                    decisao="mostrar_com_aviso",
                    problema="formato_incompleto",
                    mensagem="Falta um dia no roteiro.",
                )
                await AvisoRoteiroRepository(sessao).adicionar(aviso)
                await sessao.commit()

            async with fabrica() as isolada:
                with pytest.raises(IntegrityError):
                    await ChamadaIAServico(isolada).cadastrar(
                        dona.id,
                        viagem.id,
                        geracao.id,
                        _chamada(ordem_da_chamada=1),
                    )

            async with fabrica() as sessao:
                servico = ChamadaIAServico(sessao)
                await servico.excluir(dona.id, viagem.id, geracao.id, segunda.id)
                id_chamada = (
                    await sessao.execute(
                        text("SELECT id_chamada FROM avisos_roteiro WHERE id = :id"),
                        {"id": aviso.id},
                    )
                ).scalar_one()
                assert id_chamada is None
                restante = await servico.buscar(dona.id, viagem.id, geracao.id, primeira.id)
                assert restante.ordem_da_chamada == 1
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(dona.id, viagem.id, geracao.id, segunda.id)
        finally:
            await limpar(criadas)
            await motor.dispose()

    asyncio.run(executar())
