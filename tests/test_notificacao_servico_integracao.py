"""Grava interruptores no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.notificacao import AtualizacaoDeNotificacao, CadastroDeNotificacao
from app.esquemas.usuario import CadastroDeUsuario
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.notificacao import NotificacaoServico
from app.servicos.usuario import UsuarioServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco
from tests.apoio_de_conta import excluir_conta_de_teste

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


def test_interruptores_duplicidade_e_isolamento_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(identificador: uuid.UUID | None) -> None:
        if identificador is None:
            return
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
                        email="notificacao@exemplo.com",
                        senha="segredo-de-teste",
                        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
                    )
                )
                criada_id = criada.id
                servico = NotificacaoServico(sessao)
                assert await servico.buscar(criada.id, criada.id) is None
                assert await servico.listar(criada.id, criada.id) == []

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(uuid.uuid4(), criada.id, CadastroDeNotificacao())
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(criada.id, uuid.uuid4(), CadastroDeNotificacao())

                salva = await servico.cadastrar(criada.id, criada.id, CadastroDeNotificacao())
                assert salva.avisa_roteiro is True
                assert salva.avisa_viagem is True
                assert salva.avisa_novidades is False
                assert salva.data_atualizacao is not None

                with pytest.raises(Conflito):
                    await servico.cadastrar(
                        criada.id,
                        criada.id,
                        CadastroDeNotificacao(avisa_novidades=True),
                    )

                atualizada = await servico.atualizar(
                    criada.id,
                    criada.id,
                    AtualizacaoDeNotificacao(
                        avisa_roteiro=False,
                        avisa_viagem=True,
                        avisa_novidades=True,
                    ),
                )
                assert atualizada.avisa_roteiro is False
                assert atualizada.avisa_novidades is True
                assert atualizada.data_atualizacao >= salva.data_atualizacao
                assert [item.avisa_roteiro for item in await servico.listar(criada.id, criada.id)] == [
                    False
                ]
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar(uuid.uuid4(), criada.id)

                await servico.excluir(criada.id, criada.id)
                assert await contas.existe(criada.id, criada.id) is True
                assert await servico.buscar(criada.id, criada.id) is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(criada.id, criada.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        criada.id,
                        criada.id,
                        AtualizacaoDeNotificacao(
                            avisa_roteiro=True,
                            avisa_viagem=True,
                            avisa_novidades=False,
                        ),
                    )
        finally:
            await limpar(criada_id)
            await motor.dispose()

    asyncio.run(executar())
