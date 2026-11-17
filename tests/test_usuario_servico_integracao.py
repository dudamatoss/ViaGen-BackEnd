"""Grava a conta no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.usuario import AtualizacaoDeUsuario, CadastroDeUsuario
from app.modelos.preferencia import Preferencia
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.servicos.usuario import UsuarioServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco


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


def _cadastro(email: str) -> CadastroDeUsuario:
    return CadastroDeUsuario(
        nome_completo="Pessoa de teste",
        email=email,
        senha="segredo-de-teste",
        data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
    )


def test_cadastro_email_e_exclusao_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar(identificador) -> None:
        async with fabrica() as sessao:
            servico = UsuarioServico(sessao)
            if await servico.existe(identificador, identificador):
                await servico.excluir(identificador, identificador, "segredo-de-teste")

    async def executar() -> None:
        criada_id = None
        try:
            async with fabrica() as sessao:
                servico = UsuarioServico(sessao)
                criada = await servico.cadastrar(_cadastro("Pessoa@Exemplo.com"))
                criada_id = criada.id
                with pytest.raises(Conflito):
                    await servico.cadastrar(_cadastro("pessoa@exemplo.com"))
                achada = await servico.buscar_por_email(criada.id, "pessoa@exemplo.com")
                assert achada.id == criada.id
                assert "segredo-de-teste" not in str(achada.model_dump())

                hash_gravado = (
                    await sessao.execute(
                        text("SELECT senha_protegida FROM usuarios WHERE id = :id"),
                        {"id": criada.id},
                    )
                ).scalar_one()
                assert hash_gravado != "segredo-de-teste"
                assert "segredo-de-teste" not in hash_gravado

                with pytest.raises(RecursoNaoEncontrado):
                    await servico.atualizar(
                        criada.id,
                        uuid.uuid4(),
                        AtualizacaoDeUsuario(
                            nome_completo="Outra pessoa",
                            email="outra@exemplo.com",
                        ),
                    )
                nome = (
                    await sessao.execute(
                        text("SELECT nome_completo FROM usuarios WHERE id = :id"),
                        {"id": criada.id},
                    )
                ).scalar_one()
                assert nome == "Pessoa de teste"

                sessao.add(Preferencia(id_do_usuario=criada.id, estilo_de_viagem="cultural"))
                await sessao.commit()
                await servico.excluir(criada.id, criada.id, "segredo-de-teste")
                criada_id = None
                contas = (await sessao.execute(text("SELECT count(*) FROM usuarios"))).scalar_one()
                preferencias = (
                    await sessao.execute(text("SELECT count(*) FROM preferencias"))
                ).scalar_one()
                assert contas == 0
                assert preferencias == 0
        finally:
            if criada_id is not None:
                await limpar(criada_id)
            await motor.dispose()

    asyncio.run(executar())
