"""T14-71: o lock de linha da proposta, com DUAS conexões reais no banco isolado `viagen_auditoria`.

Duas conexões só enxergam uma à outra se os dados estiverem confirmados, então o teste confirma uma conta de teste
com prefixo `e5lock` e a REMOVE no `finally` (o `DELETE` da conta leva a cascata; nenhum outro dado é tocado). Nada
é chamado fora do banco (sem Google, sem OpenAI).
"""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.parada import Parada
from app.modelos.proposta import Proposta
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.repositorios.proposta import PropostaRepository
from app.servicos.acesso import bloquear_proposta
from app.servicos.parada import ParadaServico
from app.esquemas.parada import AtualizacaoDeParada

registrar_modelos()
BANCO = "viagen_auditoria"


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
        viagen_banco_nome=BANCO, viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="",
    )


async def _montar(fabrica):
    async with fabrica() as s:
        u = Usuario(nome_completo="e5lock", email=f"e5lock-{uuid.uuid4().hex[:10]}@exemplo.com", senha_protegida="x",
                    data_aceite_termos=datetime(2026, 11, 1, tzinfo=timezone.utc))
        s.add(u); await s.flush()
        v = Viagem(id_do_usuario=u.id, local_de_partida="Casa", quantidade_de_dias=1, quantidade_de_viajantes=1,
                   data_de_inicio=date(2026, 12, 1), faixa_de_orcamento="nao_definido")
        s.add(v); await s.flush()
        p = Proposta(id_da_viagem=v.id, numero_da_proposta=1, data_inicio=date(2026, 12, 1), quantidade_de_dias=1)
        s.add(p); await s.flush()
        d = DiaRoteiro(id_proposta=p.id, numero_do_dia=1, data_dia=date(2026, 12, 1)); s.add(d); await s.flush()
        par = Parada(id_do_dia=d.id, ordem_no_dia=1, nome_da_parada="Antes", cidade="Lisboa", pais="Portugal",
                     horario_visita="ainda_nao_verificado", tipo_da_parada="atracao")
        s.add(par); await s.flush()
        await s.commit()
        return u.id, v.id, p.id, d.id, par.id


async def _limpar(fabrica, id_do_usuario):
    async with fabrica() as s:
        await s.execute(text("DELETE FROM usuarios WHERE id = :i"), {"i": id_do_usuario})
        await s.commit()


async def _cenario(fabrica, id_da_parada_em_ordem, usar_lock: bool, monkeypatch):
    u, v, p, d, parada = await _montar(fabrica)
    ordem: list[str] = []
    travou = asyncio.Event()
    try:
        if not usar_lock:
            async def sem_lock(*_a, **_k):
                return None

            monkeypatch.setattr("app.servicos.parada.bloquear_proposta", sem_lock)

        async def execucao():  # faz o papel da execução de confirmação: trava, "lê e decide", demora, grava, confirma
            async with fabrica() as s1:
                await bloquear_proposta(PropostaRepository(s1), p)
                travou.set()
                await asyncio.sleep(0.6)
                await s1.execute(text("UPDATE paradas SET nome_da_parada = 'Execucao' WHERE id = :i"), {"i": parada})
                ordem.append("execucao_commit")
                await s1.commit()

        async def edicao_manual():
            await travou.wait()
            async with fabrica() as s2:
                await ParadaServico(s2).atualizar(u, v, p, d, parada, AtualizacaoDeParada(comentario="manual"))
                ordem.append("edicao_fim")

        await asyncio.gather(execucao(), edicao_manual())
        async with fabrica() as s:
            linha = (await s.execute(text("SELECT nome_da_parada, comentario FROM paradas WHERE id = :i"), {"i": parada})).one()
        return ordem, tuple(linha)
    finally:
        await _limpar(fabrica, u)


@pytest.fixture
def fabrica_real():
    motor = criar_motor(_configuracao())
    yield criar_fabrica_de_sessoes(motor)
    asyncio.run(motor.dispose())


def test_o_lock_da_proposta_serializa_a_edicao_manual_com_a_execucao(fabrica_real, monkeypatch):
    ordem, (nome, comentario) = asyncio.run(_cenario(fabrica_real, None, True, monkeypatch))

    assert ordem == ["execucao_commit", "edicao_fim"]  # a edição manual esperou a execução confirmar
    assert nome == "Execucao" and comentario == "manual"  # as duas valeram; nada se perdeu


def test_sem_o_lock_a_edicao_manual_termina_antes_da_execucao_confirmar(fabrica_real, monkeypatch):
    """Controle: prova que o teste acima mede o lock (sem ele a edição passa por cima da execução em andamento)."""

    ordem, _linha = asyncio.run(_cenario(fabrica_real, None, False, monkeypatch))

    assert ordem == ["edicao_fim", "execucao_commit"]


