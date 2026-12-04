"""Grava lugares no banco isolado `viagen_auditoria` e desfaz ao fim."""

import asyncio
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.esquemas.destino import CadastroDeDestino
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.modelos.lugar import Lugar
from app.persistencia import criar_fabrica_de_sessoes, criar_motor
from app.repositorios.lugar import LugarRepository
from app.servicos.destino import DestinoServico
from app.servicos.lugar import LugarServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco
from tests.apoio_de_conta import excluir_conta_de_teste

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


def _conta() -> CadastroDeUsuario:
    return CadastroDeUsuario(
        nome_completo="Pessoa de teste",
        email="lugar-dona@exemplo.com",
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


def _saida_do_lugar(lugar: Lugar):
    from app.servicos.lugar import _saida

    return _saida(lugar)


def _lugar(codigo: str) -> Lugar:
    return Lugar(
        id_google=codigo,
        nome_do_lugar="Paris",
        tipo_busca="busca_de_texto_no_google",
        sigla_do_pais="FR",
        latitude=Decimal("48.856613"),
        longitude=Decimal("2.352222"),
    )


def test_codigo_unico_e_restricao_na_exclusao_no_banco_isolado():
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def limpar_conta(identificador: uuid.UUID | None) -> None:
        if identificador is None:
            return
        async with fabrica() as sessao:
            contas = UsuarioServico(sessao)
            if await contas.existe(identificador, identificador):
                await excluir_conta_de_teste(sessao, identificador)

    async def limpar_lugar(identificador: uuid.UUID | None) -> None:
        if identificador is None:
            return
        async with fabrica() as sessao:
            await LugarRepository(sessao).excluir(identificador)
            await sessao.commit()

    async def executar() -> None:
        conta_id = None
        lugar_id = None
        try:
            async with fabrica() as sessao:
                contas = UsuarioServico(sessao)
                dona = await contas.cadastrar(_conta())
                conta_id = dona.id
                servico = LugarServico(sessao)
                codigo = f"lugar-teste-{uuid.uuid4()}"
                # O catálogo só é gravado pelo servidor (identificação de parada); aqui a linha entra pelo repositório.
                repositorio = LugarRepository(sessao)
                salvo = _saida_do_lugar(await repositorio.adicionar(_lugar(codigo)))
                await sessao.commit()
                lugar_id = salvo.id
                assert salvo.tipo_busca == "busca_de_texto_no_google"
                assert salvo.latitude == Decimal("48.856613")

                # O `UNIQUE` de `id_google` é do banco: o mesmo código não entra duas vezes.
                with pytest.raises(IntegrityError):
                    await repositorio.adicionar(_lugar(codigo))
                await sessao.rollback()
                with pytest.raises(RecursoNaoEncontrado):
                    await servico.buscar_por_id_google(f"{codigo}-ausente")
                assert (await servico.buscar_por_id_google(codigo)).id == salvo.id

                viagem = await ViagemServico(sessao).cadastrar(dona.id, dona.id, _pedido())
                await DestinoServico(sessao).cadastrar(
                    dona.id,
                    viagem.id,
                    CadastroDeDestino(nome_destino="Paris", id_lugar=salvo.id),
                )
                with pytest.raises(IntegrityError):
                    await servico.excluir(salvo.id)

            async with fabrica() as sessao:
                assert (await LugarServico(sessao).buscar(lugar_id)).id_google == codigo
        finally:
            await limpar_conta(conta_id)
            await limpar_lugar(lugar_id)
            await motor.dispose()

    asyncio.run(executar())
