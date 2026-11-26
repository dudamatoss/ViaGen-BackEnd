"""T14-50 (BE): quando a OpenAI falha ou está ausente, a fala da pessoa não fica na conversa. PostgreSQL REAL e DUAS
conexões (`viagen_auditoria`, ou o banco de `VIAGEN_BANCO_T14POS`). Conta com prefixo `t14f`, removida no `finally`."""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.ia.assistente import AssistenteServico
from app.ia.erros import ChaveDaOpenAIAusente, OpenAIIndisponivel, PrazoDaOpenAIEsgotado
from app.modelos.destino import Destino
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from tests.test_auditoria_persistencia import BANCO as BANCO_PADRAO, _garantir_banco
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos

registrar_modelos()
BANCO = os.environ.get("VIAGEN_BANCO_T14POS", BANCO_PADRAO)  # convenção dos testes de banco; nunca `viagen`


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert BANCO != "viagen"
    if BANCO == BANCO_PADRAO:
        _garantir_banco()
    yield


def _configuracao(**trocas) -> Configuracao:
    dados = dict(
        _env_file=None, viagen_ambiente="local", viagen_banco_host="localhost", viagen_banco_porta=5432,
        viagen_banco_nome=BANCO, viagen_banco_usuario=os.environ.get("USER", ""), viagen_banco_senha="",
        openai_api_key="chave-de-teste", openai_model="modelo-de-teste", openai_timeout=30,
    )
    dados.update(trocas)
    return Configuracao(**dados)


async def _montar(fabrica):
    async with fabrica() as s:
        u = Usuario(nome_completo="t14f", email=f"t14f-{uuid.uuid4().hex[:10]}@exemplo.com", senha_protegida="x",
                    data_aceite_termos=datetime(2026, 11, 1, tzinfo=timezone.utc))
        s.add(u); await s.flush()
        v = Viagem(id_do_usuario=u.id, local_de_partida="Salvador", quantidade_de_dias=1, quantidade_de_viajantes=2,
                   data_de_inicio=date(2026, 12, 1), faixa_de_orcamento="nao_definido")
        s.add(v); await s.flush()
        s.add(Destino(id_da_viagem=v.id, ordem_do_destino=1, nome_destino="Salvador", cidade="Salvador",
                      pais="Brasil", sigla_do_pais="BR"))
        await s.commit()
        return u.id, v.id


async def _limpar(fabrica, u):
    async with fabrica() as s:
        await s.execute(text("DELETE FROM usuarios WHERE id = :i"), {"i": u})
        await s.commit()


async def _linhas(fabrica, v):
    async with fabrica() as s:
        mensagens = (await s.execute(text(
            "SELECT m.quem_escreveu, m.texto_da_mensagem, m.ordem_da_mensagem FROM mensagens m "
            "JOIN conversas c ON c.id = m.id_da_conversa WHERE c.id_da_viagem = :v ORDER BY m.ordem_da_mensagem"),
            {"v": v})).all()
        geracoes = (await s.execute(text(
            "SELECT status_geracao, codigo_erro, id_mensagem FROM geracoes WHERE id_da_viagem = :v ORDER BY data_pedido"),
            {"v": v})).all()
    return mensagens, geracoes


@pytest.fixture
def fabrica_real():
    motor = criar_motor(_configuracao())
    yield criar_fabrica_de_sessoes(motor)
    asyncio.run(motor.dispose())


