"""T18 / BE-A2 e BE-B: situação do rascunho, 409 de aprovação incompleta, CRUD de ponto obrigatório e retomada.

PostgreSQL REAL (`viagen_auditoria`, nunca `viagen`), conta de teste com a marca `t14p` removida no `finally` (cascata).
Google e OpenAI simulados: nenhuma rede, nenhum custo.
"""

import asyncio
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.erros import ConflitoComCodigo
from app.esquemas.parada import AtualizacaoDeParada
from app.esquemas.proposta import AtualizacaoDeProposta
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.modelos.dia_roteiro import DiaRoteiro
from app.modelos.geracao import Geracao
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada
from app.modelos.ponto_destino import PontoDestino
from app.modelos.proposta import Proposta
from app.servicos.geracao import GeracaoServico
from app.servicos.parada import ParadaServico
from app.servicos.pendencias import situacao_da_proposta
from app.servicos.proposta import PropostaServico
from app.servicos.roteiro_completo import RoteiroCompletoServico
from tests.test_geracao_fora_da_transacao_integracao import (  # noqa: F401  (fixtures e utilitários do mesmo banco isolado)
    MARCA,
    _configuracao,
    _limpar,
    _montar,
    _servico,
    banco_isolado,
    fabrica_real,
)

pytestmark = pytest.mark.guardas_t18_reais


def _agora():
    return datetime.now(timezone.utc)


async def _destino_e_ponto(sessao, id_da_viagem):
    from app.modelos.destino import Destino

    destino = (await sessao.execute(select(Destino).where(Destino.id_da_viagem == id_da_viagem))).scalar_one()
    destino.id_google_cidade = None
    sessao.add(
        PontoDestino(id_do_destino=destino.id, ordem=1, nome="Cristo Redentor", id_google=f"{MARCA}-cristo-0001", cidade="Salvador", pais="Brasil")
    )
    await sessao.flush()


def _lugar(nome, sufixo, latitude="-12.9714", longitude="-38.5014", cidade="Salvador"):
    return Lugar(
        id_google=f"{MARCA}-{sufixo}",
        nome_do_lugar=nome,
        endereco_completo=f"Rua do {nome}, {cidade} - BA, Brasil",
        cidade=cidade,
        pais="Brasil",
        sigla_do_pais="BR",
        latitude=Decimal(latitude),
        longitude=Decimal(longitude),
        tipo_busca="busca_de_texto_no_google",
    )


async def _rascunho(fabrica, id_da_viagem, *, bloqueada=True, restaurante_com_lugar=False):
    """Rascunho com um ponto obrigatório JÁ ligado (Cristo Redentor) e um restaurante sem lugar (pendência)."""

    async with fabrica() as s:
        await _destino_e_ponto(s, id_da_viagem)
        cristo = _lugar("Cristo Redentor", "cristo-0001")
        s.add(cristo)
        proposta = Proposta(
            id_da_viagem=id_da_viagem, numero_da_proposta=1, status_exibicao="rascunho", atual=False,
            data_inicio=date(2026, 12, 1), quantidade_de_dias=1, data_criacao=_agora(),
        )
        s.add(proposta)
        await s.flush()
        dia = DiaRoteiro(id_proposta=proposta.id, numero_do_dia=1, data_dia=date(2026, 12, 1))
        s.add(dia)
        await s.flush()
        s.add(Parada(id_do_dia=dia.id, ordem_no_dia=1, id_lugar=cristo.id, nome_da_parada="Cristo Redentor", cidade="Salvador", pais="Brasil",
                     hora_de_inicio=time(9), hora_de_fim=time(11), horario_visita="ainda_nao_verificado", tipo_da_parada="atracao"))
        id_lugar_do_restaurante = None
        if restaurante_com_lugar:
            outro = _lugar("Casa de Tereza", "tereza-0001", "-12.97", "-38.51")
            s.add(outro)
            await s.flush()
            id_lugar_do_restaurante = outro.id
        restaurante = Parada(id_do_dia=dia.id, ordem_no_dia=2, id_lugar=id_lugar_do_restaurante, nome_da_parada="Casa de Tereza", cidade="Salvador", pais="Brasil",
                             hora_de_inicio=time(12), hora_de_fim=time(14), horario_visita="ainda_nao_verificado", tipo_da_parada="restaurante")
        s.add(restaurante)
        geracao = Geracao(
            id_da_viagem=id_da_viagem, origem="planejamento_inicial",
            status_geracao="bloqueada" if bloqueada else "concluida",
            codigo_erro="locais_nao_confirmados" if bloqueada else None,
            id_proposta_gerada=proposta.id, data_pedido=_agora(), data_inicio=_agora(), data_fim=_agora(),
        )
        s.add(geracao)
        await s.commit()
        return proposta.id, dia.id, geracao.id, restaurante.id


