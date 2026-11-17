import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.destino import (
    AtualizacaoDeDestino,
    CadastroDeDestino,
    DestinoSaida,
    ReordenacaoDeDestinos,
)
from app.modelos.destino import Destino
from app.persistencia import registrar_modelos
from app.repositorios.destino import DestinoRepository
from app.servicos.destino import DestinoServico

registrar_modelos()


def _cadastro(**alteracoes) -> CadastroDeDestino:
    dados = {"nome_destino": "Paris, Londres"}
    dados.update(alteracoes)
    return CadastroDeDestino(**dados)


def _destino(**alteracoes) -> Destino:
    dados = {
        "id": uuid.uuid4(),
        "id_da_viagem": uuid.uuid4(),
        "ordem_do_destino": 1,
        "nome_destino": "Paris",
        "id_lugar": None,
    }
    dados.update(alteracoes)
    return Destino(**dados)


def _servico() -> tuple[DestinoServico, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = DestinoServico(sessao)
    viagens = AsyncMock()
    destinos = AsyncMock()
    lugares = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    destinos.listar.return_value = []
    pontos = AsyncMock()
    pontos.listar_dos_destinos.return_value = []

    async def substituir(_identificador, linhas):
        for linha in linhas:
            if linha.id is None:
                linha.id = uuid.uuid4()
        return linhas

    pontos.substituir.side_effect = substituir
    servico._viagens = viagens
    servico._destinos = destinos
    servico._lugares = lugares
    servico._pontos = pontos
    return servico, sessao, viagens, destinos, lugares


def test_nome_obrigatorio_e_texto_inteiro_no_contrato():
    assert _cadastro().nome_destino == "Paris, Londres"
    assert set(DestinoSaida.model_fields) == {
        "id",
        "id_da_viagem",
        "ordem_do_destino",
        "nome_destino",
        "id_lugar",
        "pais",
        "sigla_do_pais",
        "cidade",
        "id_google_cidade",
        "quantidade_de_dias",
        "pontos",
    }
    with pytest.raises(ValidationError):
        _cadastro(nome_destino="  ")
    with pytest.raises(ValidationError):
        CadastroDeDestino(nome_destino="Paris", ordem_do_destino=1)


def test_cadastrar_acrescenta_no_fim_sem_lugar():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        destinos.listar.return_value = [_destino(id_da_viagem=viagem, ordem_do_destino=1)]

        async def guardar(destino: Destino) -> Destino:
            destino.id = uuid.uuid4()
            return destino

        destinos.adicionar.side_effect = guardar
        saida = await servico.cadastrar(pessoa, viagem, _cadastro())
        gravado = destinos.adicionar.await_args.args[0]

        assert gravado.nome_destino == "Paris, Londres"
        assert gravado.ordem_do_destino == 2
        assert gravado.id_lugar is None
        assert gravado.pais is None
        assert gravado.cidade is None
        assert gravado.id_google_cidade is None
        assert gravado.quantidade_de_dias is None
        assert saida.id_da_viagem == viagem
        lugares.existe.assert_not_called()
        lugares.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_cadastrar_com_lugar_existente_e_recusa_o_inexistente():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        lugar = uuid.uuid4()
        lugares.existe.return_value = True

        async def guardar(destino: Destino) -> Destino:
            destino.id = uuid.uuid4()
            return destino

        destinos.adicionar.side_effect = guardar
        saida = await servico.cadastrar(
            pessoa,
            viagem,
            _cadastro(nome_destino="Paris", id_lugar=lugar),
        )
        assert saida.id_lugar == lugar
        assert saida.ordem_do_destino == 1
        lugares.adicionar.assert_not_called()

        lugares.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                pessoa,
                viagem,
                _cadastro(nome_destino="Roma", id_lugar=uuid.uuid4()),
            )
        assert destinos.adicionar.await_count == 1
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_cadastrar_em_viagem_ausente_ou_alheia_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, destinos, lugares = _servico()
        viagens.pertence_ao_usuario.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())

        destinos.adicionar.assert_not_called()
        destinos.listar.assert_not_called()
        lugares.existe.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, _lugares = _servico()
        destinos.adicionar.side_effect = IntegrityError("destinos", {}, Exception("unico"))

        with pytest.raises(IntegrityError):
            await servico.cadastrar(uuid.uuid4(), uuid.uuid4(), _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_e_listar_filtram_a_viagem_da_conta():
    async def executar() -> None:
        servico, sessao, viagens, destinos, _lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        atual = _destino(id_da_viagem=viagem, ordem_do_destino=1)
        destinos.buscar_da_viagem.return_value = atual
        destinos.listar.return_value = [atual]

        saida = await servico.buscar(pessoa, viagem, atual.id)
        assert saida.id == atual.id
        pagina = await servico.listar(pessoa, viagem, limite=10, deslocamento=0)
        assert [item.id for item in pagina] == [atual.id]
        destinos.buscar_por_id.assert_not_called()

        destinos.buscar_da_viagem.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(pessoa, viagem, uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(pessoa, uuid.uuid4(), limite=10)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_grava_pais_cidade_e_nao_cria_lugar():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()

        async def guardar(destino: Destino) -> Destino:
            destino.id = uuid.uuid4()
            return destino

        destinos.adicionar.side_effect = guardar
        pedido = _cadastro(
            nome_destino="Roma",
            pais="Itália",
            sigla_do_pais="IT",
            cidade="Roma",
            id_google_cidade="ChIJpermanencia",
            quantidade_de_dias=5,
        )
        saida = await servico.cadastrar(pessoa, viagem, pedido)
        gravado = destinos.adicionar.await_args.args[0]

        assert gravado.ordem_do_destino == 1
        assert gravado.nome_destino == "Roma"
        assert gravado.pais == "Itália"
        assert gravado.sigla_do_pais == "IT"
        assert gravado.cidade == "Roma"
        assert gravado.id_google_cidade == "ChIJpermanencia"
        assert gravado.quantidade_de_dias == 5
        assert gravado.id_lugar is None
        assert saida.id_google_cidade == "ChIJpermanencia"
        assert saida.id_lugar is None
        lugares.existe.assert_not_called()
        lugares.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_parcial_conserva_pais_cidade_e_place_id():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        atual = _destino(
            nome_destino="Roma",
            pais="Itália",
            sigla_do_pais="IT",
            cidade="Roma",
            id_google_cidade="ChIJpermanencia",
            quantidade_de_dias=5,
        )
        destinos.buscar_da_viagem.return_value = atual

        saida = await servico.atualizar(
            pessoa,
            atual.id_da_viagem,
            atual.id,
            AtualizacaoDeDestino(quantidade_de_dias=3),
        )

        assert atual.nome_destino == "Roma"
        assert atual.pais == "Itália"
        assert atual.sigla_do_pais == "IT"
        assert atual.cidade == "Roma"
        assert atual.id_google_cidade == "ChIJpermanencia"
        assert atual.id_lugar is None
        assert atual.quantidade_de_dias == 3
        assert saida.quantidade_de_dias == 3
        assert saida.id_google_cidade == "ChIJpermanencia"
        lugares.existe.assert_not_called()
        lugares.adicionar.assert_not_called()
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_troca_nome_e_lugar_e_preserva_a_ordem():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        lugar = uuid.uuid4()
        atual = _destino(ordem_do_destino=2, nome_destino="Roma")
        destinos.buscar_da_viagem.return_value = atual
        lugares.existe.return_value = True

        saida = await servico.atualizar(
            pessoa,
            atual.id_da_viagem,
            atual.id,
            AtualizacaoDeDestino(nome_destino="Roma capital", id_lugar=lugar),
        )

        assert atual.nome_destino == "Roma capital"
        assert atual.id_lugar == lugar
        assert atual.ordem_do_destino == 2
        assert saida.ordem_do_destino == 2
        destinos.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_de_outra_viagem_ou_lugar_ausente_nao_grava():
    async def executar() -> None:
        servico, sessao, viagens, destinos, lugares = _servico()
        pessoa = uuid.uuid4()
        atual = _destino()
        dados = AtualizacaoDeDestino(nome_destino="Lisboa")
        destinos.buscar_da_viagem.return_value = None

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, atual.id_da_viagem, atual.id, dados)

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), atual.id_da_viagem, atual.id, dados)

        viagens.pertence_ao_usuario.return_value = True
        destinos.buscar_da_viagem.return_value = atual
        lugares.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                pessoa,
                atual.id_da_viagem,
                atual.id,
                AtualizacaoDeDestino(nome_destino="Lisboa", id_lugar=uuid.uuid4()),
            )

        destinos.atualizar.assert_not_called()
        destinos.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_fecha_o_buraco_da_ordem():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, _lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        removido = _destino(id_da_viagem=viagem, ordem_do_destino=1, nome_destino="Roma")
        segundo = _destino(id_da_viagem=viagem, ordem_do_destino=3, nome_destino="Lisboa")
        destinos.pertence_a_viagem.return_value = True
        destinos.excluir.return_value = removido
        destinos.listar.return_value = [segundo]

        await servico.excluir(pessoa, viagem, removido.id)

        assert segundo.ordem_do_destino == 1
        destinos.excluir.assert_awaited_once_with(removido.id)
        destinos.atualizar.assert_awaited_once_with(segundo)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_excluir_de_outra_viagem_nao_apaga():
    async def executar() -> None:
        servico, sessao, viagens, destinos, _lugares = _servico()
        viagem = uuid.uuid4()
        destino = uuid.uuid4()
        destinos.pertence_a_viagem.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), viagem, destino)

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), viagem, destino)

        destinos.excluir.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_pertence_so_confirma_destino_da_viagem_da_conta():
    async def executar() -> None:
        servico, _sessao, viagens, destinos, _lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        destino = uuid.uuid4()
        destinos.pertence_a_viagem.return_value = True

        assert await servico.pertence(pessoa, viagem, destino) is True
        viagens.pertence_ao_usuario.return_value = False
        assert await servico.pertence(uuid.uuid4(), viagem, destino) is False
        destinos.pertence_a_viagem.assert_awaited_once_with(destino, viagem)

    asyncio.run(executar())


