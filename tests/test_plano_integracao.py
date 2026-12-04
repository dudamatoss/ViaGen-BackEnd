"""Preparar o cartão não grava; a execução grava, numa transação. Banco isolado `viagen_auditoria`.

Cobre `gravar_plano` e `ExecucaoDeAlteracao` com linhas reais: plano de uma operação com lugar de candidato
e plano composto (inclusão + mudança de horário), a corrida no `id_google`, o tudo-ou-nada e a
idempotência. Sem OpenAI e sem Google (os pontos que chamariam o Google falham o teste se forem tocados).
"""

import asyncio
import os
import uuid
from decimal import Decimal
from datetime import date, datetime, time, timedelta, timezone

import psycopg
import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.erros import ExecucaoRecusada
from app.esquemas.dia_roteiro import CadastroDeDiaRoteiro
from app.esquemas.parada import CadastroDeParada
from app.esquemas.proposta import CadastroDeProposta
from app.esquemas.usuario import CadastroDeUsuario
from app.esquemas.viagem import CadastroDeViagem
from app.servicos import recomendacoes
from app.ia.composto.planejamento import planejar_operacoes
from app.ia.composto.tipos import ItemDeOperacao
from app.servicos.contexto_da_viagem import ContextoServico
from app.modelos.confirmacao import Confirmacao
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.repositorios.lugar import LugarRepository
from app.servicos.confirmacao_de_alteracao import gravar_plano, operacao_para_json
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.estado_do_roteiro import estado_do_roteiro
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from app.servicos.usuario import UsuarioServico
from app.servicos.viagem import ViagemServico
from tests.apoio_de_conta import excluir_conta_de_teste
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _item
from tests.test_auditoria_persistencia import BANCO, _contar_linhas, _garantir_banco

registrar_modelos()
_PREFIXO = "b31-integracao-"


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
        openai_api_key="chave-de-teste",
        openai_model="modelo-de-teste",
    )


def _contagem(conexao, tabela: str, onde: str = "") -> int:
    return conexao.execute(f"SELECT count(*) FROM {tabela} {onde}").fetchone()[0]


async def _calcular_sem_google(*_args, **_kwargs):
    return None


def _proibir_google(monkeypatch):
    def proibido(*_a, **_k):
        raise AssertionError("a execução não pode chamar o Google neste teste")

    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", proibido)
    monkeypatch.setattr("app.servicos.identificacao_de_parada.detalhar_lugar", proibido)


async def _montar_viagem(fabrica):
    """Conta, viagem em Salvador, proposta de 2 dias com A (09:00) e B (11:00) no dia 1."""

    # Data relativa a hoje: uma data fixa sai da faixa permitida quando o calendário passa dela.
    inicio = date.today() + timedelta(days=30)
    async with fabrica() as sessao:
        dona = await UsuarioServico(sessao).cadastrar(
            CadastroDeUsuario(
                nome_completo="Pessoa de teste",
                email=f"plano-{uuid.uuid4().hex[:8]}@exemplo.com",
                senha="segredo-de-teste",
                data_aceite_termos=datetime(2026, 10, 30, tzinfo=timezone.utc),
            )
        )
        viagem = await ViagemServico(sessao).cadastrar(
            dona.id,
            dona.id,
            CadastroDeViagem(
                local_de_partida="Salvador", quantidade_de_dias=2, quantidade_de_viajantes=2,
                data_de_inicio=inicio, faixa_de_orcamento="ate_3000",
            ),
        )
        proposta = await PropostaServico(sessao).cadastrar(
            dona.id, viagem.id, CadastroDeProposta(data_inicio=inicio, quantidade_de_dias=2)
        )
        dia = await DiaRoteiroServico(sessao).cadastrar(
            dona.id, viagem.id, proposta.id, CadastroDeDiaRoteiro(numero_do_dia=1, data_dia=inicio)
        )
        paradas = ParadaServico(sessao)
        for ordem, (nome, inicio, fim) in enumerate([("Mercado", time(9), time(10)), ("Farol", time(11), time(12))], start=1):
            await paradas.cadastrar(
                dona.id, viagem.id, proposta.id, dia.id,
                CadastroDeParada(ordem_no_dia=ordem, nome_da_parada=nome, cidade="Salvador", pais="Brasil", hora_de_inicio=inicio, hora_de_fim=fim),
            )
        return dona.id, viagem.id, proposta.id


async def _preparar(fabrica, dona, viagem, itens, candidatos_por_ref):
    """Planeja e grava o cartão (o que o turno do assistente faz). Devolve o plano e o id da confirmação."""

    async with fabrica() as sessao:
        contexto = await ContextoServico(sessao).montar_para_conversa(dona, viagem)
    resultado = planejar_operacoes(
        contexto, [ItemDeOperacao.model_validate(_item(**i)) for i in itens], None, candidatos_por_ref.get
    )
    assert resultado.plano.situacao == "validada", resultado.plano.resumo
    async with fabrica() as sessao:
        plano = await gravar_plano(
            sessao, dona, viagem, None, contexto, resultado.plano,
            candidatos_das_operacoes=resultado.candidatos,
        )
        await sessao.commit()
    return plano, contexto