def _rodar(fabrica, coro):
    return asyncio.run(coro)


# --- situação derivada --------------------------------------------------------------------------------------------------


async def _caso_situacao(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, _geracao, restaurante = await _rascunho(fabrica, v)
        async with fabrica() as s:
            situacao = await situacao_da_proposta(s, v, proposta)
        return situacao, restaurante
    finally:
        await _limpar(fabrica, u)


def test_situacao_deriva_pendencia_obrigatorio_e_completa_do_banco(fabrica_real):
    situacao, restaurante = asyncio.run(_caso_situacao(fabrica_real))
    assert situacao.completa is False
    assert [(p.nome, p.motivo, p.obrigatoria) for p in situacao.pendencias] == [("Casa de Tereza", "nao_encontrado", False)]
    assert situacao.pendencias[0].id_da_parada == restaurante
    assert (situacao.total_de_locais, situacao.locais_confirmados) == (2, 1)
    assert [(o.ref, o.nome, o.situacao, o.numero_do_dia) for o in situacao.obrigatorios] == [("p1", "Cristo Redentor", "incluido", 1)]
    assert len(situacao.ids_das_obrigatorias) == 1


async def _caso_lugar_incompativel(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, _geracao, restaurante = await _rascunho(fabrica, v)
        async with fabrica() as s:
            outra_cidade = _lugar("Casa em Lisboa", "lisboa-0001", "38.72", "-9.14", "Lisboa")
            s.add(outra_cidade)
            await s.flush()
            parada = await s.get(Parada, restaurante)
            parada.id_lugar = outra_cidade.id  # edição manual: lugar de outra cidade
            await s.commit()
        async with fabrica() as s:
            return await situacao_da_proposta(s, v, proposta)
    finally:
        await _limpar(fabrica, u)


def test_lugar_de_outra_cidade_nao_resolve_a_pendencia_b3(fabrica_real):
    situacao = asyncio.run(_caso_lugar_incompativel(fabrica_real))
    assert [(p.nome, p.motivo) for p in situacao.pendencias] == [("Casa de Tereza", "lugar_incompativel")]
    assert situacao.completa is False


async def _caso_resolvida_manualmente(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, _geracao, restaurante = await _rascunho(fabrica, v)
        async with fabrica() as s:
            lugar = _lugar("Casa de Tereza", "tereza-0002", "-12.97", "-38.51")
            s.add(lugar)
            await s.flush()
            (await s.get(Parada, restaurante)).id_lugar = lugar.id  # lugar válido: a pendência some
            await s.commit()
        async with fabrica() as s:
            return await situacao_da_proposta(s, v, proposta)
    finally:
        await _limpar(fabrica, u)


def test_edicao_manual_valida_zera_a_pendencia(fabrica_real):
    situacao = asyncio.run(_caso_resolvida_manualmente(fabrica_real))
    assert situacao.pendencias == [] and situacao.completa is True


# --- GET da geração e roteiro completo ---------------------------------------------------------------------------------


async def _caso_get(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, geracao, _rest = await _rascunho(fabrica, v)
        async with fabrica() as s:
            saida = await GeracaoServico(s).buscar(u, v, geracao)
        async with fabrica() as s:
            lista = await GeracaoServico(s).listar(u, v, limite=10)
        async with fabrica() as s:
            roteiro = await RoteiroCompletoServico(s).buscar(u, v, proposta)
        return saida, lista, roteiro
    finally:
        await _limpar(fabrica, u)


def test_get_da_geracao_e_roteiro_completo_trazem_o_derivado(fabrica_real):
    saida, lista, roteiro = asyncio.run(_caso_get(fabrica_real))
    assert saida.status_geracao == "bloqueada" and saida.codigo_erro == "locais_nao_confirmados"
    assert saida.completa is False and [p.nome for p in saida.pendencias] == ["Casa de Tereza"]
    assert (saida.total_de_locais, saida.locais_confirmados) == (2, 1)
    assert [o.ref for o in saida.obrigatorios] == ["p1"]
    assert lista[0].completa is False and lista[0].obrigatorios == []  # a listagem não carrega obrigatórios/conflitos
    assert roteiro.completa is False and roteiro.quantidade_de_pendencias == 1
    paradas = {p.nome_da_parada: p for p in roteiro.dias[0].paradas}
    assert (paradas["Cristo Redentor"].obrigatoria, paradas["Cristo Redentor"].origem) == (True, "solicitado_pelo_cliente")
    assert (paradas["Casa de Tereza"].obrigatoria, paradas["Casa de Tereza"].origem) == (False, "sugerido_pelo_viagen")


# --- 409 geracao_incompleta nas DUAS rotas de aprovação ----------------------------------------------------------------


async def _caso_aprovacao(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, geracao, restaurante = await _rascunho(fabrica, v)
        erros = {}
        async with fabrica() as s:
            try:
                await PropostaServico(s).atualizar(u, v, proposta, AtualizacaoDeProposta(status_exibicao="aprovado"))
                erros["patch"] = None
            except ConflitoComCodigo as erro:
                erros["patch"] = (erro.codigo, erro.extras)
        # `PUT .../atual` só aceita proposta já aprovada: simula uma aprovada por outro caminho (dado legado) e tenta torná-la atual
        async with fabrica() as s:
            (await s.get(Proposta, proposta)).status_exibicao = "aprovado"
            await s.commit()
        async with fabrica() as s:
            try:
                await PropostaServico(s).definir_atual(u, v, proposta)
                erros["atual"] = None
            except ConflitoComCodigo as erro:
                erros["atual"] = (erro.codigo, erro.extras)
        # resolve a pendência com um lugar válido: o critério é a situação recomputada, não o status gravado
        async with fabrica() as s:
            lugar = _lugar("Casa de Tereza", "tereza-0003", "-12.97", "-38.51")
            s.add(lugar)
            await s.flush()
            (await s.get(Parada, restaurante)).id_lugar = lugar.id
            await s.commit()
        async with fabrica() as s:
            atual = await PropostaServico(s).definir_atual(u, v, proposta)
        async with fabrica() as s:
            status_da_geracao = (await s.get(Geracao, geracao)).status_geracao
        return erros, atual.atual, status_da_geracao
    finally:
        await _limpar(fabrica, u)


def test_rascunho_de_geracao_incompleta_nao_e_aprovado_pelas_duas_rotas_mas_libera_depois_de_resolvido(fabrica_real):
    erros, atual, geracao = asyncio.run(_caso_aprovacao(fabrica_real))
    assert erros["patch"] == ("geracao_incompleta", {"quantidade_de_pendencias": 1})
    assert erros["atual"] == ("geracao_incompleta", {"quantidade_de_pendencias": 1})
    assert atual is True
    assert geracao == "bloqueada"  # o banco segue bloqueada; vale a situação recomputada (M4)


async def _caso_concluida_antiga(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, *_ = await _rascunho(fabrica, v, bloqueada=False)  # `concluida` antiga com lacuna: NÃO recebe 409
        async with fabrica() as s:
            return (await PropostaServico(s).atualizar(u, v, proposta, AtualizacaoDeProposta(status_exibicao="aprovado"))).status_exibicao
    finally:
        await _limpar(fabrica, u)


def test_geracao_concluida_antiga_com_lacuna_nao_leva_409(fabrica_real):
    assert asyncio.run(_caso_concluida_antiga(fabrica_real)) == "aprovado"


# --- CRUD direto de parada obrigatória -------------------------------------------------------------------------------


async def _caso_crud(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, _geracao, restaurante = await _rascunho(fabrica, v, restaurante_com_lugar=True)
        async with fabrica() as s:
            cristo = (await s.execute(select(Parada).where(Parada.id_do_dia == dia, Parada.nome_da_parada == "Cristo Redentor"))).scalar_one()
            id_cristo = cristo.id
        resultados = {}
        async with fabrica() as s:
            try:
                await ParadaServico(s).excluir(u, v, proposta, dia, id_cristo)
                resultados["excluir"] = None
            except ConflitoComCodigo as erro:
                resultados["excluir"] = erro.codigo
        async with fabrica() as s:
            try:
                await ParadaServico(s).atualizar(u, v, proposta, dia, id_cristo, AtualizacaoDeParada(tipo_da_parada="livre"))
                resultados["tipo"] = None
            except ConflitoComCodigo as erro:
                resultados["tipo"] = erro.codigo
        async with fabrica() as s:  # só o nome muda (digitação): não deixa de ser o ponto
            resultados["nome"] = (await ParadaServico(s).atualizar(u, v, proposta, dia, id_cristo, AtualizacaoDeParada(comentario="x"))).id
        async with fabrica() as s:  # parada que não é obrigatória sai sem confirmação
            await ParadaServico(s).excluir(u, v, proposta, dia, restaurante)
        async with fabrica() as s:  # com a confirmação explícita o obrigatório sai
            await ParadaServico(s).excluir(u, v, proposta, dia, id_cristo, confirmar_remocao_de_obrigatorio=True)
            restantes = (await s.execute(select(Parada).where(Parada.id_do_dia == dia))).scalars().all()
        return resultados, restantes
    finally:
        await _limpar(fabrica, u)


def test_remover_ou_trocar_o_tipo_de_ponto_obrigatorio_exige_confirmacao_explicita(fabrica_real):
    resultados, restantes = asyncio.run(_caso_crud(fabrica_real))
    assert resultados["excluir"] == "ponto_obrigatorio" and resultados["tipo"] == "ponto_obrigatorio"
    assert resultados["nome"] is not None  # edição que não tira o ponto do roteiro passa
    assert restantes == []


async def _caso_duplicata(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, _g, _r = await _rascunho(fabrica, v)
        async with fabrica() as s:
            cristo = (await s.execute(select(Parada).where(Parada.id_do_dia == dia, Parada.nome_da_parada == "Cristo Redentor"))).scalar_one()
            s.add(Parada(id_do_dia=dia, ordem_no_dia=3, id_lugar=cristo.id_lugar, nome_da_parada="Cristo Redentor (de novo)", cidade="Salvador", pais="Brasil",
                         hora_de_inicio=time(16), hora_de_fim=time(17), horario_visita="ainda_nao_verificado", tipo_da_parada="atracao"))
            await s.commit()
            id_cristo = cristo.id
        async with fabrica() as s:
            await ParadaServico(s).excluir(u, v, proposta, dia, id_cristo)  # há outra com o mesmo ponto: sem confirmação
            return (await s.execute(select(Parada).where(Parada.id_do_dia == dia))).scalars().all()
    finally:
        await _limpar(fabrica, u)


def test_remover_uma_duplicata_do_ponto_nao_pede_confirmacao(fabrica_real):
    restantes = asyncio.run(_caso_duplicata(fabrica_real))
    assert {p.nome_da_parada for p in restantes} == {"Casa de Tereza", "Cristo Redentor (de novo)"}


# --- retomada ---------------------------------------------------------------------------------------------------------


def _servico_da_retomada(fabrica):
    chamadas = []

    async def pedir(*_a, **_k):
        chamadas.append("geracao")
        raise AssertionError("a retomada não chama a IA do roteiro inteiro")

    async def sem_substitutas(*_a, **_k):
        from app.ia.cliente import UsoDaSubstituicao
        from app.ia.prompts.saida import SaidaDeSubstituicao

        chamadas.append("substituicao")
        return UsoDaSubstituicao(modelo="m", saida=SaidaDeSubstituicao(substitutas=[]), texto_enviado=1, texto_reusado=0, texto_resposta=1)

    return GeracaoDeRoteiroServico(fabrica, _configuracao(), solicitar=pedir, solicitar_substituicao=sem_substitutas), chamadas


def _google_que_acha(nomes):
    from app.esquemas.pesquisa_lugar import ResultadoDePesquisa

    async def busca(_configuracao, pedido, **_opcoes):
        if not any(n.casefold() in pedido.texto.casefold() for n in nomes):
            return []
        r = ResultadoDePesquisa(
            id_google=f"{MARCA}-achado-{uuid.uuid4().hex[:6]}", nome_do_lugar=pedido.texto, endereco_completo="Rua A, Salvador - BA, Brasil",
            cidade="Salvador", pais="Brasil", sigla_do_pais="BR", latitude=Decimal("-12.9800"), longitude=Decimal("-38.5100"),
        )
        r._tipos = ["restaurant", "food"]
        r._tipo_principal = "restaurant"
        return [r]

    return busca


async def _caso_retomada(fabrica, monkeypatch, achar):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, geracao, restaurante = await _rascunho(fabrica, v)
        monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", _google_que_acha(achar))
        servico, chamadas = _servico_da_retomada(fabrica)
        vezes = []
        resultado = await servico.gerar(u, v, retomar_pendencias=True, ao_retomar=lambda id_proposta: (vezes.append(id_proposta), len(vezes))[1])
        async with fabrica() as s:
            linhas = (await s.execute(select(Geracao).where(Geracao.id_da_viagem == v))).scalars().all()
        return resultado, chamadas, vezes, linhas, geracao, proposta
    finally:
        await _limpar(fabrica, u)


def test_retomada_resolve_a_pendencia_na_mesma_linha_sem_chamar_a_ia_do_roteiro(fabrica_real, monkeypatch):
    resultado, chamadas, vezes, linhas, geracao, proposta = asyncio.run(_caso_retomada(fabrica_real, monkeypatch, {"Casa de Tereza"}))
    assert chamadas == []  # nem IA inteira, nem substituição: o Google confirmou a pendência
    assert len(linhas) == 1 and linhas[0].id == geracao == resultado.geracao.id  # MESMA linha: UNIQUE (id_proposta_gerada) preservado
    assert linhas[0].id_proposta_gerada == proposta
    assert (linhas[0].status_geracao, linhas[0].codigo_erro) == ("concluida", None)
    assert resultado.completa is True and resultado.pendencias == []
    assert vezes == [proposta] and resultado.diagnostico.retomadas == 1
    assert all(p.id_lugar is not None for p in resultado.dias[0].paradas)


def test_retomada_que_nao_resolve_volta_a_bloqueada_com_a_pendencia(fabrica_real, monkeypatch):
    resultado, chamadas, _v, linhas, geracao, _p = asyncio.run(_caso_retomada(fabrica_real, monkeypatch, set()))
    assert (linhas[0].status_geracao, linhas[0].codigo_erro) == ("bloqueada", "locais_nao_confirmados")
    assert resultado.completa is False and [p.nome for p in resultado.pendencias] == ["Casa de Tereza"]
    assert "INCOMPLETO" in resultado.avisos[0]
    assert chamadas.count("geracao") == 0 and len(linhas) == 1


async def _caso_sem_elegivel(fabrica):
    u, v = await _montar(fabrica)
    try:
        servico, chamadas = _servico_da_retomada(fabrica)
        try:
            await servico.gerar(u, v, retomar_pendencias=True)
        except ConflitoComCodigo as erro:
            async with fabrica() as s:
                quantas = (await s.execute(text("SELECT count(*) FROM geracoes WHERE id_da_viagem = :v"), {"v": v})).scalar_one()
            return erro.codigo, chamadas, quantas
        return None, chamadas, None
    finally:
        await _limpar(fabrica, u)


def test_retomada_sem_geracao_bloqueada_e_409_nada_a_retomar_e_nunca_gera_do_zero(fabrica_real):
    codigo, chamadas, quantas = asyncio.run(_caso_sem_elegivel(fabrica_real))
    assert codigo == "nada_a_retomar" and chamadas == [] and quantas == 0


async def _caso_retomada_interrompida(fabrica, monkeypatch):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, geracao, _r = await _rascunho(fabrica, v)
        # a retomada caiu no meio: a linha ficou `em_andamento` com o código de origem, e a janela venceu (C4)
        async with fabrica() as s:
            g = await s.get(Geracao, geracao)
            g.status_geracao = "em_andamento"
            g.codigo_erro = "retomando_locais_nao_confirmados"
            g.data_inicio = _agora() - timedelta(hours=2)
            g.data_fim = None
            await s.commit()
        async with fabrica() as s:  # a leitura já a apresenta como a bloqueada de antes (elegível), não como `falhou`
            lida = await GeracaoServico(s).buscar(u, v, geracao, janela_em_curso=60)
        monkeypatch.setattr("app.servicos.identificacao_de_parada.pesquisar_no_google", _google_que_acha({"Casa de Tereza"}))
        servico, _chamadas = _servico_da_retomada(fabrica)
        resultado = await servico.gerar(u, v, retomar_pendencias=True, ao_retomar=lambda _p: 1)
        async with fabrica() as s:
            final = (await s.get(Geracao, geracao)).status_geracao
        return lida, resultado, final
    finally:
        await _limpar(fabrica, u)


def test_c4_retomada_interrompida_continua_elegivel_e_conclui(fabrica_real, monkeypatch):
    lida, resultado, final = asyncio.run(_caso_retomada_interrompida(fabrica_real, monkeypatch))
    assert (lida.status_geracao, lida.codigo_erro) == ("bloqueada", "locais_nao_confirmados")
    assert resultado.completa is True and final == "concluida"


# --- disjuntor: Google com 10% de falhas intermitentes NÃO dispara (geração real, banco real) -----------------------------


def test_google_com_10_por_cento_de_falhas_intermitentes_nao_abre_o_disjuntor_e_confirma_tudo(fabrica_real, monkeypatch):
    from app.ia.cliente import UsoDaGeracao  # noqa: F401
    from tests.test_ia_geracao_roteiro import _uso, _saida
    from tests.test_t18_correcoes import _Intermitente, _paradas_do_dia, _usar_o_caminho_real_do_google

    async def caso():
        u, v = await _montar(fabrica_real)
        try:
            cliente = _Intermitente()
            _usar_o_caminho_real_do_google(monkeypatch, cliente)

            async def pedir(_configuracao, *, instrucoes, entrada):
                return _uso(_saida(paradas=_paradas_do_dia(12)))

            servico, _ = _servico_da_retomada(fabrica_real)
            servico = GeracaoDeRoteiroServico(fabrica_real, _configuracao(), solicitar=pedir, solicitar_substituicao=servico._solicitar_substituicao)
            resultado = await servico.gerar(u, v)
            return resultado, cliente
        finally:
            await _limpar(fabrica_real, u)

    resultado, cliente = asyncio.run(caso())
    assert resultado.diagnostico.disjuntor_do_google_aberto is False
    assert resultado.geracao.status_geracao == "concluida" and resultado.completa is True and resultado.pendencias == []
    assert resultado.diagnostico.tentativas_repetidas >= 1  # as falhas passageiras foram absorvidas pelo retry
    assert cliente.chamadas >= 12


# --- BE-1: o 409 vale durante a retomada e depois de uma retomada interrompida ---------------------------------------------


async def _caso_409_na_retomada(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, geracao, _r = await _rascunho(fabrica, v)
        resultados = {}
        for situacao, codigo in (("em_andamento", "retomando_locais_nao_confirmados"), ("em_andamento", "retomando_ponto_obrigatorio_sem_janela")):
            async with fabrica() as s:
                g = await s.get(Geracao, geracao)
                g.status_geracao, g.codigo_erro, g.data_fim = situacao, codigo, None
                await s.commit()
            for chave, chamada in (
                ("patch", lambda s: PropostaServico(s).atualizar(u, v, proposta, AtualizacaoDeProposta(status_exibicao="aprovado"))),
            ):
                async with fabrica() as s:
                    try:
                        await chamada(s)
                        resultados[(codigo, chave)] = None
                    except ConflitoComCodigo as erro:
                        resultados[(codigo, chave)] = erro.codigo
        # retomada interrompida e AINDA não normalizada (a linha segue com o prefixo, só a leitura a apresenta como bloqueada)
        async with fabrica() as s:
            (await s.get(Proposta, proposta)).status_exibicao = "aprovado"
            await s.commit()
        async with fabrica() as s:
            try:
                await PropostaServico(s).definir_atual(u, v, proposta)
                resultados["atual"] = None
            except ConflitoComCodigo as erro:
                resultados["atual"] = erro.codigo
        return resultados
    finally:
        await _limpar(fabrica, u)


def test_be1_geracao_incompleta_nao_e_aprovada_durante_a_retomada_nem_depois_de_interrompida(fabrica_real):
    resultados = asyncio.run(_caso_409_na_retomada(fabrica_real))
    assert resultados[("retomando_locais_nao_confirmados", "patch")] == "geracao_incompleta"
    assert resultados[("retomando_ponto_obrigatorio_sem_janela", "patch")] == "geracao_incompleta"
    assert resultados["atual"] == "geracao_incompleta"


# --- BE-5: ponto `sem_janela` que passou a existir no rascunho libera a leitura ----------------------------------------------


async def _caso_sem_janela_resolvido(fabrica):
    from app.modelos.aviso_roteiro import AvisoRoteiro

    u, v = await _montar(fabrica)
    try:
        proposta, dia, _g, restaurante = await _rascunho(fabrica, v, restaurante_com_lugar=True)
        async with fabrica() as s:
            s.add(AvisoRoteiro(id_proposta=proposta, conferencia="coerencia_com_o_pedido", decisao="mostrar_com_aviso",
                               problema="conflito_sem_janela_p1", mensagem="Cristo Redentor não coube."))
            await s.commit()
        async with fabrica() as s:
            incluido = await situacao_da_proposta(s, v, proposta)  # o ponto JÁ está no rascunho (ligado ao Lugar)
        async with fabrica() as s:
            cristo = (await s.execute(select(Parada).where(Parada.id_do_dia == dia, Parada.nome_da_parada == "Cristo Redentor"))).scalar_one()
            await s.delete(cristo)  # tirando o ponto de novo, o conflito volta a valer
            await s.commit()
        async with fabrica() as s:
            ausente = await situacao_da_proposta(s, v, proposta)
        return incluido, ausente
    finally:
        await _limpar(fabrica, u)


def test_be5_conflito_sem_janela_some_quando_o_ponto_passa_a_existir_e_volta_se_sair(fabrica_real):
    incluido, ausente = asyncio.run(_caso_sem_janela_resolvido(fabrica_real))
    assert incluido.conflitos == [] and incluido.completa is True and incluido.obrigatorios[0].situacao == "incluido"
    assert [c.codigo for c in ausente.conflitos] == ["sem_janela"] and ausente.completa is False
    assert ausente.obrigatorios[0].situacao == "em_conflito" and ausente.obrigatorios[0].id_da_parada is None


# --- BE-9: a listagem não repete as consultas da viagem por geração -----------------------------------------------------------


async def _caso_listagem(fabrica, monkeypatch):
    from app.repositorios.ponto_destino import PontoDestinoRepository

    u, v = await _montar(fabrica)
    try:
        await _rascunho(fabrica, v)
        async with fabrica() as s:  # segunda tentativa com rascunho próprio
            from app.modelos.proposta import Proposta as P

            proposta = P(id_da_viagem=v, numero_da_proposta=2, status_exibicao="rascunho", atual=False, data_inicio=date(2026, 12, 1), quantidade_de_dias=1, data_criacao=_agora())
            s.add(proposta)
            await s.flush()
            s.add(Geracao(id_da_viagem=v, origem="planejamento_inicial", status_geracao="bloqueada", codigo_erro="locais_nao_confirmados",
                          id_proposta_gerada=proposta.id, data_pedido=_agora(), data_inicio=_agora(), data_fim=_agora()))
            await s.commit()
        contagem = {"pontos": 0}
        original = PontoDestinoRepository.listar_dos_destinos

        async def contando(self, ids):
            contagem["pontos"] += 1
            return await original(self, ids)

        monkeypatch.setattr(PontoDestinoRepository, "listar_dos_destinos", contando)
        async with fabrica() as s:
            lista = await GeracaoServico(s).listar(u, v, limite=10)
        return lista, contagem["pontos"]
    finally:
        await _limpar(fabrica, u)


def test_be9_listar_geracoes_le_destinos_e_pontos_uma_vez_so(fabrica_real, monkeypatch):
    lista, leituras = asyncio.run(_caso_listagem(fabrica_real, monkeypatch))
    assert len(lista) == 2 and all(g.completa is not None for g in lista)
    assert leituras == 1  # antes do ajuste eram 2 (uma por geração)


# --- BE-12: dar à obrigatória pendente o lugar CERTO não pede confirmação -----------------------------------------------------


async def _caso_corrigir_lugar(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, _g, _r = await _rascunho(fabrica, v)
        async with fabrica() as s:
            cristo = (await s.execute(select(Parada).where(Parada.id_do_dia == dia, Parada.nome_da_parada == "Cristo Redentor"))).scalar_one()
            id_do_lugar_certo = cristo.id_lugar
            cristo.id_lugar = None  # ficou sem lugar (pendência); o nome ainda a identifica como o ponto
            await s.commit()
            id_cristo = cristo.id
        resultados = {}
        async with fabrica() as s:
            errado = _lugar("Outro Lugar", "outro-lugar-0001", "-12.99", "-38.52")
            s.add(errado)
            await s.flush()
            id_errado = errado.id
            await s.commit()
        async with fabrica() as s:
            try:
                await ParadaServico(s).atualizar(u, v, proposta, dia, id_cristo, AtualizacaoDeParada(id_lugar=id_errado))
                resultados["errado"] = None
            except ConflitoComCodigo as erro:
                resultados["errado"] = erro.codigo
        async with fabrica() as s:
            saida = await ParadaServico(s).atualizar(u, v, proposta, dia, id_cristo, AtualizacaoDeParada(id_lugar=id_do_lugar_certo))
            resultados["certo"] = saida.id_lugar == id_do_lugar_certo
        return resultados
    finally:
        await _limpar(fabrica, u)


def test_be12_lugar_errado_pede_confirmacao_e_lugar_do_ponto_nao(fabrica_real):
    assert asyncio.run(_caso_corrigir_lugar(fabrica_real)) == {"errado": "ponto_obrigatorio", "certo": True}


# --- Rodada final: PUT /atual em rascunho incompleto responde 409 `geracao_incompleta` -----------------------------------------


async def _caso_put_atual_em_rascunho(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, _dia, _g, _r = await _rascunho(fabrica, v)
        async with fabrica() as s:
            try:
                await PropostaServico(s).definir_atual(u, v, proposta)
                return None
            except ConflitoComCodigo as erro:
                return erro.codigo
    finally:
        await _limpar(fabrica, u)


def test_put_atual_em_rascunho_incompleto_responde_geracao_incompleta(fabrica_real):
    assert asyncio.run(_caso_put_atual_em_rascunho(fabrica_real)) == "geracao_incompleta"


# --- retomada sem pendência de LOCAL (só ponto sem janela): 409 nada_a_retomar, sem gastar a cota --------------------------------


async def _caso_retomada_so_com_sem_janela(fabrica):
    u, v = await _montar(fabrica)
    try:
        proposta, dia, geracao, _r = await _rascunho(fabrica, v, restaurante_com_lugar=True)
        async with fabrica() as s:
            cristo = (await s.execute(select(Parada).where(Parada.id_do_dia == dia, Parada.nome_da_parada == "Cristo Redentor"))).scalar_one()
            await s.delete(cristo)  # o ponto obrigatório não coube: nenhum LOCAL pendente
            g = await s.get(Geracao, geracao)
            g.codigo_erro = "ponto_obrigatorio_sem_janela"
            await s.commit()
        servico, chamadas = _servico_da_retomada(fabrica)
        vezes: list = []
        try:
            await servico.gerar(u, v, retomar_pendencias=True, ao_retomar=lambda p: vezes.append(p) or len(vezes))
            codigo = None
        except ConflitoComCodigo as erro:
            codigo = erro.codigo
        async with fabrica() as s:
            g = await s.get(Geracao, geracao)
            return codigo, vezes, chamadas, (g.status_geracao, g.codigo_erro)
    finally:
        await _limpar(fabrica, u)


def test_retomada_so_com_ponto_sem_janela_e_409_nada_a_retomar_e_nao_consome_a_cota(fabrica_real):
    codigo, vezes, chamadas, estado = asyncio.run(_caso_retomada_so_com_sem_janela(fabrica_real))
    assert codigo == "nada_a_retomar" and vezes == [] and chamadas == []
    assert estado == ("bloqueada", "ponto_obrigatorio_sem_janela")  # a geração não foi tocada
