"""T14-06 entrega 2 e T14-74: geração do rascunho e 2ª rodada sem transação aberta durante o Google, com
PostgreSQL REAL (`viagen_auditoria`) e DUAS conexões.

Cada teste confirma uma conta de teste (prefixo `t14p`) e a REMOVE no `finally` (cascata); os lugares do catálogo
criados pelo Google simulado (`id_google` com `t14p-`) também saem. Nada é chamado fora do banco: o Google e a OpenAI
são simulados e **nenhuma rede é usada**.
"""

import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.configuracao import Configuracao
from app.esquemas.parada import AtualizacaoDeParada
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.ia.prompts.saida import ParadaSubstituta, SaidaDeSubstituicao
from app.ia.cliente import UsoDaSubstituicao
from app.modelos.destino import Destino
from app.modelos.usuario import Usuario
from app.modelos.viagem import Viagem
from app.persistencia import criar_fabrica_de_sessoes, criar_motor, registrar_modelos
from app.servicos.parada import ParadaServico
from app.servicos.proposta import PropostaServico
from tests.test_auditoria_persistencia import BANCO as BANCO_PADRAO, _garantir_banco
from tests.test_ia_geracao_roteiro import _parada, _saida, _segunda, _uso

registrar_modelos()
# Convenção dos testes de banco: `viagen_auditoria` (nunca `viagen`). `VIAGEN_BANCO_T14POS` aponta outro banco quando a
# janela do `viagen_auditoria` é de outro agente.
BANCO = os.environ.get("VIAGEN_BANCO_T14POS", BANCO_PADRAO)
MARCA = "t14p"


@pytest.fixture(scope="module", autouse=True)
def banco_isolado():
    assert BANCO != "viagen"
    if BANCO == BANCO_PADRAO:
        _garantir_banco()
    yield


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
        openai_timeout=30,
    )


async def _montar(fabrica):
    async with fabrica() as s:
        u = Usuario(
            nome_completo=MARCA,
            email=f"{MARCA}-{uuid.uuid4().hex[:10]}@exemplo.com",
            senha_protegida="x",
            data_aceite_termos=datetime(2026, 11, 1, tzinfo=timezone.utc),
        )
        s.add(u)
        await s.flush()
        v = Viagem(
            id_do_usuario=u.id,
            local_de_partida="Salvador",
            quantidade_de_dias=1,
            quantidade_de_viajantes=2,
            data_de_inicio=date(2026, 12, 1),
            faixa_de_orcamento="nao_definido",
        )
        s.add(v)
        await s.flush()
        s.add(
            Destino(
                id_da_viagem=v.id,
                ordem_do_destino=1,
                nome_destino="Salvador",
                cidade="Salvador",
                pais="Brasil",
                sigla_do_pais="BR",
            )
        )
        await s.commit()
        return u.id, v.id


async def _limpar(fabrica, id_do_usuario):
    async with fabrica() as s:
        await s.execute(text("DELETE FROM usuarios WHERE id = :i"), {"i": id_do_usuario})
        await s.execute(text("DELETE FROM lugares WHERE id_google LIKE :m"), {"m": f"{MARCA}-%"})
        await s.commit()


async def _ociosas_em_transacao(fabrica) -> int:
    """Conexões deste banco em `idle in transaction`, fora a que consulta."""

    async with fabrica() as s:
        return (
            await s.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = :d AND state = 'idle in transaction' "
                    "AND pid <> pg_backend_pid()"
                ),
                {"d": BANCO},
            )
        ).scalar_one()


async def _estado(fabrica, id_da_viagem):
    async with fabrica() as s:
        propostas = (
            await s.execute(
                text("SELECT id, status_exibicao, atual FROM propostas WHERE id_da_viagem = :v"), {"v": id_da_viagem}
            )
        ).all()
        geracoes = (
            await s.execute(
                text("SELECT status_geracao, codigo_erro, id_proposta_gerada FROM geracoes WHERE id_da_viagem = :v"),
                {"v": id_da_viagem},
            )
        ).all()
        return propostas, geracoes


