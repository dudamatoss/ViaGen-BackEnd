"""Grava preferências no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.preferencia import CadastroDePreferencia
from app.esquemas.usuario import CadastroDeUsuario
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.preferencia import PreferenciaServico
from app.servicos.usuario import UsuarioServico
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


def test_codigos_duplicidade_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(identificador) -> None:
        async with fabrica() as sessao:
            contas = UsuarioServico(sessao)
            if await contas.existe(identificador, identificador):
                await excluir_conta_de_teste(sessao, identificador)

    async def executar() -> None:
        criada_id = None
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                criada = await contas.cadastrar(
                    CadastroDeUsuario(
                        nome_completo="Pessoa de teste",
                        email="preferencia@exemplo.com",
                        senha="segredo-de-teste",
                        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
                    )
                )
                criada_id = criada.id
                servico = PreferenciaServico(sessao)
                assert await servico.buscar(criada.id, criada.id) is None

                salva = await servico.cadastrar(
                    criada.id,
                    criada.id,
                    CadastroDePreferencia(
                        estilo_de_viagem="Econômico",
                        tipo_de_acomodacao="Hotel",
                        interesses="museus",
                    ),
                )
                assert salva.estilo_de_viagem == "economico"
                assert salva.tipo_de_acomodacao == "hotel"

                estilo = (
                    await sessao.execute(
                        text(
                            "SELECT estilo_de_viagem, tipo_de_acomodacao "
                            "FROM preferencias WHERE id_do_usuario = :id"
                        ),
                        {"id": criada.id},
                    )
                ).one()
                assert estilo == ("economico", "hotel")

                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        criada.id,
                        criada.id,
                        CadastroDePreferencia(estilo_de_viagem="cultural"),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(
                        uuid.uuid4(),
                        uuid.uuid4(),
                        CadastroDePreferencia(estilo_de_viagem="luxo"),
                    )
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(uuid.uuid4(), criada.id)

                await excluir_conta_de_teste(sessao, criada.id)
                criada_id = None
                quantidade = (
                    await sessao.execute(text("SELECT count(*) FROM preferencias"))
                ).scalar_one()
                assert quantidade == 0
        finally:
            if criada_id is not None:
                await limpar(criada_id)
            await motor.dispose()

    asyncio.run(executar())
