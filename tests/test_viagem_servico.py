import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import RecursoNaoEncontrado
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida
from app.modelos.viagem import Viagem
from app.persistencia import registrar_modelos
from app.servicos.viagem import ViagemServico

registrar_modelos()

_INICIO = date.today() + timedelta(days=30)  # a criação exige de hoje até hoje + 2 anos


def _agora() -> datetime:
    return datetime(2026, 10, 30, tzinfo=timezone.utc)


def _cadastro(**alteracoes) -> CadastroDeViagem:
    dados = {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 5,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": _INICIO,
        "faixa_de_orcamento": "até 3.000",
        "atracoes": "museus",
        "observacoes": "sem escada",
    }
    dados.update(alteracoes)
    return CadastroDeViagem(**dados)


def _viagem(**alteracoes) -> Viagem:
    pessoa = uuid.uuid4()
    dados = {
        "id": uuid.uuid4(),
        "id_do_usuario": pessoa,
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 5,
        "quantidade_de_viajantes": 2,
        "data_de_inicio": _INICIO,
        "faixa_de_orcamento": "ate_3000",
        "moeda": "BRL",
        "atracoes": "museus",
        "observacoes": "sem escada",
        "evitar_pedagios": False,
        "data_criacao": _agora(),
        "data_atualizacao": _agora(),
    }
    dados.update(alteracoes)
    return Viagem(**dados)


def _completar(viagem: Viagem) -> Viagem:
    viagem.id = viagem.id or uuid.uuid4()
    viagem.data_criacao = viagem.data_criacao or _agora()
    viagem.data_atualizacao = viagem.data_atualizacao or _agora()
    return viagem


def _servico() -> tuple[ViagemServico, AsyncMock, AsyncMock, AsyncMock]:
    sessao = AsyncMock()
    servico = ViagemServico(sessao)
    usuarios = AsyncMock()
    viagens = AsyncMock()
    usuarios.existe.return_value = True
    servico._usuarios = usuarios
    servico._viagens = viagens
    return servico, sessao, usuarios, viagens


def test_rotulo_da_faixa_vira_codigo_e_valor_fora_da_lista_falha():
    cadastro = _cadastro()
    assert cadastro.faixa_de_orcamento == "ate_3000"
    assert cadastro.moeda == "BRL"
    assert CadastroDeViagem(
        local_de_partida="Rio",
        quantidade_de_dias=1,
        quantidade_de_viajantes=1,
        data_de_inicio=_INICIO,
        faixa_de_orcamento="acima de 12.000",
    ).faixa_de_orcamento == "acima_12000"

    with pytest.raises(ValidationError):
        _cadastro(faixa_de_orcamento="barato")
    with pytest.raises(ValidationError):
        _cadastro(moeda="USD")
    with pytest.raises(ValidationError):
        _cadastro(quantidade_de_dias=0)
    with pytest.raises(ValidationError):
        _cadastro(quantidade_de_viajantes=0)
    with pytest.raises(ValidationError):
        _cadastro(local_de_partida="  ")


def test_saida_traz_o_pedido_sem_destino_nem_proposta():
    assert set(ViagemSaida.model_fields) == {
        "id",
        "id_do_usuario",
        "local_de_partida",
        "id_lugar_partida",
        "quantidade_de_dias",
        "quantidade_de_viajantes",
        "data_de_inicio",
        "faixa_de_orcamento",
        "orcamento_por_pessoa",
        "moeda",
        "atracoes",
        "observacoes",
        "meio_de_locomocao",
        "evitar_pedagios",
        "link_da_imagem_de_capa",
        "resumo_do_roteiro",
        "data_criacao",
        "data_atualizacao",
    }