def test_o_lock_da_proposta_bloqueia_outra_conexao_ate_o_commit(fabrica_real):
    async def executar():
        u, _v, p, _d, _par = await _montar(fabrica_real)
        try:
            async with fabrica_real() as s1, fabrica_real() as s2:
                await bloquear_proposta(PropostaRepository(s1), p)
                await s2.execute(text("SET LOCAL lock_timeout = '300ms'"))
                with pytest.raises(Exception) as erro:  # LockNotAvailable → OperationalError
                    await bloquear_proposta(PropostaRepository(s2), p)
                assert "lock" in str(erro.value).lower()
                await s2.rollback()
                await s1.commit()  # solta
                await s2.execute(text("SET LOCAL lock_timeout = '300ms'"))
                assert (await bloquear_proposta(PropostaRepository(s2), p)).id == p
                await s2.rollback()
        finally:
            await _limpar(fabrica_real, u)

    asyncio.run(executar())


# -- E5-R2 / T14-86: confirmar x excluir a proposta (DELETE cascateia para confirmacoes) --------------------


async def _montar_com_confirmacao(fabrica):
    u, v, p, d, par = await _montar(fabrica)
    async with fabrica() as s:
        c = (await s.execute(text(
            "INSERT INTO confirmacoes (id_do_usuario, id_da_viagem, id_proposta, tipo, entidade, referencia, explicacao, estado)"
            " VALUES (:u, :v, :p, 'alterar_horarios', 'parada', 'r', 'x', 'e') RETURNING id"),
            {"u": u, "v": v, "p": p})).scalar_one()
        await s.commit()
    return u, v, p, c


async def _confirmar_x_excluir(fabrica):
    from app.servicos.proposta import PropostaServico

    u, v, p, c = await _montar_com_confirmacao(fabrica)
    saida: dict = {}
    a_travou, b_esperando = asyncio.Event(), asyncio.Event()
    try:
        async def execucao():  # A: trava a confirmação (como _linha_pendente) e depois a proposta (como _confirmar)
            async with fabrica() as s1:
                await s1.execute(text("SELECT id FROM confirmacoes WHERE id = :c FOR UPDATE"), {"c": c})
                a_travou.set()
                await b_esperando.wait()
                await asyncio.sleep(0.3)  # a exclusão já está esperando
                try:
                    await bloquear_proposta(PropostaRepository(s1), p)
                    await s1.commit()
                    saida["A"] = "ok"
                except Exception as erro:  # noqa: BLE001
                    saida["A"] = f"{type(erro).__name__}"

        async def exclusao():  # B: PropostaServico.excluir
            await a_travou.wait()
            async with fabrica() as s2:
                try:
                    tarefa = asyncio.ensure_future(PropostaServico(s2).excluir(u, v, p))
                    await asyncio.sleep(0.1)
                    b_esperando.set()
                    await tarefa
                    saida["B"] = "ok"
                except Exception as erro:  # noqa: BLE001
                    b_esperando.set()
                    saida["B"] = f"{type(erro).__name__}"

        await asyncio.wait_for(asyncio.gather(execucao(), exclusao()), timeout=20)
        return saida
    finally:
        await _limpar(fabrica, u)


def test_excluir_a_proposta_nao_entra_em_deadlock_com_a_execucao_de_uma_confirmacao(fabrica_real):
    assert asyncio.run(_confirmar_x_excluir(fabrica_real)) == {"A": "ok", "B": "ok"}


def test_controle_sem_travar_as_confirmacoes_antes_o_deadlock_acontece(fabrica_real, monkeypatch):
    """Prova que o teste acima mede o defeito: com a ordem antiga (proposta antes das confirmações) a exclusão cai em deadlock."""

    async def sem_confirmacoes(propostas, id_da_proposta, *, confirmacoes=None):
        return await bloquear_proposta(propostas, id_da_proposta)

    monkeypatch.setattr("app.servicos.proposta.bloquear_proposta", sem_confirmacoes)
    resultado = asyncio.run(_confirmar_x_excluir(fabrica_real))
    assert "OperationalError" in resultado.values()  # DeadlockDetected numa das duas


def test_excluir_proposta_de_outra_conta_da_404_sem_travar_a_linha_alheia(fabrica_real):
    from app.erros import RecursoNaoEncontrado
    from app.servicos.proposta import PropostaServico

    async def executar():
        u1, v1, _p1, _c1 = await _montar_com_confirmacao(fabrica_real)
        u2, v2, p2, _c2 = await _montar_com_confirmacao(fabrica_real)
        try:
            async with fabrica_real() as s_dono, fabrica_real() as s_outro:
                await bloquear_proposta(PropostaRepository(s_dono), p2)  # a dona está com a proposta travada
                await s_outro.execute(text("SET LOCAL lock_timeout = '300ms'"))
                with pytest.raises(RecursoNaoEncontrado):  # a posse é conferida ANTES do lock: 404 imediato, sem esperar
                    await PropostaServico(s_outro).excluir(u1, v1, p2)
                await s_dono.rollback()
        finally:
            await _limpar(fabrica_real, u1)
            await _limpar(fabrica_real, u2)

    asyncio.run(executar())
