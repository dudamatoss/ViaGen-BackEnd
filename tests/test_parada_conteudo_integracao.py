"""Tipo e conteúdo da parada no banco isolado `viagen_auditoria` (migration de 18/11/2026).

Cobre o que os fakes não pegam: o JSONB nulo precisa virar NULL do SQL (não o JSON `null`), as listas
voltam iguais, o CHECK do tipo vale e a parada antiga (campos nulos) continua legível.
"""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.apoio_de_conta import excluir_conta_de_teste
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco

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


def test_tipo_e_conteudo_persistem_e_a_parada_antiga_continua_legivel():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)
    inicio = INICIO

    async def executar() -> None:
        conta_id = None
        try:
            async with fabrica() as sessao:
                dona = await UsuarioServico(sessao).cadastrar(
                    CadastroDeUsuario(
                        nome_completo="Pessoa de teste",
                        email="parada-conteudo@exemplo.com",
                        senha="segredo-de-teste",
                        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
                    )
                )
                conta_id = dona.id
                viagem = await ViagemServico(sessao).cadastrar(
                    dona.id,
                    dona.id,
                    CadastroDeViagem(
                        local_de_partida="São Paulo",
                        quantidade_de_dias=2,
                        quantidade_de_viajantes=1,
                        data_de_inicio=inicio,
                        faixa_de_orcamento="ate_3000",
                    ),
                )
                proposta = await PropostaServico(sessao).cadastrar(
                    dona.id, viagem.id, CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=2)
                )
                dia = await DiaRoteiroServico(sessao).cadastrar(
                    dona.id, viagem.id, proposta.id, CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio)
                )
                servico = ParadaServico(sessao)

                antiga = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeParada(ordem_no_dia=1, nome_da_parada="Museu", cidade="Paris", pais="França"),
                )
                assert (antiga.tipo_da_parada, antiga.atividade_principal, antiga.descricao) == (None, None, None)
                assert antiga.destaques is None and antiga.dicas is None
                nulos = (
                    await sessao.execute(
                        text(
                            "SELECT destaques IS NULL AND dicas IS NULL FROM paradas WHERE id = :i"
                        ),
                        {"i": antiga.id},
                    )
                ).scalar_one()
                assert nulos is True  # SQL NULL, não o JSON 'null' que violaria o CHECK

                nova = await servico.cadastrar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    CadastroDeParada(
                        ordem_no_dia=2,
                        nome_da_parada="Restaurante Exemplo",
                        cidade="Paris",
                        pais="França",
                        tipo_da_parada="restaurante",
                        atividade_principal="Almoçar a cozinha típica",
                        descricao="Casa tradicional do bairro.",
                        destaques=["Cozinha típica", "Terraço"],
                        dicas=["Chegue cedo."],
                    ),
                )
                lida = await servico.buscar(dona.id, viagem.id, proposta.id, dia.id, nova.id)
                assert lida.tipo_da_parada == "restaurante"
                assert lida.destaques == ["Cozinha típica", "Terraço"]
                assert lida.dicas == ["Chegue cedo."]

                # Ausente conserva; nulo apaga.
                conservada = await servico.atualizar(
                    dona.id, viagem.id, proposta.id, dia.id, nova.id, AtualizacaoDeParada(comentario="ok")
                )
                assert conservada.destaques == ["Cozinha típica", "Terraço"]
                apagada = await servico.atualizar(
                    dona.id,
                    viagem.id,
                    proposta.id,
                    dia.id,
                    nova.id,
                    AtualizacaoDeParada(destaques=None, dicas=None, tipo_da_parada=None),
                )
                assert apagada.destaques is None and apagada.dicas is None and apagada.tipo_da_parada is None

                # O banco recusa tipo fora da lista, mesmo se o esquema da API fosse contornado.
                with pytest.raises(IntegrityError):
                    await sessao.execute(
                        text("UPDATE paradas SET tipo_da_parada = 'museu' WHERE id = :i"), {"i": nova.id}
                    )
                await sessao.rollback()
        finally:
            if conta_id is not None:
                async with fabrica() as sessao:
                    await excluir_conta_de_teste(sessao, conta_id)
            await motor.dispose()

    asyncio.run(executar())