def _resultado_do_google(nome: str) -> ResultadoDePesquisa:
    resultado = ResultadoDePesquisa(
        id_google=f"{MARCA}-{uuid.uuid4().hex[:8]}-{nome}",
        nome_do_lugar=nome,
        endereco_completo=f"Rua do {nome}, Salvador - BA, Brasil",
        cidade="Salvador",
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal("-12.9714"),
        longitude=Decimal("-38.5014"),
    )
    resultado._tipos = ["tourist_attraction", "point_of_interest"]
    resultado._tipo_principal = "tourist_attraction"
    return resultado


class GoogleSimulado:
    """Troca `pesquisar_no_google`. A cada consulta: mede as conexões ociosas em transação, roda o `gancho` (outra
    conexão mexendo no banco, por exemplo) e devolve o lugar só para os nomes `aceitos`."""

    def __init__(self, fabrica, aceitos: set[str], gancho=None) -> None:
        self.fabrica = fabrica
        self.aceitos = aceitos
        self.gancho = gancho
        self.ociosas: list[int] = []
        self.consultas: list[str] = []

    async def __call__(self, _configuracao, pedido, **_opcoes):
        self.consultas.append(pedido.texto)
        self.ociosas.append(await _ociosas_em_transacao(self.fabrica))
        if self.gancho is not None:
            await self.gancho(self)
        nome = next((n for n in self.aceitos if n.casefold() in pedido.texto.casefold()), None)
        return [_resultado_do_google(nome)] if nome else []


def _servico(fabrica, substituir=None):
    async def pedir(_configuracao, *, instrucoes, entrada):
        return _uso(_saida())

    async def sem_substitutas(_configuracao, *, instrucoes, entrada):
        return UsoDaSubstituicao(
            modelo="m", saida=SaidaDeSubstituicao(substitutas=[]), texto_enviado=1, texto_reusado=0, texto_resposta=1
        )

    return GeracaoDeRoteiroServico(
        fabrica, _configuracao(), solicitar=pedir, solicitar_substituicao=substituir or sem_substitutas
    )


@pytest.fixture
def fabrica_real():
    motor = criar_motor(_configuracao())
    yield criar_fabrica_de_sessoes(motor)
    asyncio.run(motor.dispose())


def _usar_google(monkeypatch, google):
    monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", google)


# ---------- T14-06 entrega 2: nada aberto durante o Google ----------


