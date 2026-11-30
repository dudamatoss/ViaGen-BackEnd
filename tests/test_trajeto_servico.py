import asyncio
import uuid
from datetime import date
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.erros import Conflito, RecursoNaoEncontrado
from app.esquemas.trajeto import AtualizacaoDeTrajeto, CadastroDeTrajeto, TrajetoSaida
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.parada import Parada
from app.modelos.trajeto import Trajeto
from app.persistencia import registrar_modelos
from app.servicos.trajeto import TrajetoServico

registrar_modelos()


def _cadastro(**alteracoes) -> CadastroDeTrajeto:
    dados = {
        "id_saida": uuid.uuid4(),
        "id_chegada": uuid.uuid4(),
        "transporte": "a pé",
        "distancia_em_metros": 400,
        "tempo_em_segundos": 300,
    }
    dados.update(alteracoes)
    return CadastroDeTrajeto(**dados)


def _parada(ordem: int, identificador: uuid.UUID | None = None) -> Parada:
    return Parada(
        id=identificador or uuid.uuid4(),
        id_do_dia=uuid.uuid4(),
        ordem_no_dia=ordem,
        nome_da_parada="Museu",
        cidade="Paris",
        pais="França",
        horario_visita="ainda_nao_verificado",
    )


def _trajeto(saida: uuid.UUID, chegada: uuid.UUID) -> Trajeto:
    return Trajeto(
        id=uuid.uuid4(),
        id_saida=saida,
        id_chegada=chegada,
        transporte="a pé",
        distancia_em_metros=400,
        tempo_em_segundos=300,
        servico="rotas_do_google",
    )


def _servico() -> tuple[
    TrajetoServico,
    AsyncMock,
    AsyncMock,
    AsyncMock,
    AsyncMock,
    AsyncMock,
    AsyncMock,
]:
    sessao = AsyncMock()
    servico = TrajetoServico(sessao)
    viagens = AsyncMock()
    propostas = AsyncMock()
    dias = AsyncMock()
    paradas = AsyncMock()
    trajetos = AsyncMock()
    viagens.pertence_ao_usuario.return_value = True
    propostas.pertence_a_viagem.return_value = True
    dias.buscar_da_proposta.return_value = DiaRoteiro(
        id=uuid.uuid4(),
        id_proposta=uuid.uuid4(),
        numero_do_dia=1,
        data_dia=date(2026, 12, 1),
    )
    trajetos.listar_por_saida.return_value = []
    trajetos.listar_por_chegada.return_value = []
    paradas.listar.return_value = []
    # E3: `_do_dia` pede os trajetos da página de paradas numa consulta; o mock a deriva do `listar_por_saida` de cada teste

    async def _trajetos_das_saidas(ids):
        return [t for i in ids for t in await trajetos.listar_por_saida(i)]

    trajetos.listar_por_saidas.side_effect = _trajetos_das_saidas
    servico._viagens = viagens
    servico._propostas = propostas
    servico._dias = dias
    servico._paradas = paradas
    servico._trajetos = trajetos
    return servico, sessao, viagens, propostas, dias, paradas, trajetos


def test_contrato_rejeita_medida_negativa_e_usa_o_servico_padrao():
    assert _cadastro().servico == "rotas_do_google"
    assert _cadastro(transporte="  ").transporte is None
    assert set(TrajetoSaida.model_fields) == {
        "id",
        "id_saida",
        "id_chegada",
        "transporte",
        "distancia_em_metros",
        "tempo_em_segundos",
        "servico",
        "data_calculo",
    }
    with pytest.raises(ValidationError):
        _cadastro(distancia_em_metros=-1)
    with pytest.raises(ValidationError):
        _cadastro(tempo_em_segundos=-1)
    with pytest.raises(ValidationError):
        _cadastro(servico="  ")
    with pytest.raises(ValidationError):
        AtualizacaoDeTrajeto(
            id_saida=uuid.uuid4(),
            id_chegada=uuid.uuid4(),
            servico="  ",
        )


def test_cadastrar_liga_a_ordem_seguinte():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, trajetos = _servico()
        saida = _parada(1)
        chegada = _parada(2)
        paradas.buscar_do_dia.side_effect = [saida, chegada]

        async def guardar(trajeto: Trajeto) -> Trajeto:
            trajeto.id = uuid.uuid4()
            return trajeto

        trajetos.adicionar.side_effect = guardar
        resposta = await servico.cadastrar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            _cadastro(id_saida=saida.id, id_chegada=chegada.id),
        )
        gravado = trajetos.adicionar.await_args.args[0]

        assert gravado.id_saida == saida.id
        assert gravado.id_chegada == chegada.id
        assert gravado.servico == "rotas_do_google"
        assert resposta.distancia_em_metros == 400
        sessao.commit.assert_awaited_once()

    asyncio.run(executar())