def test_reordenar_reescreve_a_sequencia_e_recusa_lista_incompleta():
    async def executar() -> None:
        servico, sessao, _viagens, destinos, _lugares = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        primeiro = _destino(id_da_viagem=viagem, ordem_do_destino=1, nome_destino="Paris")
        segundo = _destino(id_da_viagem=viagem, ordem_do_destino=2, nome_destino="Roma")
        destinos.listar.return_value = [primeiro, segundo]

        saida = await servico.reordenar(
            pessoa,
            viagem,
            ReordenacaoDeDestinos(ids=[segundo.id, primeiro.id]),
        )

        assert [item.nome_destino for item in saida] == ["Roma", "Paris"]
        assert [item.ordem_do_destino for item in saida] == [1, 2]
        assert primeiro.ordem_do_destino == 2
        assert segundo.ordem_do_destino == 1
        sessao.commit.assert_awaited_once()

        with pytest.raises(Conflito):
            await servico.reordenar(
                pessoa,
                viagem,
                ReordenacaoDeDestinos(ids=[primeiro.id]),
            )
        with pytest.raises(RecursoNaoEncontrado):
            await servico.reordenar(
                pessoa,
                viagem,
                ReordenacaoDeDestinos(ids=[primeiro.id, uuid.uuid4()]),
            )
        assert sessao.commit.await_count == 1

    asyncio.run(executar())