async def _caso_idle(fabrica, monkeypatch):
    u, v = await _montar(fabrica)
    visto: dict = {}
    try:

        async def gancho(google):
            if "propostas" not in visto:  # só na primeira consulta
                visto["propostas"], visto["geracoes"] = await _estado(fabrica, v)

        google = GoogleSimulado(fabrica, {"Mercado Modelo", "Elevador Lacerda"}, gancho)
        _usar_google(monkeypatch, google)
        resultado = await _servico(fabrica).gerar(u, v)
        return resultado, google, visto, await _estado(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_rascunho_ja_confirmado_e_nenhuma_conexao_aberta_durante_o_google(fabrica_real, monkeypatch):
    resultado, google, visto, (propostas, geracoes) = asyncio.run(_caso_idle(fabrica_real, monkeypatch))

    assert google.consultas, "o Google simulado precisa ter sido chamado"
    assert max(google.ociosas) == 0, f"conexões em 'idle in transaction' durante o Google: {google.ociosas}"
    # Durante a espera outra conexão já enxerga o rascunho (confirmado) e a geração ainda em andamento.
    assert [(p.status_exibicao, p.atual) for p in visto["propostas"]] == [("rascunho", False)]
    assert [g.status_geracao for g in visto["geracoes"]] == ["em_andamento"]
    # No fim: concluída, com os lugares ligados.
    assert resultado.geracao.status_geracao == "concluida"
    assert [g.status_geracao for g in geracoes] == ["concluida"]
    assert all(p.id_lugar is not None for dia in resultado.dias for p in dia.paradas)
    assert resultado.rascunho_editado_durante_a_geracao is False


async def _caso_exclusao_durante_o_google(fabrica, monkeypatch):
    u, v = await _montar(fabrica)
    try:

        async def gancho(google):
            if getattr(google, "excluiu", False):
                return
            google.excluiu = True
            propostas, _ = await _estado(fabrica, v)
            async with fabrica() as s:
                await PropostaServico(s).excluir(u, v, propostas[0].id)

        google = GoogleSimulado(fabrica, {"Mercado Modelo"}, gancho)
        _usar_google(monkeypatch, google)
        resultado = await _servico(fabrica).gerar(u, v)
        return resultado, await _estado(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_rascunho_excluido_durante_o_google_fecha_a_geracao_sem_proposta(fabrica_real, monkeypatch):
    resultado, (propostas, geracoes) = asyncio.run(_caso_exclusao_durante_o_google(fabrica_real, monkeypatch))

    assert propostas == []
    assert resultado.proposta is None and resultado.dias == []
    assert resultado.geracao.status_geracao == "falhou" and resultado.geracao.codigo_erro == "rascunho_removido"
    assert [(g.status_geracao, g.codigo_erro, g.id_proposta_gerada) for g in geracoes] == [
        ("falhou", "rascunho_removido", None)
    ]


async def _caso_google_falha(fabrica, monkeypatch):
    from app.mapas.erros import GoogleMapsIndisponivel

    u, v = await _montar(fabrica)
    try:

        async def pesquisar(*_a, **_k):
            raise GoogleMapsIndisponivel()

        _usar_google(monkeypatch, pesquisar)
        resultado = await _servico(fabrica).gerar(u, v)
        return resultado, await _estado(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_falha_do_google_mantem_o_rascunho_sem_lugares_e_avisa(fabrica_real, monkeypatch):
    resultado, (propostas, geracoes) = asyncio.run(_caso_google_falha(fabrica_real, monkeypatch))

    assert resultado.geracao.status_geracao == "bloqueada"
    assert [(p.status_exibicao, p.atual) for p in propostas] == [("rascunho", False)]
    assert all(p.id_lugar is None for dia in resultado.dias for p in dia.paradas)
    assert any("mapa" in aviso.lower() for aviso in resultado.avisos)


# ---------- T14-74: a 2ª rodada não passa por cima da edição da pessoa ----------


def _substituta(nome="Museu de Arte da Bahia", ordem=2):
    async def substituir(_configuracao, *, instrucoes, entrada):
        return UsoDaSubstituicao(
            modelo="m",
            saida=SaidaDeSubstituicao(
                substitutas=[
                    ParadaSubstituta.model_validate(
                        {
                            "numero_do_dia": 1,
                            "ordem_no_dia": ordem,
                            "tipo_da_parada": "atracao",
                            "nome_da_parada": nome,
                            "atividade_principal": "Percorrer as salas do acervo",
                            "descricao": "Museu no centro com peças da arte baiana.",
                            "destaques": ["Acervo baiano"],
                            "dicas": ["Reserve duas horas."],
                            "comentario": "Estimativa de planejamento.",
                        }
                    )
                ]
            ),
            texto_enviado=1,
            texto_reusado=0,
            texto_resposta=1,
        )

    return substituir


async def _caso_segunda_rodada(fabrica, monkeypatch, editar: bool):
    u, v = await _montar(fabrica)
    try:
        # 1ª passada: só o Mercado é confirmado. A 2ª rodada troca o "Elevador Lacerda" pelo "Museu".
        google = GoogleSimulado(fabrica, {"Mercado Modelo", "Museu de Arte da Bahia"})
        _usar_google(monkeypatch, google)
        servico = _servico(fabrica, _substituta())
        original = servico._solicitar_substituicao

        async def substituir_e_editar(*a, **k):
            if editar:  # a pessoa edita o rascunho enquanto a OpenAI "pensa"
                propostas, _ = await _estado(fabrica, v)
                async with fabrica() as s:
                    ids = (
                        await s.execute(
                            text(
                                "SELECT p.id, p.id_do_dia FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia "
                                "WHERE d.id_proposta = :p AND p.nome_da_parada = 'Elevador Lacerda'"
                            ),
                            {"p": propostas[0].id},
                        )
                    ).one()
                async with fabrica() as s:
                    await ParadaServico(s).atualizar(
                        u, v, propostas[0].id, ids.id_do_dia, ids.id, AtualizacaoDeParada(comentario="meu comentário")
                    )
            return await original(*a, **k)

        servico._solicitar_substituicao = substituir_e_editar
        resultado = await servico.gerar(u, v)
        async with fabrica() as s:
            paradas = (
                await s.execute(
                    text(
                        "SELECT p.nome_da_parada, p.comentario, p.id_lugar FROM paradas p "
                        "JOIN dias_roteiro d ON d.id = p.id_do_dia ORDER BY p.ordem_no_dia"
                    )
                )
            ).all()
        return resultado, paradas
    finally:
        await _limpar(fabrica, u)


def test_2a_rodada_sem_edicao_aplica_a_substituta_e_liga_o_lugar(fabrica_real, monkeypatch):
    resultado, paradas = asyncio.run(_caso_segunda_rodada(fabrica_real, monkeypatch, editar=False))

    assert resultado.rascunho_editado_durante_a_geracao is False
    assert [p.nome_da_parada for p in paradas] == ["Mercado Modelo", "Museu de Arte da Bahia"]
    assert all(p.id_lugar is not None for p in paradas)
    assert [p.nome_da_parada for p in resultado.dias[0].paradas] == ["Mercado Modelo", "Museu de Arte da Bahia"]


def test_2a_rodada_nao_grava_quando_a_pessoa_editou_o_rascunho(fabrica_real, monkeypatch):
    resultado, paradas = asyncio.run(_caso_segunda_rodada(fabrica_real, monkeypatch, editar=True))

    assert resultado.rascunho_editado_durante_a_geracao is True
    assert any("alterou o rascunho" in aviso for aviso in resultado.avisos)
    # A edição da pessoa foi mantida e a substituta NÃO entrou.
    assert [(p.nome_da_parada, p.comentario) for p in paradas] == [
        ("Mercado Modelo", "Estimativa de planejamento. Horário de planejamento, sem funcionamento confirmado."),
        ("Elevador Lacerda", "meu comentário"),
    ]


# ---------- T14-74: o ciclo residual com a exclusão em cascata ----------


async def _caso_exclusao_x_gravacao_da_rodada(fabrica, monkeypatch):
    """A gravação da 2ª rodada trava a proposta; a exclusão (confirmações → proposta → cascata) espera e termina
    depois, sem deadlock."""

    import app.ia.orquestrador as orquestrador

    u, v = await _montar(fabrica)
    ordem: list[str] = []
    try:
        google = GoogleSimulado(fabrica, {"Mercado Modelo", "Museu de Arte da Bahia"})
        _usar_google(monkeypatch, google)
        travou = asyncio.Event()
        original = orquestrador._dias_gravados

        async def dias_gravados_devagar(sessao, id_da_proposta):
            resultado = await original(sessao, id_da_proposta)  # o lock da proposta já foi tomado antes disto
            travou.set()
            await asyncio.sleep(0.8)
            ordem.append("rodada_confirma")
            return resultado

        monkeypatch.setattr(orquestrador, "_dias_gravados", dias_gravados_devagar)

        async def excluir():
            await travou.wait()
            propostas, _ = await _estado(fabrica, v)
            async with fabrica() as s:
                await PropostaServico(s).excluir(u, v, propostas[0].id)
                ordem.append("exclusao_fim")

        servico = _servico(fabrica, _substituta())
        resultado, _ = await asyncio.wait_for(asyncio.gather(servico.gerar(u, v), excluir()), timeout=30)
        return ordem, resultado, await _estado(fabrica, v)
    finally:
        await _limpar(fabrica, u)


def test_exclusao_da_proposta_espera_a_gravacao_da_rodada_sem_deadlock(fabrica_real, monkeypatch):
    ordem, resultado, (propostas, _geracoes) = asyncio.run(_caso_exclusao_x_gravacao_da_rodada(fabrica_real, monkeypatch))

    assert ordem == ["rodada_confirma", "exclusao_fim"]  # a exclusão só terminou depois de a rodada soltar o lock
    assert propostas == []


# ---------- B1 (revisão): o fechamento da geração não segura `paradas` ao pedir a proposta ----------


async def _caso_fechamento(fabrica, monkeypatch, modo):
    import app.ia.orquestrador as orq
    from sqlalchemy.exc import OperationalError  # noqa: F401

    u, v = await _montar(fabrica)
    info: dict = {}
    real = orq.bloquear_proposta
    try:
        _usar_google(monkeypatch, GoogleSimulado(fabrica, {"Mercado Modelo", "Elevador Lacerda"}))
        chamadas = {"n": 0}

        async def espiao(repositorio, id_da_proposta, *a, **k):
            chamadas["n"] += 1
            if chamadas["n"] == 1:  # o de `_gravar`
                async with fabrica() as outra:
                    try:
                        await outra.execute(
                            text(
                                "SELECT p.id FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia "
                                "WHERE d.id_proposta = :p FOR UPDATE NOWAIT"
                            ),
                            {"p": id_da_proposta},
                        )
                        info["paradas_livres"] = True
                    except Exception:  # noqa: BLE001
                        info["paradas_livres"] = False
                    await outra.rollback()
                if modo == "excluir":

                    async def excluir():
                        try:
                            async with fabrica() as s:
                                await PropostaServico(s).excluir(u, v, id_da_proposta)
                            return "ok"
                        except Exception as erro:  # noqa: BLE001
                            return f"{type(erro).__name__}: {type(getattr(erro, 'orig', erro)).__name__}"

                    info["tarefa"] = asyncio.create_task(excluir())
                    await asyncio.sleep(0.8)  # a exclusão chega à parada (ou fica presa nela)
            return await real(repositorio, id_da_proposta, *a, **k)

        monkeypatch.setattr(orq, "bloquear_proposta", espiao)
        resultado = await asyncio.wait_for(_servico(fabrica).gerar(u, v), timeout=60)
        info["geracao"] = (resultado.geracao.status_geracao, resultado.geracao.codigo_erro)
        if "tarefa" in info:
            info["exclusao"] = await asyncio.wait_for(info.pop("tarefa"), timeout=30)
        return info
    finally:
        await _limpar(fabrica, u)


def test_fechamento_da_geracao_nao_segura_paradas_ao_pedir_a_proposta(fabrica_real, monkeypatch):
    info = asyncio.run(_caso_fechamento(fabrica_real, monkeypatch, "livre"))

    assert info["paradas_livres"] is True  # sem o commit, outra conexão não consegue travar as paradas (NOWAIT)


def test_exclusao_do_rascunho_no_fechamento_nao_da_deadlock(fabrica_real, monkeypatch):
    info = asyncio.run(_caso_fechamento(fabrica_real, monkeypatch, "excluir"))

    assert info["exclusao"] == "ok"
    assert info["geracao"] == ("falhou", "rascunho_removido")


# ---------- R1: a viagem excluída durante a geração não vira erro 500 ----------


async def _caso_viagem_excluida(fabrica, monkeypatch):
    u, v = await _montar(fabrica)
    try:

        async def gancho(google):
            if getattr(google, "excluiu", False):
                return
            google.excluiu = True
            async with fabrica() as s:
                await s.execute(text("DELETE FROM viagens WHERE id = :v"), {"v": v})
                await s.commit()

        _usar_google(monkeypatch, GoogleSimulado(fabrica, {"Mercado Modelo"}, gancho))
        try:
            await _servico(fabrica).gerar(u, v)
        except Exception as erro:  # noqa: BLE001
            return erro
        return None
    finally:
        await _limpar(fabrica, u)


def test_viagem_excluida_durante_a_geracao_cai_em_recurso_nao_encontrado(fabrica_real, monkeypatch):
    from app.erros import RecursoNaoEncontrado

    erro = asyncio.run(_caso_viagem_excluida(fabrica_real, monkeypatch))

    assert isinstance(erro, RecursoNaoEncontrado), repr(erro)


# ---------- R2/R7: aprovação/vigência e horário editados durante a geração ----------


async def _caso_proposta_aprovada(fabrica, monkeypatch, vigente: bool):
    u, v = await _montar(fabrica)
    try:
        _usar_google(monkeypatch, GoogleSimulado(fabrica, {"Mercado Modelo", "Museu de Arte da Bahia"}))
        servico = _servico(fabrica, _substituta())
        original = servico._solicitar_substituicao

        async def aprovar_e_substituir(*a, **k):
            async with fabrica() as s:
                await s.execute(
                    text("UPDATE propostas SET status_exibicao = 'aprovado', atual = :a WHERE id_da_viagem = :v"),
                    {"v": v, "a": vigente},
                )
                await s.commit()
            return await original(*a, **k)

        servico._solicitar_substituicao = aprovar_e_substituir
        resultado = await servico.gerar(u, v)
        async with fabrica() as s:
            nomes = (
                await s.execute(
                    text(
                        "SELECT p.nome_da_parada FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia "
                        "ORDER BY p.ordem_no_dia"
                    )
                )
            ).scalars().all()
        return resultado, nomes
    finally:
        await _limpar(fabrica, u)


@pytest.mark.parametrize("vigente", [False, True])
def test_2a_rodada_nao_grava_em_proposta_aprovada_ou_vigente(fabrica_real, monkeypatch, vigente):
    resultado, nomes = asyncio.run(_caso_proposta_aprovada(fabrica_real, monkeypatch, vigente))

    assert resultado.rascunho_editado_durante_a_geracao is True
    assert nomes == ["Mercado Modelo", "Elevador Lacerda"]  # a substituta NÃO entrou


async def _caso_renumerar(fabrica, monkeypatch, editar_horario: bool, aprovar: bool = False):
    u, v = await _montar(fabrica)
    try:
        _usar_google(monkeypatch, GoogleSimulado(fabrica, {"Mercado Modelo", "Museu de Arte da Bahia"}))

        async def pedir(_c, *, instrucoes, entrada):
            fora_de_ordem = [
                _parada(ordem_no_dia=1, nome_da_parada="Elevador Lacerda", hora_de_inicio="14:00:00", hora_de_fim="16:00:00"),
                _segunda(ordem_no_dia=2, nome_da_parada="Mercado Modelo", hora_de_inicio="09:00:00", hora_de_fim="11:00:00"),
            ]
            return _uso(_saida(fora_de_ordem))

        servico = GeracaoDeRoteiroServico(
            fabrica, _configuracao(), solicitar=pedir, solicitar_substituicao=_substituta(ordem=1)
        )
        renumerar = servico._renumerar

        async def mexer_e_renumerar(*a, **k):
            if editar_horario or aprovar:
                async with fabrica() as s:
                    if editar_horario:
                        await s.execute(
                            text("UPDATE paradas SET hora_de_inicio = '08:00' WHERE nome_da_parada = 'Mercado Modelo'")
                        )
                    if aprovar:
                        await s.execute(text("UPDATE propostas SET status_exibicao = 'aprovado' WHERE id_da_viagem = :v"), {"v": v})
                    await s.commit()
            return await renumerar(*a, **k)

        servico._renumerar = mexer_e_renumerar
        resultado = await servico.gerar(u, v)
        async with fabrica() as s:
            linhas = (
                await s.execute(
                    text(
                        "SELECT p.nome_da_parada, p.ordem_no_dia FROM paradas p JOIN dias_roteiro d ON d.id = p.id_do_dia "
                        "ORDER BY p.ordem_no_dia"
                    )
                )
            ).all()
        return resultado, [(n, o) for n, o in linhas]
    finally:
        await _limpar(fabrica, u)


def test_reordenacao_final_sem_edicao_ordena_por_horario_apos_a_2a_rodada(fabrica_real, monkeypatch):
    resultado, linhas = asyncio.run(_caso_renumerar(fabrica_real, monkeypatch, False))

    assert resultado.rascunho_editado_durante_a_geracao is False
    assert linhas == [("Mercado Modelo", 1), ("Museu de Arte da Bahia", 2)]


def test_reordenacao_final_nao_aplica_se_o_horario_foi_editado(fabrica_real, monkeypatch):
    resultado, linhas = asyncio.run(_caso_renumerar(fabrica_real, monkeypatch, True))

    assert resultado.rascunho_editado_durante_a_geracao is True
    assert linhas == [("Museu de Arte da Bahia", 1), ("Mercado Modelo", 2)]  # ordem original mantida


def test_reordenacao_final_nao_aplica_se_a_proposta_foi_aprovada(fabrica_real, monkeypatch):
    resultado, linhas = asyncio.run(_caso_renumerar(fabrica_real, monkeypatch, False, aprovar=True))

    assert resultado.rascunho_editado_durante_a_geracao is True
    assert linhas == [("Museu de Arte da Bahia", 1), ("Mercado Modelo", 2)]