def test_cadastrar_grava_o_codigo_da_faixa_para_a_propria_conta():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        pessoa = uuid.uuid4()

        async def guardar(viagem: Viagem) -> Viagem:
            return _completar(viagem)

        viagens.adicionar.side_effect = guardar
        saida = await servico.cadastrar(pessoa, pessoa, _cadastro())
        gravada = viagens.adicionar.await_args.args[0]

        assert gravada.id_do_usuario == pessoa
        assert gravada.faixa_de_orcamento == "ate_3000"
        assert gravada.orcamento_por_pessoa is None
        assert gravada.moeda == "BRL"
        assert saida.local_de_partida == "São Paulo"
        assert saida.id_do_usuario == pessoa
        sessao.commit.assert_awaited_once()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_cadastrar_para_conta_inexistente_ou_alheia_nao_grava():
    async def executar() -> None:
        servico, sessao, usuarios, viagens = _servico()
        pessoa = uuid.uuid4()
        usuarios.existe.return_value = False

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(pessoa, pessoa, _cadastro())
        viagens.adicionar.assert_not_called()

        usuarios.existe.return_value = True
        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), pessoa, _cadastro())
        assert usuarios.existe.await_count == 1
        viagens.adicionar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_lugar_de_partida_ausente_nao_grava():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        lugares = AsyncMock()
        lugares.existe.return_value = False
        servico._lugares = lugares
        pessoa = uuid.uuid4()
        lugar = uuid.uuid4()
        pedido = _cadastro(id_lugar_partida=lugar)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(pessoa, pessoa, pedido)
        viagens.adicionar.assert_not_called()

        atual = _viagem(id_do_usuario=pessoa)
        viagens.buscar_do_usuario.return_value = atual
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(pessoa, atual.id, AtualizacaoDeViagem(
                local_de_partida="Curitiba",
                id_lugar_partida=lugar,
                quantidade_de_dias=3,
                quantidade_de_viajantes=1,
                data_de_inicio=(_INICIO + timedelta(days=40)),
                faixa_de_orcamento="nao_definido",
            ))
        viagens.atualizar.assert_not_called()
        assert lugares.existe.await_count == 2
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_conflito_no_flush_nao_confirma_a_transacao():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        pessoa = uuid.uuid4()
        viagens.adicionar.side_effect = IntegrityError(
            "viagens",
            {},
            Exception("fk"),
        )

        with pytest.raises(IntegrityError):
            await servico.cadastrar(pessoa, pessoa, _cadastro())

        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_buscar_a_propria_e_recusar_a_ausente():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        atual = _viagem()
        viagens.buscar_do_usuario.return_value = atual

        saida = await servico.buscar(atual.id_do_usuario, atual.id)
        assert saida.id == atual.id
        assert saida.faixa_de_orcamento == "ate_3000"
        viagens.buscar_do_usuario.assert_awaited_once_with(atual.id, atual.id_do_usuario)

        viagens.buscar_do_usuario.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(atual.id_do_usuario, uuid.uuid4())
        viagens.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_listar_filtra_a_propria_conta_e_respeita_a_pagina():
    async def executar() -> None:
        servico, sessao, usuarios, viagens = _servico()
        pessoa = uuid.uuid4()
        primeira = _viagem(id_do_usuario=pessoa)
        viagens.listar.return_value = [primeira]

        saida = await servico.listar(pessoa, pessoa, limite=2, deslocamento=20)
        assert [item.id for item in saida] == [primeira.id]
        viagens.listar.assert_awaited_once_with(pessoa, limite=2, deslocamento=20)

        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(uuid.uuid4(), pessoa, limite=2, deslocamento=0)
        assert viagens.listar.await_count == 1

        usuarios.existe.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar(pessoa, pessoa, limite=2, deslocamento=0)
        assert viagens.listar.await_count == 1
        usuarios.existe.return_value = True

        viagens.listar.side_effect = ValueError("paginação fora do limite")
        with pytest.raises(ValueError):
            await servico.listar(pessoa, pessoa, limite=0, deslocamento=0)
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_atualizar_substitui_o_pedido_e_preserva_o_dono():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        atual = _viagem()
        viagens.buscar_do_usuario.return_value = atual

        saida = await servico.atualizar(
            atual.id_do_usuario,
            atual.id,
            AtualizacaoDeViagem(
                local_de_partida="Curitiba",
                quantidade_de_dias=3,
                quantidade_de_viajantes=1,
                data_de_inicio=(_INICIO + timedelta(days=40)),
                faixa_de_orcamento="Ainda não defini",
                atracoes="parques",
            ),
        )

        assert atual.local_de_partida == "Curitiba"
        assert atual.faixa_de_orcamento == "nao_definido"
        assert atual.observacoes == "sem escada"
        assert atual.id_do_usuario == saida.id_do_usuario
        assert atual.data_atualizacao > _agora()
        viagens.atualizar.assert_awaited_once_with(atual)
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_atualizar_viagem_alheia_ou_ausente_nao_grava():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        atual = _viagem()
        viagens.buscar_do_usuario.return_value = None
        dados = AtualizacaoDeViagem(
            local_de_partida="Curitiba",
            quantidade_de_dias=3,
            quantidade_de_viajantes=1,
            data_de_inicio=(_INICIO + timedelta(days=40)),
            faixa_de_orcamento="nao_definido",
        )

        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(atual.id_do_usuario, atual.id, dados)
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(uuid.uuid4(), atual.id, dados)

        viagens.atualizar.assert_not_called()
        viagens.buscar_por_id.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_excluir_a_propria_grava_e_a_alheia_nao_apaga():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        atual = _viagem()
        viagens.pertence_ao_usuario.return_value = True
        viagens.excluir.return_value = atual

        await servico.excluir(atual.id_do_usuario, atual.id)
        viagens.excluir.assert_awaited_once_with(atual.id)
        sessao.commit.assert_awaited_once()

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), atual.id)
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(atual.id_do_usuario, uuid.uuid4())

        assert viagens.excluir.await_count == 1
        assert sessao.commit.await_count == 1
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_personalizado_grava_e_devolve_o_valor_por_pessoa():
    async def executar() -> None:
        servico, sessao, _usuarios, viagens = _servico()
        pessoa = uuid.uuid4()

        async def guardar(viagem: Viagem) -> Viagem:
            return _completar(viagem)

        viagens.adicionar.side_effect = guardar
        pedido = _cadastro(
            faixa_de_orcamento="personalizado",
            orcamento_por_pessoa="2500.55",
        )
        saida = await servico.cadastrar(pessoa, pessoa, pedido)
        gravada = viagens.adicionar.await_args.args[0]

        assert gravada.faixa_de_orcamento == "personalizado"
        assert gravada.orcamento_por_pessoa == Decimal("2500.55")
        assert gravada.quantidade_de_viajantes == 2
        assert saida.orcamento_por_pessoa == Decimal("2500.55")
        assert saida.para_json()["orcamento_por_pessoa"] == "2500.55"
        sessao.commit.assert_awaited_once()

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(uuid.uuid4(), pessoa, pedido)
        assert viagens.adicionar.await_count == 1

    asyncio.run(executar())