def _executor(fabrica):
    return ExecucaoDeAlteracao(fabrica, _configuracao(), calcular=_calcular_sem_google)


def test_cartao_nao_grava_catalogo_nem_paradas_e_a_execucao_grava_o_plano_composto_atomicamente(monkeypatch):
    _proibir_google(monkeypatch)
    id_google = f"{_PREFIXO}{uuid.uuid4().hex}"
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Clube Verde", id_google)])[0]
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        dona = None
        try:
            dona, viagem, _proposta = await _montar_viagem(fabrica)
            with psycopg.connect(dbname=BANCO) as con:
                paradas_antes = _contagem(con, "paradas")
                lugares_antes = _contagem(con, "lugares")

            plano, _contexto = await _preparar(
                fabrica, dona, viagem,
                [
                    dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00"),
                    dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mercado", hora_de_inicio="09:30", hora_de_fim="10:30"),
                ],
                {"r1": candidato},
            )

            # 1) Preparar o cartão não insere em `lugares` nem em `paradas`; só a confirmação.
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares") == lugares_antes
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 0
                assert _contagem(con, "paradas") == paradas_antes
                linha = con.execute(
                    "SELECT tipo, situacao, jsonb_array_length(operacoes), operacoes->0->'lugar_verificado'->>'id_google' "
                    "FROM confirmacoes WHERE id = %s", (plano.id_da_confirmacao,)
                ).fetchone()
            assert linha == ("plano_composto", "pendente", 2, id_google)
            assert plano.pode_executar is True and plano.tipo_do_plano == "plano_composto"

            # 2) A execução cria o lugar e aplica as duas operações numa transação.
            resultado = await _executor(fabrica).confirmar(dona, viagem, plano.id_da_confirmacao)
            assert resultado.plano.executada is True and len(resultado.plano.operacoes) == 2

            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 1
                assert _contagem(con, "paradas") == paradas_antes + 1
                nova = con.execute(
                    "SELECT p.nome_da_parada, l.id_google FROM paradas p JOIN lugares l ON l.id = p.id_lugar "
                    "WHERE l.id_google = %s", (id_google,)
                ).fetchone()
                mercado = con.execute("SELECT hora_de_inicio, hora_de_fim FROM paradas WHERE nome_da_parada = 'Mercado'").fetchone()
                situacao = con.execute("SELECT situacao FROM confirmacoes WHERE id = %s", (plano.id_da_confirmacao,)).fetchone()
            assert nova == ("Clube Verde", id_google)
            assert mercado == (time(9, 30), time(10, 30))
            assert situacao == ("executada",)

            # 3) Idempotência: repetir não grava de novo.
            with pytest.raises(ExecucaoRecusada) as repetida:
                await _executor(fabrica).confirmar(dona, viagem, plano.id_da_confirmacao)
            assert repetida.value.motivo == "ja_executada"
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 1
        finally:
            await _limpar(fabrica, dona)
            await motor.dispose()

    asyncio.run(executar())