async def _falhar(fabrica, erro, vezes=2, **config):
    u, v = await _montar(fabrica)
    try:
        async def pedir(_c, *, instrucoes, entrada):
            raise erro

        servico = AssistenteServico(fabrica, _configuracao(**config), solicitar=pedir, modo="legado")
        saidas = []
        for _ in range(vezes):
            try:
                saidas.append(await servico.conversar(u, v, "Quero baladas."))
            except Exception as e:  # noqa: BLE001
                saidas.append(e)
        return saidas, await _linhas(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_falha_da_openai_nao_deixa_a_fala_e_o_tentar_de_novo_nao_acumula(fabrica_real):
    saidas, (mensagens, geracoes) = asyncio.run(_falhar(fabrica_real, OpenAIIndisponivel()))

    assert mensagens == []
    assert all(s.fala_descartada is True and s.mensagem_do_usuario is None for s in saidas)
    assert [(g.status_geracao, g.codigo_erro, g.id_mensagem) for g in geracoes] == [
        ("falhou", "provedor_indisponivel", None)
    ] * 2


def test_prazo_esgotado_nao_grava_fala_nem_resposta(fabrica_real):
    saidas, (mensagens, _g) = asyncio.run(_falhar(fabrica_real, PrazoDaOpenAIEsgotado(), vezes=1))

    assert mensagens == []
    assert saidas[0].mensagem_do_assistente is None


def test_chave_ausente_sobe_o_erro_e_nao_deixa_a_fala(fabrica_real):
    saidas, (mensagens, geracoes) = asyncio.run(_falhar(fabrica_real, OpenAIIndisponivel(), vezes=2, openai_api_key=""))

    assert all(isinstance(s, ChaveDaOpenAIAusente) for s in saidas)
    assert mensagens == []
    assert [g.status_geracao for g in geracoes] == ["falhou", "falhou"]


async def _concorrente(fabrica):
    """Outra conexão grava uma fala depois da nossa enquanto a OpenAI falha: só a nossa é descartada."""

    u, v = await _montar(fabrica)
    try:
        async def pedir(_c, *, instrucoes, entrada):
            async with fabrica() as s:  # outro processo responde na mesma conversa durante a chamada
                await s.execute(text(
                    "INSERT INTO mensagens (id_da_conversa, ordem_da_mensagem, quem_escreveu, texto_da_mensagem) "
                    "SELECT c.id, 99, 'assistente', 'de outro turno' FROM conversas c WHERE c.id_da_viagem = :v"),
                    {"v": v})
                await s.commit()
            raise OpenAIIndisponivel()

        servico = AssistenteServico(fabrica, _configuracao(), solicitar=pedir, modo="legado")
        saida = await asyncio.wait_for(servico.conversar(u, v, "Quero baladas."), timeout=20)
        return saida, await _linhas(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_descartar_so_a_propria_fala_com_outra_conexao_escrevendo(fabrica_real):
    saida, (mensagens, _g) = asyncio.run(_concorrente(fabrica_real))

    assert saida.fala_descartada is True
    assert [(m.quem_escreveu, m.texto_da_mensagem) for m in mensagens] == [("assistente", "de outro turno")]


async def _com_outro_turno_em_voo(fabrica, outro_aberto: bool, status_do_outro: str = "em_andamento"):
    """R3: a fala F do texto igual é reaproveitada (M4). Outro processo tem uma geração aberta apontando para F."""

    u, v = await _montar(fabrica)
    try:
        async with fabrica() as s:
            c = (await s.execute(text(
                "INSERT INTO conversas (id_da_viagem) VALUES (:v) RETURNING id"), {"v": v})).scalar_one()
            f = (await s.execute(text(
                "INSERT INTO mensagens (id_da_conversa, ordem_da_mensagem, quem_escreveu, texto_da_mensagem) "
                "VALUES (:c, 1, 'usuario', 'Quero baladas.') RETURNING id"), {"c": c})).scalar_one()
            await s.execute(text(
                "INSERT INTO geracoes (id_da_viagem, origem, id_mensagem, status_geracao) "
                "VALUES (:v, 'ajuste_do_assistente', :f, :st)"), {"v": v, "f": f, "st": status_do_outro if outro_aberto else "falhou"})
            await s.commit()

        async def pedir(_c, *, instrucoes, entrada):
            raise OpenAIIndisponivel()

        servico = AssistenteServico(fabrica, _configuracao(), solicitar=pedir, modo="legado")
        saida = await servico.conversar(u, v, "Quero baladas.")
        return saida, f, await _linhas(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_fala_compartilhada_com_turno_em_voo_nao_e_apagada(fabrica_real):
    saida, f, (mensagens, _g) = asyncio.run(_com_outro_turno_em_voo(fabrica_real, True))

    assert [m.texto_da_mensagem for m in mensagens] == ["Quero baladas."]  # a fala do outro turno continua
    assert saida.fala_descartada is False and saida.mensagem_do_usuario.id == f


def test_fala_ja_respondida_por_outro_turno_concluido_nao_e_apagada(fabrica_real):
    """R3-sobra: o turno B reaproveitou F e já respondeu (`concluida`); a falha do turno A não pode apagar F."""

    saida, f, (mensagens, _g) = asyncio.run(_com_outro_turno_em_voo(fabrica_real, True, "concluida"))

    assert [m.texto_da_mensagem for m in mensagens] == ["Quero baladas."]
    assert saida.fala_descartada is False and saida.mensagem_do_usuario.id == f


def test_fala_reaproveitada_sem_outro_turno_e_descartada(fabrica_real):
    saida, _f, (mensagens, _g) = asyncio.run(_com_outro_turno_em_voo(fabrica_real, False))

    assert mensagens == [] and saida.fala_descartada is True


async def _orfa_com_geracao_fechada(fabrica):
    from app.modelos.mensagem import Mensagem
    from app.modelos.geracao import Geracao

    u, v = await _montar(fabrica)
    try:
        async with fabrica() as s:
            c = (await s.execute(text("INSERT INTO conversas (id_da_viagem) VALUES (:v) RETURNING id"), {"v": v})).scalar_one()
            f = (await s.execute(text(
                "INSERT INTO mensagens (id_da_conversa, ordem_da_mensagem, quem_escreveu, texto_da_mensagem) "
                "VALUES (:c, 1, 'usuario', 'oi') RETURNING id"), {"c": c})).scalar_one()
            g = (await s.execute(text(
                "INSERT INTO geracoes (id_da_viagem, origem, id_mensagem, status_geracao) "
                "VALUES (:v, 'ajuste_do_assistente', :f, 'falhou') RETURNING id"), {"v": v, "f": f})).scalar_one()
            await s.commit()
            fala = await s.get(Mensagem, f)
            geracao = await s.get(Geracao, g)
        servico = AssistenteServico(fabrica, _configuracao(), solicitar=None, modo="ferramentas")
        await servico._encerrar_orfa(v, geracao, descartar=fala)
        return await _linhas(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_encerrar_orfa_confirma_o_descarte_mesmo_com_a_geracao_ja_fechada(fabrica_real):
    mensagens, _g = asyncio.run(_orfa_com_geracao_fechada(fabrica_real))

    assert mensagens == []