def test_trocar_para_faixa_predefinida_apaga_o_valor_personalizado():
    async def executar() -> None:
        servico, _sessao, _usuarios, viagens = _servico()
        atual = _viagem(
            faixa_de_orcamento="personalizado",
            orcamento_por_pessoa=Decimal("2500.55"),
        )
        viagens.buscar_do_usuario.return_value = atual

        saida = await servico.atualizar(
            atual.id_do_usuario,
            atual.id,
            AtualizacaoDeViagem(faixa_de_orcamento="ate_1000"),
        )

        assert atual.faixa_de_orcamento == "ate_1000"
        assert atual.orcamento_por_pessoa is None
        assert saida.orcamento_por_pessoa is None

        atual.faixa_de_orcamento = "personalizado"
        atual.orcamento_por_pessoa = Decimal("2500.55")
        await servico.atualizar(
            atual.id_do_usuario,
            atual.id,
            AtualizacaoDeViagem(
                faixa_de_orcamento="personalizado",
                orcamento_por_pessoa="2600.00",
            ),
        )
        assert atual.orcamento_por_pessoa == Decimal("2600.00")

        viagens.buscar_do_usuario.return_value = None
        with pytest.raises(RecursoNaoEncontrado):
            await servico.atualizar(
                uuid.uuid4(),
                atual.id,
                AtualizacaoDeViagem(
                    faixa_de_orcamento="personalizado",
                    orcamento_por_pessoa="10.00",
                ),
            )
        assert atual.orcamento_por_pessoa == Decimal("2600.00")

    asyncio.run(executar())


def test_pertence_so_confirma_a_viagem_da_propria_conta():
    async def executar() -> None:
        servico, _sessao, _usuarios, viagens = _servico()
        pessoa = uuid.uuid4()
        viagem = uuid.uuid4()
        viagens.pertence_ao_usuario.return_value = True

        assert await servico.pertence(pessoa, viagem, pessoa) is True
        assert await servico.pertence(uuid.uuid4(), viagem, pessoa) is False
        viagens.pertence_ao_usuario.assert_awaited_once_with(viagem, pessoa)

    asyncio.run(executar())


@pytest.mark.parametrize("meio", ["a_pe", "bicicleta", "transporte_publico", "moto"])
def test_pedagio_com_meio_que_nao_e_carro_e_aceito_e_gravado_sem_trocar_o_meio(meio):
    # Comportamento real: o cadastro e a atualização não recusam nem zeram a
    # preferência. Ela só deixa de valer no cálculo de rota (ver
    # evitar_pedagio_no_carro), como descreve o schema.
    from app.servicos.locomocao_da_viagem import evitar_pedagio_no_carro

    async def executar() -> None:
        servico, _sessao, _usuarios, viagens = _servico()
        pessoa = uuid.uuid4()

        async def guardar(viagem: Viagem) -> Viagem:
            return _completar(viagem)

        viagens.adicionar.side_effect = guardar
        criada = await servico.cadastrar(
            pessoa, pessoa, _cadastro(meio_de_locomocao=meio, evitar_pedagios=True)
        )
        assert (criada.meio_de_locomocao, criada.evitar_pedagios) == (meio, True)

        atual = _viagem(meio_de_locomocao=meio, evitar_pedagios=False)
        viagens.buscar_do_usuario.return_value = atual
        atualizada = await servico.atualizar(
            atual.id_do_usuario, atual.id, AtualizacaoDeViagem(evitar_pedagios=True)
        )
        assert (atualizada.meio_de_locomocao, atualizada.evitar_pedagios) == (meio, True)
        assert atual.evitar_pedagios is True

    asyncio.run(executar())
    assert evitar_pedagio_no_carro(meio, True) is False
    assert evitar_pedagio_no_carro("carro", True) is True