def test_plano_de_uma_operacao_com_candidato_tambem_so_grava_na_execucao(monkeypatch):
    _proibir_google(monkeypatch)
    id_google = f"{_PREFIXO}{uuid.uuid4().hex}"
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Clube Azul", id_google)])[0]
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        dona = None
        try:
            dona, viagem, _p = await _montar_viagem(fabrica)
            plano, _c = await _preparar(
                fabrica, dona, viagem,
                [dict(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Farol", lugar_ref="r1")],
                {"r1": candidato},
            )
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 0
            await _executor(fabrica).confirmar(dona, viagem, plano.id_da_confirmacao)
            with psycopg.connect(dbname=BANCO) as con:
                linha = con.execute(
                    "SELECT p.nome_da_parada, l.id_google FROM paradas p JOIN lugares l ON l.id = p.id_lugar WHERE l.id_google = %s",
                    (id_google,),
                ).fetchone()
            assert linha == ("Clube Azul", id_google)
        finally:
            await _limpar(fabrica, dona)
            await motor.dispose()

    asyncio.run(executar())


def test_plano_cancelado_ou_nao_confirmado_nao_deixa_lugar_no_catalogo(monkeypatch):
    _proibir_google(monkeypatch)
    id_google = f"{_PREFIXO}{uuid.uuid4().hex}"
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Clube Roxo", id_google)])[0]
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        dona = None
        try:
            dona, viagem, _p = await _montar_viagem(fabrica)
            plano, _c = await _preparar(
                fabrica, dona, viagem,
                [dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00")],
                {"r1": candidato},
            )
            await _executor(fabrica).cancelar(dona, viagem, plano.id_da_confirmacao)
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 0
                assert con.execute("SELECT situacao FROM confirmacoes WHERE id = %s", (plano.id_da_confirmacao,)).fetchone() == ("cancelada",)
        finally:
            await _limpar(fabrica, dona)
            await motor.dispose()

    asyncio.run(executar())


def test_corrida_no_id_google_nao_derruba_a_execucao(monkeypatch):
    _proibir_google(monkeypatch)
    id_google = f"{_PREFIXO}{uuid.uuid4().hex}"
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Clube Corrida", id_google)])[0]
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        dona = None
        try:
            dona, viagem, _p = await _montar_viagem(fabrica)
            plano, _c = await _preparar(
                fabrica, dona, viagem,
                [dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00")],
                {"r1": candidato},
            )
            # Outra conta cria o mesmo lugar logo depois da primeira leitura da execução.
            async with fabrica() as outra:
                from app.modelos.lugar import Lugar

                await LugarRepository(outra).adicionar(
                    Lugar(
                        id_google=id_google, nome_do_lugar="Clube Corrida", tipo_busca="busca_de_texto_no_google",
                        latitude=Decimal("-12.97"), longitude=Decimal("-38.51"),
                    )
                )
                await outra.commit()

            leituras = []
            original = LugarRepository.buscar_por_id_google

            async def cega_na_primeira(self, g):
                leituras.append(g)
                return None if len(leituras) == 1 else await original(self, g)

            monkeypatch.setattr(LugarRepository, "buscar_por_id_google", cega_na_primeira)
            resultado = await _executor(fabrica).confirmar(dona, viagem, plano.id_da_confirmacao)

            assert resultado.plano.executada is True and len(leituras) >= 2
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 1  # reaproveitado, não duplicado
                assert con.execute(
                    "SELECT count(*) FROM paradas p JOIN lugares l ON l.id = p.id_lugar WHERE l.id_google = %s", (id_google,)
                ).fetchone() == (1,)
        finally:
            await _limpar(fabrica, dona)
            await motor.dispose()

    asyncio.run(executar())


def test_uma_operacao_ruim_no_plano_nao_grava_nada_nem_o_lugar_da_primeira(monkeypatch):
    _proibir_google(monkeypatch)
    id_google = f"{_PREFIXO}{uuid.uuid4().hex}"
    candidato = recomendacoes.candidatos_da_pesquisa([_resultado("Clube Atomico", id_google)])[0]
    motor = criar_motor(_configuracao())
    fabrica = criar_fabrica_de_sessoes(motor)

    async def executar():
        dona = None
        try:
            dona, viagem, proposta = await _montar_viagem(fabrica)
            plano, contexto = await _preparar(
                fabrica, dona, viagem,
                [
                    dict(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="20:00", hora_de_fim="21:00"),
                    dict(operacao="alterar_horarios", numero_do_dia=1, nome_da_parada="Mercado", hora_de_inicio="09:30", hora_de_fim="10:30"),
                ],
                {"r1": candidato},
            )
            # Estraga a 2ª operação no JSON (parada inexistente), mantendo o mesmo hash de estado: a recusa
            # acontece dentro da execução, depois de a 1ª ter criado o lugar em memória da transação.
            async with fabrica() as sessao:
                linha = await sessao.get(Confirmacao, plano.id_da_confirmacao)
                operacoes = [dict(item) for item in linha.operacoes]
                operacoes[1]["id_da_parada"] = str(uuid.uuid4())
                linha.operacoes = operacoes
                await sessao.commit()

            with pytest.raises(ExecucaoRecusada) as erro:
                await _executor(fabrica).confirmar(dona, viagem, plano.id_da_confirmacao)
            assert erro.value.motivo == "parada"
            with psycopg.connect(dbname=BANCO) as con:
                assert _contagem(con, "lugares", f"WHERE id_google = '{id_google}'") == 0
                assert _contagem(con, "paradas") == 2
                assert con.execute("SELECT hora_de_inicio FROM paradas WHERE nome_da_parada = 'Mercado'").fetchone() == (time(9, 0),)
                assert con.execute("SELECT situacao FROM confirmacoes WHERE id = %s", (plano.id_da_confirmacao,)).fetchone() == ("pendente",)
        finally:
            await _limpar(fabrica, dona)
            await motor.dispose()

    asyncio.run(executar())


async def _limpar(fabrica, dona):
    """Só o resíduo destes testes: a conta (e o que cai em cascata) e os lugares com o prefixo deste arquivo."""

    if dona is not None:
        async with fabrica() as sessao:
            if await UsuarioServico(sessao).existe(dona, dona):
                await excluir_conta_de_teste(sessao, dona)
    async with fabrica() as sessao:
        await sessao.execute(text("DELETE FROM lugares WHERE id_google LIKE :p"), {"p": f"{_PREFIXO}%"})
        await sessao.commit()
