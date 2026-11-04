import asyncio
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.preferencia import (
    AtualizacaoDePreferencia,
    CadastroDePreferencia,
    PreferenciaSaida,
)
from app.modelos.preferencia import Preferencia
from app.persistencia import registrar_modelos
from app.servicos.preferencia import PreferenciaServico

registrar_modelos()


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDePreferencia:
    dados = {
        "estilo_de_viagem": "Econômico",
        "tipo_de_acomodacao": "Hotel",
        "interesses": "museus",
        "destinos_que_quer_evitar": "aeroportos lotados",
    }
    dados.update(alteracoes)
    return CadastroDePreferencia(**dados)


def _preferencia(**alteracoes) -> Preferencia:
    dados = {
        "id_do_usuario": uuid.uuid4(),
        "estilo_de_viagem": "economico",
        "tipo_de_acomodacao": "hotel",
        "interesses": "museus",
        "destinos_que_quer_evitar": "aeroportos lotados",
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Preferencia(**dados)


def _servico() -> tuple[PreferenciaServico, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = PreferenciaServico(sessao)
    usuarios = AsyncMock()
    preferencias = AsyncMock()
    usuarios.existe.return_value = True
    servico._usuarios = usuarios
    servico._preferencias = preferencias
    return servico, sessao, usuarios, preferencias


def test_rotulo_da_tela_vira_codigo_e_valor_fora_da_lista_falha():
    cadastro = _cadastro()
    assert cadastro.estilo_de_viagem == "economico"
    assert cadastro.tipo_de_acomodacao == "hotel"
    assert CadastroDePreferencia(estilo_de_viagem="relaxante").estilo_de_viagem == "relaxante"
    assert CadastroDePreferencia(estilo_de_viagem=None).estilo_de_viagem is None
    assert CadastroDePreferencia(estilo_de_viagem="").estilo_de_viagem is None

    with pytest.raises(ValidationError):
        CadastroDePreferencia(estilo_de_viagem="ECONÔMICO")
    with pytest.raises(ValidationError):
        CadastroDePreferencia(tipo_de_acomodacao="Pousada luxo")


def test_saida_traz_os_codigos_do_banco():
    assert set(PreferenciaSaida.model_fields) == {
        "id_do_usuario",
        "estilo_de_viagem",
        "tipo_de_acomodacao",
        "interesses",
        "destinos_que_quer_evitar",
        "data_atualizacao",
    }


def test_buscar_existente_e_ausente():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.buscar_por_usuario.return_value = _preferencia(id_do_usuario=pessoa)

        saida = await servico.buscar(pessoa, pessoa)
        assert saida is not None
        assert saida.estilo_de_viagem == "economico"
        assert saida.id_do_usuario == pessoa

        preferencias.buscar_por_usuario.return_value = None
        assert await servico.buscar(pessoa, pessoa) is None
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_outra_conta_ou_conta_inexistente_nao_devolve_preferencia():
    async def executar() -> None:
        servico, sessao, usuarios, preferencias = _servico()
        dono = uuid.uuid4()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), dono)
        preferencias.buscar_por_usuario.assert_not_called()

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(dono, dono)
        preferencias.buscar_por_usuario.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_grava_o_codigo_normalizado():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.existe.return_value = False

        async def guardar(preferencia: Preferencia) -> Preferencia:
            preferencia.data_atualizacao = _agora()
            return preferencia

        preferencias.adicionar.side_effect = guardar
        saida = await servico.cadastrar(pessoa, pessoa, _cadastro())
        gravada = preferencias.adicionar.await_args.args[0]

        assert gravada.estilo_de_viagem == "economico"
        assert gravada.tipo_de_acomodacao == "hotel"
        assert saida.interesses == "museus"
        sessao.commit.assert_awaited_once()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_para_conta_inexistente_ou_duplicada_nao_grava():
    async def executar() -> None:
        servico, sessao, usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        usuarios.existe.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(pessoa, pessoa, _cadastro())
        preferencias.adicionar.assert_not_called()

        usuarios.existe.return_value = True
        preferencias.existe.return_value = True
        with pytest.raises(Conflito):
            await servico.cadastrar(pessoa, pessoa, _cadastro())
        preferencias.adicionar.assert_not_called()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), pessoa, _cadastro())
        assert usuarios.existe.await_count == 2
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.existe.return_value = False
        preferencias.adicionar.side_effect = IntegrityError(
            "preferencias",
            {},
            Exception("duplicado"),
        )

        with pytest.raises(IntegrityError):
            await servico.cadastrar(pessoa, pessoa, _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_o_conjunto_e_preserva_o_commit():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        atual = _preferencia(id_do_usuario=pessoa)
        preferencias.buscar_por_usuario.return_value = atual

        saida = await servico.atualizar(
            pessoa,
            pessoa,
            AtualizacaoDePreferencia(
                estilo_de_viagem="Cultural",
                tipo_de_acomodacao="Pousada",
                interesses="praia",
            ),
        )

        assert atual.estilo_de_viagem == "cultural"
        assert atual.tipo_de_acomodacao == "pousada"
        assert atual.interesses == "praia"
        assert atual.destinos_que_quer_evitar == "aeroportos lotados"
        assert saida.destinos_que_quer_evitar == "aeroportos lotados"
        assert atual.data_atualizacao > _agora()
        preferencias.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_ausente_ou_de_outra_conta_nao_grava():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.buscar_por_usuario.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, pessoa, AtualizacaoDePreferencia())

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), pessoa, AtualizacaoDePreferencia())

        preferencias.atualizar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_linha_grava_e_a_ausente_nao():
    async def executar() -> None:
        servico, sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.excluir.return_value = _preferencia(id_do_usuario=pessoa)

        await servico.excluir(pessoa, pessoa)
        preferencias.excluir.assert_awaited_once_with(pessoa)
        sessao.commit.assert_awaited_once()

        preferencias.excluir.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(pessoa, pessoa)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), pessoa)

        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_existe_so_confirma_a_propria_conta():
    async def executar() -> None:
        servico, _sessao, _usuarios, preferencias = _servico()
        pessoa = uuid.uuid4()
        preferencias.existe.return_value = True

        assert await servico.existe(pessoa, pessoa) is True
        assert await servico.existe(uuid.uuid4(), pessoa) is False
        preferencias.existe.assert_awaited_once_with(pessoa)

    asyncio.run(executar())