def test_recusa_ponta_ausente_igual_ou_fora_de_sequencia():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, trajetos = _servico()
        primeira = _parada(1)
        segunda = _parada(2)
        terceira = _parada(3)
        paradas.buscar_do_dia.side_effect = [primeira, None]

        with pytest.raises(RecursoNaoEncontrado):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_saida=primeira.id, id_chegada=uuid.uuid4()),
            )

        with pytest.raises(ValidationError):
            _cadastro(id_saida=primeira.id, id_chegada=primeira.id)

        paradas.buscar_do_dia.side_effect = [primeira, terceira]
        with pytest.raises(Conflito):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_saida=primeira.id, id_chegada=terceira.id),
            )

        assert segunda.ordem_no_dia == 2
        trajetos.adicionar.assert_not_called()
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_ponta_ocupada_ou_erro_no_flush_nao_confirma():
    async def executar() -> None:
        servico, sessao, _viagens, _propostas, _dias, paradas, trajetos = _servico()
        saida = _parada(1)
        chegada = _parada(2)
        ocupado = _trajeto(saida.id, chegada.id)
        paradas.buscar_do_dia.side_effect = [saida, chegada, saida, chegada]
        trajetos.listar_por_saida.return_value = [ocupado]

        with pytest.raises(Conflito):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_saida=saida.id, id_chegada=chegada.id),
            )
        trajetos.adicionar.assert_not_called()

        trajetos.listar_por_saida.return_value = []
        trajetos.adicionar.side_effect = IntegrityError("trajetos", {}, Exception("unico"))
        with pytest.raises(IntegrityError):
            await servico.cadastrar(
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                _cadastro(id_saida=saida.id, id_chegada=chegada.id),
            )
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_listar_pelas_duas_pontas_e_recusar_outra_conta():
    async def executar() -> None:
        servico, sessao, viagens, propostas, _dias, paradas, trajetos = _servico()
        saida = _parada(1)
        chegada = _parada(2)
        trajeto = _trajeto(saida.id, chegada.id)
        # Tarefa 16 (P8): o serviço também consulta a OUTRA ponta (para não exibir trajeto ligado a hotel): responde por id.
        paradas.buscar_do_dia.side_effect = lambda i, _d: {saida.id: saida, chegada.id: chegada}[i]
        trajetos.listar_por_saida.return_value = [trajeto]
        trajetos.listar_por_chegada.return_value = [trajeto]

        por_saida = await servico.listar_por_saida(
            uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), saida.id
        )
        por_chegada = await servico.listar_por_chegada(
            uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), chegada.id
        )
        assert [item.id for item in por_saida] == [trajeto.id]
        assert [item.id_chegada for item in por_chegada] == [chegada.id]

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.listar_por_saida(
                uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), saida.id
            )
        assert propostas.pertence_a_viagem.await_count == 2
        sessao.commit.assert_not_called()

    asyncio.run(executar())


def test_buscar_no_dia_e_atualizar_sem_trocar_a_conta():
    async def executar() -> None:
        servico, sessao, viagens, _propostas, _dias, paradas, trajetos = _servico()
        saida = _parada(1)
        chegada = _parada(2)
        trajeto = _trajeto(saida.id, chegada.id)
        paradas.listar.return_value = [saida]
        trajetos.listar_por_saida.return_value = [trajeto]

        def buscar_parada(identificador: uuid.UUID, _id_do_dia: uuid.UUID) -> Parada | None:
            if identificador == saida.id:
                return saida
            if identificador == chegada.id:
                return chegada
            return None

        paradas.buscar_do_dia.side_effect = buscar_parada

        encontrado = await servico.buscar(
            uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), trajeto.id
        )
        assert encontrado.id_saida == saida.id

        atualizado = await servico.atualizar(
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            trajeto.id,
            AtualizacaoDeTrajeto(
                id_saida=saida.id,
                id_chegada=chegada.id,
                servico="rotas_do_google",
                transporte="carro",
            ),
        )
        assert atualizado.transporte == "carro"
        assert trajeto.distancia_em_metros == 400
        trajetos.atualizar.assert_awaited_once_with(trajeto)
        sessao.commit.assert_awaited_once()

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.buscar(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), trajeto.id)
        assert trajetos.atualizar.await_count == 1

    asyncio.run(executar())


def test_excluir_o_trajeto_do_dia_e_ignorar_o_de_outro():
    async def executar() -> None:
        servico, sessao, viagens, _propostas, _dias, paradas, trajetos = _servico()
        saida = _parada(1)
        chegada = _parada(2)
        trajeto = _trajeto(saida.id, chegada.id)
        paradas.listar.return_value = [saida]
        trajetos.listar_por_saida.return_value = [trajeto]
        paradas.buscar_do_dia.return_value = chegada
        trajetos.excluir.return_value = trajeto

        await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), trajeto.id)
        trajetos.excluir.assert_awaited_once_with(trajeto.id)
        sessao.commit.assert_awaited_once()

        paradas.listar.return_value = []
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4())

        viagens.pertence_ao_usuario.return_value = False
        with pytest.raises(RecursoNaoEncontrado):
            await servico.excluir(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), trajeto.id)
        assert trajetos.excluir.await_count == 1
        assert sessao.commit.await_count == 1

    asyncio.run(executar())
