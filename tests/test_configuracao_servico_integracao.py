"""Grava idioma e aparência no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.configuracao import Configuracao as ConfiguracaoDeAmbiente
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.usuario import CadastroDeUsuario
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.configuracao import ConfiguracaoServico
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


def _configuracao() -> ConfiguracaoDeAmbiente:
    return ConfiguracaoDeAmbiente(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
    )


def test_padroes_duplicidade_e_isolamento_no_banco_isolado():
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
                        email="configuracao-conta@exemplo.com",
                        senha="segredo-de-teste",
                        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
                    )
                )
                criada_id = criada.id
                servico = ConfiguracaoServico(sessao)
                assert await servico.buscar(criada.id, criada.id) is None
                assert await servico.buscar_do_usuario(criada.id, criada.id) is None
                assert await servico.existe(criada.id, criada.id) is False

                ausente = uuid.uuid4()
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(ausente, ausente)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.cadastrar(uuid.uuid4(), criada.id)
                with pytest.raises(ValueError):
                    await servico.cadastrar(criada.id, criada.id, idioma="en")

                salva = await servico.cadastrar(criada.id, criada.id)
                assert salva.idioma == "pt-BR"
                assert salva.aparencia_da_tela == "sistema"
                assert salva.data_atualizacao is not None
                assert await servico.existe(criada.id, criada.id) is True
                assert (await servico.buscar_do_usuario(criada.id, criada.id)).id_do_usuario == (
                    criada.id
                )

                with pytest.raises(Conflito):
                    await servico.cadastrar(criada.id, criada.id, aparencia_da_tela="claro")

                atualizada = await servico.atualizar(
                    criada.id,
                    criada.id,
                    idioma="pt-BR",
                    aparencia_da_tela="escuro",
                )
                assert atualizada.aparencia_da_tela == "escuro"
                assert atualizada.data_atualizacao >= salva.data_atualizacao
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        uuid.uuid4(),
                        criada.id,
                        idioma="pt-BR",
                        aparencia_da_tela="claro",
                    )

                await servico.excluir(criada.id, criada.id)
                assert await contas.existe(criada.id, criada.id) is True
                assert await servico.buscar(criada.id, criada.id) is None
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.excluir(criada.id, criada.id)
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        criada.id,
                        criada.id,
                        idioma="pt-BR",
                        aparencia_da_tela="claro",
                    )
        finally:
            await limpar(criada_id)
            await motor.dispose()

    asyncio.run(executar())