def test_proxima_ordem_atravessa_a_pagina_do_repositorio():
    async def executar() -> None:
        servico, _sessao, _viagens, destinos, _lugares = _servico()
        viagem = uuid.uuid4()
        primeiro = _destino(id_da_viagem=viagem, ordem_do_destino=1)
        segundo = _destino(id_da_viagem=viagem, ordem_do_destino=2)
        destinos.listar.side_effect = [[primeiro], [segundo], []]
        original = DestinoRepository.LIMITE_MAXIMO
        DestinoRepository.LIMITE_MAXIMO = 1
        try:

            async def guardar(destino: Destino) -> Destino:
                destino.id = uuid.uuid4()
                return destino

            destinos.adicionar.side_effect = guardar
            saida = await servico.cadastrar(uuid.uuid4(), viagem, _cadastro(nome_destino="Lisboa"))
            assert saida.ordem_do_destino == 3
        finally:
            DestinoRepository.LIMITE_MAXIMO = original

    asyncio.run(executar())


def test_destino_acima_do_teto_de_10_por_viagem_responde_limite_de_negocio():
    from app.erros import LimiteDeNegocio

    servico, _sessao, _viagens, destinos, _lugares = _servico()
    viagem = uuid.uuid4()
    destinos.listar.return_value = [_destino(id_da_viagem=viagem, ordem_do_destino=n) for n in range(1, 11)]

    with pytest.raises(LimiteDeNegocio) as erro:
        asyncio.run(servico.cadastrar(uuid.uuid4(), viagem, _cadastro()))

    assert "10 destinos" in str(erro.value)
    destinos.adicionar.assert_not_called()


def test_decimo_destino_ainda_entra():
    servico, sessao, _viagens, destinos, _lugares = _servico()
    viagem = uuid.uuid4()
    destinos.listar.return_value = [_destino(id_da_viagem=viagem, ordem_do_destino=n) for n in range(1, 10)]

    async def adicionar(destino):
        destino.id = uuid.uuid4()
        return destino

    destinos.adicionar.side_effect = adicionar

    asyncio.run(servico.cadastrar(uuid.uuid4(), viagem, _cadastro()))

    destinos.adicionar.assert_awaited_once()
