"""Tarefa 17, BE-2: site do Google Maps como fonte clicável, lacunas escritas pelo servidor, URL do modelo nunca vira link,
fontes persistidas por mensagem e as correções A1/A2/M1 da rodada 3 da Tarefa 16.

Modelo, Google, web e banco são FALSOS: nenhuma chamada paga.
"""

import asyncio
import json
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.ia import busca_web
from app.ia.busca_web import ResultadoDaBuscaWeb
from app.ia.ferramentas import NOME_DETALHES, NOME_PESQUISAR
from app.ia.turno import lacunas_do_servidor, remover_urls_nao_confirmadas, sem_valor_nem_canal_sem_fonte
from app.servicos import recomendacoes
from app.servicos.mensagem import _saida as saida_da_mensagem
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _args, _cenario, _Modelo, _pesquisa, _saida, _servico
from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar
from tests.test_tarefa16_assistente import HOJE, LOUVRE, _responder_com_web  # noqa: E402


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    yield
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()


def _louvre_com_site(site="https://www.louvre.fr/"):
    return _resultado("Museu do Louvre", "ChIJ-louvre", site=site, faixa_de_preco=None)


def _perguntar_ingresso(monkeypatch, texto_do_modelo, mensagem="gostaria de saber onde posso comprar ingressos para o Louvre Museum", *, detalhes=True,
                        extra=None, site="https://www.louvre.fr/"):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", texto="Museu do Louvre"))
        if detalhes:
            await executar(NOME_DETALHES, _args(ref="b1"))
        return _saida(texto_do_modelo, "pergunta", **(extra or {}))

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_louvre_com_site(site)]), mensagem)
    return resultado, memoria


# ---------- site do Google Maps vira fonte clicável (sem busca web) ----------


def test_site_do_google_maps_vira_fonte_clicavel_rotulada_e_a_frase_do_servidor_e_neutra(monkeypatch):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, "Você pode comprar pelo site oficial do museu.")

    assert [(f.titulo, f.url, f.origem) for f in resultado.fontes] == [("Museu do Louvre — site (Google Maps)", "https://www.louvre.fr/", "google_maps")]
    assert resultado.consultado_em == date.today()
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    linhas = texto.split("\n")
    # B1/B2: as frases do servidor vêm em LINHAS SEPARADAS (o cliente esconde só a do site quando mostra `fontes[]`)
    assert linhas[-2] == "Site do Museu do Louvre informado pelo Google Maps: louvre.fr."
    assert linhas[-1] == "Não confirmei o valor nem o canal de venda."  # a frase do servidor não afirma venda nem "site oficial"
    servidor = "\n".join(linhas[-2:])
    assert "oficial" not in servidor and "vende" not in servidor and "Consultado" not in servidor


def test_T20_pergunta_de_ingresso_sem_detalhes_leva_o_site_do_mapa_sem_chamar_de_oficial(monkeypatch):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, "Não consegui confirmar onde comprar.", detalhes=False)
    assert [(f.url, f.origem, f.oficial) for f in resultado.fontes] == [("https://www.louvre.fr/", "google_maps", False)]
    assert "oficial" not in resultado.mensagem_do_assistente.texto_da_mensagem


def test_site_http_ou_invalido_do_google_nao_vira_fonte(monkeypatch):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, "Não encontrei o canal de venda.", site="http://louvre.example/")
    assert resultado.fontes == []


def test_lacunas_sao_do_servidor_em_frase_humana_e_o_texto_do_modelo_nao_e_publicado(monkeypatch):
    resultado, _memoria = _perguntar_ingresso(
        monkeypatch, "Veja o site do museu.",
        extra={"informacoes_ausentes": ["site oficial confirmado do Louvre Museum", "operacao_a_confirmar"], "avisos": ["Não tenho, neste cadastro, o link oficial"]},
    )
    assert resultado.informacoes_ausentes == ["Valor atual", "Canal de venda"]  # o cliente põe "Não confirmado:" na frente
    assert "operacao_a_confirmar" not in str(resultado.informacoes_ausentes) and "oficial" not in str(resultado.informacoes_ausentes)
    assert all("cadastro" not in aviso and "oficial" not in aviso for aviso in resultado.avisos)


def test_pergunta_que_nao_e_de_valor_nem_de_compra_nao_gera_lacuna():
    assert lacunas_do_servidor("Qual o melhor bairro para ficar?", False) == []
    assert lacunas_do_servidor("quanto custa o ingresso?", False) == ["Valor atual"]
    assert lacunas_do_servidor("quanto custa o ingresso?", True) == []  # com fonte da web o valor é da fonte


# ---------- URL escrita pelo modelo nunca fica no texto nem vira link ----------


def test_url_inventada_pelo_modelo_sai_do_texto_e_nao_entra_em_fontes(monkeypatch):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, "Compre em https://louvre-tickets.example/comprar ou em www.louvre-ingressos.com, é rápido.")
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "louvre-tickets" not in texto and "louvre-ingressos" not in texto and "http" not in texto.split("\n")[0]
    assert all("tickets" not in f.url for f in resultado.fontes)


def test_dominio_que_esta_nas_fontes_pode_aparecer_como_texto_e_os_outros_nao():
    texto = "Veja louvre.fr ou agencia-do-bem.com (https://agencia-do-bem.com/x), obrigado."
    assert remover_urls_nao_confirmadas(texto, {"louvre.fr"}) == "Veja louvre.fr ou, obrigado."
    assert remover_urls_nao_confirmadas("Sem link aqui.", set()) == "Sem link aqui."
    assert remover_urls_nao_confirmadas("Acesse https://exemplo.org/a.", set()) == "Acesse."


# ---------- persistência das fontes na fala ----------


def test_fontes_ficam_gravadas_na_fala_do_assistente_e_voltam_na_leitura(monkeypatch):
    resultado, memoria = _perguntar_ingresso(monkeypatch, "Veja o site do museu.")
    fala = next(m for m in memoria.mensagens if m.quem_escreveu == "assistente")
    usuario = next(m for m in memoria.mensagens if m.quem_escreveu == "usuario")

    assert fala.fontes == [{"titulo": "Museu do Louvre — site (Google Maps)", "url": "https://www.louvre.fr/", "origem": "google_maps"}]
    assert fala.fontes_consultadas_em == date.today()
    assert usuario.fontes is None and usuario.fontes_consultadas_em is None  # a fala da pessoa nunca leva fonte
    fala.id_da_conversa = uuid.uuid4()
    fala.data_envio = datetime(2026, 11, 30, tzinfo=timezone.utc)
    lida = saida_da_mensagem(fala)  # "sai da conversa e volta": a leitura devolve os mesmos links
    assert [(f.url, f.origem) for f in lida.fontes] == [("https://www.louvre.fr/", "google_maps")] and lida.fontes_consultadas_em == date.today()


def test_leitura_revalida_as_fontes_gravadas_e_descarta_o_que_nao_e_https():
    mensagem = SimpleNamespace(
        id=uuid.uuid4(), id_da_conversa=uuid.uuid4(), ordem_da_mensagem=2, quem_escreveu="assistente", texto_da_mensagem="oi",
        data_envio=datetime(2026, 11, 30, tzinfo=timezone.utc), fontes_consultadas_em=HOJE,
        fontes=[{"titulo": "ok", "url": "https://a.example/x", "origem": "web"}, {"titulo": "ruim", "url": "javascript:alert(1)", "origem": "web"},
                {"titulo": "http", "url": "http://b.example/", "origem": "web"}, "lixo", {"titulo": "", "url": "https://c.example/"}],
    )
    lida = saida_da_mensagem(mensagem)
    assert [f.url for f in lida.fontes] == ["https://a.example/x"]


def test_mensagem_antiga_sem_fontes_volta_com_lista_vazia():
    mensagem = SimpleNamespace(id=uuid.uuid4(), id_da_conversa=uuid.uuid4(), ordem_da_mensagem=1, quem_escreveu="usuario", texto_da_mensagem="oi",
                               data_envio=datetime(2026, 11, 30, tzinfo=timezone.utc), fontes=None, fontes_consultadas_em=None)
    lida = saida_da_mensagem(mensagem)
    assert lida.fontes == [] and lida.fontes_consultadas_em is None


def test_fonte_da_busca_web_tambem_fica_gravada_com_origem_web(monkeypatch):
    from tests.test_tarefa16_assistente import WebFalsa, _servico_web
    from app.ia.ferramentas import NOME_WEB

    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta="preço do ingresso do Museu do Louvre"))
        return _saida("O ingresso custa 22 euros.", "pergunta")

    asyncio.run(_servico_web(memoria, _Modelo(roteiro), WebFalsa()).conversar(_CONTA, _VIAGEM, "Quanto custa o ingresso para o Louvre?"))
    fala = next(m for m in memoria.mensagens if m.quem_escreveu == "assistente")
    assert fala.fontes == [{"titulo": LOUVRE.titulo, "url": LOUVRE.url, "origem": "web"}] and fala.fontes_consultadas_em == HOJE


# ---------- A1: a redação parcial não reabre afirmação sobre nome não verificado ----------


@pytest.mark.parametrize(
    ("mensagem", "texto_do_modelo"),
    [
        ("O Bar Fulano é bom?", "Quer que eu pesquise o Bar Fulano? Ele tem nota 4,8 e é o melhor da cidade."),
        ("E o Bar Fulano?", "O ingresso custa 22 euros. Não encontrei o Bar Fulano no mapa. Ele abre às 18h e tem nota 4,9."),
    ],
)
def test_A1_nota_e_horario_de_nome_nao_verificado_nao_saem_com_linha_de_fonte(monkeypatch, mensagem, texto_do_modelo):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros.", texto_do_modelo, mensagem=mensagem)
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "4,8" not in texto and "4,9" not in texto and "18h" not in texto and "melhor da cidade" not in texto
    assert "Fonte:" not in texto and r.fontes == []  # frase fixa: nada de "Fonte:" dando ar de verificado


def test_A1_elogio_que_perdeu_o_antecedente_nao_passa_a_falar_do_museu(monkeypatch):
    r = _responder_com_web(
        monkeypatch, "Museu do Louvre: 22 euros.",
        "O ingresso custa 22 euros. O Restaurante Golpe Fino fica ao lado. Ele é excelente.",
    )
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "22 euros" in texto and "Golpe Fino" not in texto and "excelente" not in texto  # a frase de pronome saiu junto
    assert r.fontes  # o resto, que é da fonte, continua com a fonte


def test_A1_a_resposta_util_depois_da_frase_removida_continua(monkeypatch):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros.", "Compre o Paris Museum Pass. O ingresso custa 22 euros.")
    assert "22 euros" in r.mensagem_do_assistente.texto_da_mensagem and "Paris Museum Pass" not in r.mensagem_do_assistente.texto_da_mensagem


# ---------- M1: atribuição só "segundo/conforme/de acordo com" e nada de oferta ----------


def test_M1_no_site_ha_o_restaurante_e_reserve_la_nao_passa(monkeypatch):
    r = _responder_com_web(
        monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino.",
        "O ingresso custa 22 euros. No site há o Restaurante Golpe Fino; reserve lá com antecedência.",
    )
    assert "Golpe Fino" not in r.mensagem_do_assistente.texto_da_mensagem and "22 euros" in r.mensagem_do_assistente.texto_da_mensagem


def test_M1_parceiro_oficial_e_desconto_atribuidos_a_fonte_nao_passam(monkeypatch):
    r = _responder_com_web(
        monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino parceiro.",
        "O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino é parceiro oficial do museu e dá 20% de desconto.",
    )
    assert "Golpe Fino" not in r.mensagem_do_assistente.texto_da_mensagem


def test_M1_atribuicao_neutra_segundo_o_site_continua_valendo(monkeypatch):
    r = _responder_com_web(
        monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino fica ao lado.",
        "O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino fica ao lado.",
    )
    assert "Golpe Fino" in r.mensagem_do_assistente.texto_da_mensagem


# ---------- A2: o reaproveitamento da última busca não confunde lugares ----------

_GEO = frozenset({"paris", "franca", "lisboa", "portugal", "abu", "dhabi", "belem", "roma", "italia"})


@pytest.mark.parametrize(
    ("primeira", "segunda"),
    [
        ("preço do ingresso da Torre de Belém", "preço do ingresso do Palácio de Belém"),
        ("horário do Castelo de São Jorge", "horário da Igreja de São Jorge"),
        ("preço do Jardim Botânico de Lisboa", "preço do Museu Botânico de Lisboa"),
        ("horário do Mercado da Ribeira", "horário da Praia da Ribeira"),
        ("preço ingresso Torre Eiffel", "preço ingresso Restaurante Eiffel"),
        ("preço do ingresso do Louvre 2025", "preço do ingresso do Louvre 2026"),
        ("preço do ingresso do Museu do Louvre", "preço do ingresso do Louvre Abu Dhabi"),
    ],
)
def test_A2_os_sete_pares_da_rodada_3_nao_reaproveitam_nem_com_a_geografia_da_viagem(primeira, segunda):
    viagem, conta = uuid.uuid4(), uuid.uuid4()
    busca_web.guardar_ultima(viagem, conta, primeira, ResultadoDaBuscaWeb("r", (LOUVRE,), HOJE))
    assert busca_web.reaproveitar_ultima(viagem, conta, segunda, _GEO) is None


@pytest.mark.parametrize(
    ("primeira", "segunda"),
    [
        ("preço do ingresso do Museu do Louvre, Paris", "quanto custa a entrada do Louvre"),  # a cidade estava na original
        ("preço do ingresso do Museu do Louvre", "Louvre ingresso preço"),
        ("preço do ingresso do Louvre 2026", "Louvre 2026 ingresso preço"),
    ],
)
def test_A2_a_mesma_pergunta_sobre_o_mesmo_lugar_ainda_reaproveita(primeira, segunda):
    viagem, conta = uuid.uuid4(), uuid.uuid4()
    busca_web.guardar_ultima(viagem, conta, primeira, ResultadoDaBuscaWeb("r", (LOUVRE,), HOJE))
    assert busca_web.reaproveitar_ultima(viagem, conta, segunda, _GEO) is not None


def test_A2_a_nova_consulta_nao_pode_acrescentar_cidade_ou_lugar_que_a_original_nao_tinha():
    viagem, conta = uuid.uuid4(), uuid.uuid4()
    busca_web.guardar_ultima(viagem, conta, "preço do ingresso do Museu do Louvre", ResultadoDaBuscaWeb("r", (LOUVRE,), HOJE))
    assert busca_web.reaproveitar_ultima(viagem, conta, "preço do ingresso do Louvre Paris", _GEO) is None  # sobra da consulta NOVA


def test_mensagem_sem_fonte_grava_sql_null_e_nao_json_null():
    """Achado do Tester com banco real: `fontes=None` em coluna JSONB comum vira o JSON `null`, que viola o CHECK `mensagens_fontes`
    (NULL e JSON null são coisas diferentes) e derrubava toda resposta do assistente. Sem `none_as_null=True` este teste falha."""

    from sqlalchemy.dialects import postgresql

    from app.modelos.mensagem import Mensagem

    coluna = Mensagem.__table__.c.fontes
    assert coluna.type.none_as_null is True
    processador = coluna.type.bind_processor(postgresql.dialect())
    assert processador is None or processador(None) is None  # None continua None (SQL NULL), nunca a string 'null'
    # as demais colunas novas não são JSON: None já é SQL NULL
    assert Mensagem.__table__.c.fontes_consultadas_em.type.__class__.__name__ == "Date"


# ---------- revisão de código 2 ----------


def test_A1_sem_busca_web_valor_e_site_oficial_inventados_pelo_modelo_nao_saem(monkeypatch):
    """Sonda do Revisor: antes saía "custa 22 euros e você compra pelo site oficial" ao lado de "Não confirmei o valor"."""

    resultado, _memoria = _perguntar_ingresso(
        monkeypatch, "O ingresso custa 22 euros e você compra pelo site oficial do museu.", mensagem="quanto custa o ingresso do Louvre?"
    )
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert "22" not in texto and "euros" not in texto and "oficial" not in texto
    assert texto.startswith("Não consegui confirmar o valor atual.")
    assert "Site do Museu do Louvre informado pelo Google Maps: louvre.fr." in texto and resultado.fontes[0].origem == "google_maps"


@pytest.mark.parametrize(
    "frase",
    ["O ingresso sai por R$ 120.", "A entrada custa US$ 30.", "Paga-se €22 na bilheteria.", "A entrada é gratuita aos domingos.",
     "É grátis para menores de 18 anos.", "O valor é de 15 libras.", "O ingresso custa 22 euros."],
)
def test_A1_variacoes_de_valor_sem_fonte_saem_e_o_resto_da_resposta_fica(monkeypatch, frase):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, f"{frase} O museu fica no centro da cidade.", mensagem="quanto custa o ingresso do Louvre?")
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert frase not in texto and "O museu fica no centro da cidade." in texto


@pytest.mark.parametrize(
    "frase",
    ["Você compra pelo site oficial.", "A bilheteria oficial vende ingressos online.", "O canal de venda é o site do museu.", "Compre no site do museu."],
)
def test_A1_canal_de_venda_afirmado_sem_fonte_sai(monkeypatch, frase):
    resultado, _memoria = _perguntar_ingresso(monkeypatch, frase, mensagem="onde posso comprar o ingresso do Louvre?")
    assert frase not in resultado.mensagem_do_assistente.texto_da_mensagem
    assert resultado.mensagem_do_assistente.texto_da_mensagem.startswith("Não consegui confirmar onde comprar.")


def test_A1_com_fonte_web_o_valor_da_fonte_continua_valendo(monkeypatch):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros.", "O ingresso padrão custa 22 euros.")
    assert "22 euros" in r.mensagem_do_assistente.texto_da_mensagem and r.fontes


def test_A1_a_ferramenta_nao_chama_o_site_do_google_de_oficial(monkeypatch):
    memoria = _cenario(monkeypatch)
    visto: list[dict] = []

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", texto="Museu do Louvre"))
        visto.append(json.loads(await executar(NOME_DETALHES, _args(ref="b1"))))
        return _saida("Veja abaixo.", "pergunta")

    _falar(_servico(memoria, _Modelo(roteiro), [_louvre_com_site()]), "qual o site do Louvre?")
    assert visto[0]["site_informado_pelo_google_maps"] == "https://www.louvre.fr/" and "site_oficial" not in visto[0]


def test_A2_pronome_depois_de_frase_atribuida_a_fonte_nao_elogia_o_nome_da_fonte(monkeypatch):
    for continuacao in ("Ele é excelente e o melhor da região.", "Ela tem nota 4,9.", "Lá dão 20% de desconto."):
        r = _responder_com_web(
            monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino fica ao lado.",
            f"O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino fica ao lado. {continuacao}",
        )
        texto = r.mensagem_do_assistente.texto_da_mensagem
        assert "Golpe Fino" in texto and continuacao not in texto and "22 euros" in texto, continuacao


def test_M1_consulta_nova_que_acrescenta_tipo_nao_reaproveita():
    viagem, conta = uuid.uuid4(), uuid.uuid4()
    busca_web.guardar_ultima(viagem, conta, "Belém preço ingresso Lisboa", ResultadoDaBuscaWeb("r", (LOUVRE,), HOJE))
    assert busca_web.reaproveitar_ultima(viagem, conta, "preço ingresso Palácio de Belém", _GEO) is None
    # a original pode ter tipo a mais: só restringe
    busca_web.guardar_ultima(viagem, conta, "preço ingresso Palácio de Belém", ResultadoDaBuscaWeb("r", (LOUVRE,), HOJE))
    assert busca_web.reaproveitar_ultima(viagem, conta, "Belém preço ingresso", _GEO) is not None


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Compre em ticketlouvre.paris hoje.", "Compre em hoje."),
        ("Veja bit.ly/louvre agora.", "Veja agora."),
        ("Acesse louvre.fr/ingressos.", "Acesse louvre.fr."),  # domínio confirmado, caminho inventado
        ("Acesse https://www.louvre.fr/en/visit/hours-admission.", "Acesse louvre.fr."),
        ("Veja https://www.louvre.fr/ ou louvre.fr.", "Veja https://www.louvre.fr/ ou louvre.fr."),  # a URL exata de fontes[] fica
        ("Custa 3.5 euros, e.g. caro. Visite.Depois a torre; veja p.ex. o museu.", "Custa 3.5 euros, e.g. caro. Visite.Depois a torre; veja p.ex. o museu."),
    ],
)
def test_M2_qualquer_host_fora_de_fontes_sai_sem_lista_de_tlds_e_o_texto_comum_nao_e_atingido(texto, esperado):
    assert remover_urls_nao_confirmadas(texto, {"louvre.fr"}, {"louvre.fr"}) == esperado


def test_M2_url_exata_de_fontes_fica_e_caminho_inventado_do_mesmo_dominio_sai():
    urls = {"louvre.fr/en/visit/hours-admission"}
    assert remover_urls_nao_confirmadas("Veja louvre.fr/en/visit/hours-admission.", {"louvre.fr"}, urls) == "Veja louvre.fr/en/visit/hours-admission."
    assert remover_urls_nao_confirmadas("Veja louvre.fr/outra-pagina.", {"louvre.fr"}, urls) == "Veja louvre.fr."


def test_B4_confirmacoes_operacoes_grava_sql_null_quando_none():
    from sqlalchemy.dialects import postgresql

    from app.modelos.confirmacao import Confirmacao

    tipo = Confirmacao.__table__.c.operacoes.type
    assert tipo.none_as_null is True
    processador = tipo.bind_processor(postgresql.dialect())
    assert processador is None or processador(None) is None


def test_B3_o_prompt_manda_usar_detalhes_direto_para_lugar_ja_visto_e_nao_cita_site_oficial():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO

    assert "SEM nova pesquisa" in INSTRUCOES_DO_TURNO and "cada pesquisar_lugares é uma consulta paga" in INSTRUCOES_DO_TURNO
    assert "site informado pelo Google Maps" in INSTRUCOES_DO_TURNO and "não é \"site oficial\"" in INSTRUCOES_DO_TURNO


def test_B2_lacunas_sao_nomes_curtos_sem_a_palavra_nao_confirmado():
    assert all("confirmado" not in item for item in lacunas_do_servidor("onde comprar o ingresso e quanto custa?", False))


# ---------- reavaliação da revisão 2: critério por PERGUNTA, léxico de preço + número/moeda, linha a linha ----------


def _responder(monkeypatch, texto_do_modelo, mensagem, *, extra=None, motivo=None):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", texto="Museu do Louvre"))
        await executar(NOME_DETALHES, _args(ref="b1"))
        return _saida(texto_do_modelo, "pergunta", **(extra or {}))

    return _falar(_servico(memoria, _Modelo(roteiro), [_louvre_com_site()]), mensagem)


_PERGUNTA = "quanto custa o ingresso do Louvre?"


@pytest.mark.parametrize(
    "frase",
    [
        "O ingresso sai por 22€.", "Ingressos a partir de 17 €.", "A entrada custa vinte euros.", "O ingresso custa cerca de vinte e dois euros.",
        "O ingresso custa USD 30.", "A entrada custa CHF 20.", "O ingresso custa AED 63.", "O ingresso custa 63 dirhams.", "O ingresso custa ¥ 1500.",
        "O ingresso custa 1.500 ienes.", "O inteiro custa 22 e a meia 11.", "A entrada é franca aos domingos.", "A entrada é livre.",
        "Menores de 18 anos não pagam.", "Crianças entram de graça.", "A visita é sem custo.", "O ingresso custa R$ 120.", "Paga-se €22 na bilheteria.",
        "Custa 22 EUR.", "Tarifa de 15 libras.", "O ingresso: US$ 30.", "Cobram 22 euros por pessoa.", "A entrada é gratuita.", "Desconto de 50% para estudantes.",
    ],
)
def test_R1_formas_comuns_de_preco_e_gratuidade_sem_fonte_saem_quando_a_pessoa_perguntou_valor(monkeypatch, frase):
    r = _responder(monkeypatch, f"{frase} O museu fica no centro da cidade.", _PERGUNTA)
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert frase not in texto and "O museu fica no centro da cidade." in texto


def test_R1_o_resto_do_texto_nao_e_tocado_e_a_frase_fixa_so_entra_quando_nada_sobra(monkeypatch):
    r = _responder(monkeypatch, "O ingresso sai por 22€.", _PERGUNTA)
    assert r.mensagem_do_assistente.texto_da_mensagem.startswith("Não consegui confirmar o valor atual.")


@pytest.mark.parametrize("campo", ["avisos", "informacoes_ausentes"])
@pytest.mark.parametrize("item", ["Custa 17 € online", "A entrada é gratuita", "O ingresso sai por vinte euros", "Ingressos a partir de 17 €"])
def test_R1_valor_em_avisos_e_lacunas_do_modelo_nao_e_publicado(monkeypatch, campo, item):
    r = _responder(monkeypatch, "Veja o site do museu.", _PERGUNTA, extra={campo: [item, "Qual dia você prefere?"]})
    publicados = [*r.avisos, *r.informacoes_ausentes]
    assert item not in publicados and "17" not in str(publicados) and "vinte" not in str(publicados)


def test_R1_valor_no_motivo_de_um_lugar_nao_e_publicado(monkeypatch):
    memoria = _cenario(monkeypatch)
    from app.ia.prompts.saida import LugarEscolhido

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", texto="Museu do Louvre"))
        return _saida("Uma opção.", "recomendacao", [LugarEscolhido(ref="b1", motivo="Ingresso a partir de 17 € e fila curta")])

    r = _falar(_servico(memoria, _Modelo(roteiro), [_louvre_com_site()]), "onde vale visitar?")
    assert all("17" not in (lugar.motivo or "") for lugar in r.lugares)


@pytest.mark.parametrize(
    "frase",
    [
        "Seu orçamento de R$ 3.000 por pessoa comporta essa atividade.", "Com a faixa de até 5000 reais, priorizei atrações próximas.",
        "Reservei 2 horas para o museu.", "O museu abre às 9h e fecha às 18h.", "No dia 3 você visita 4 lugares.",
        "Siga pela Av.paulista até o fim.", "Confira o horário no site oficial antes de ir.", "A caminhada leva 20 minutos.",
        "Meia hora de fila é normal.", "O dia 2 tem 3 atividades e 2 refeições.", "A caminhada tem 5 km.",
    ],
)
def test_R2_R8_texto_de_planejamento_passa_pelo_filtro_intacto_quando_a_pessoa_nao_perguntou_valor(frase):
    from app.ia.turno import _pergunta_de_valor

    assert _pergunta_de_valor("me ajude a organizar o dia 3", "") is False
    assert sem_valor_nem_canal_sem_fonte(frase, _pergunta_de_valor("me ajude a organizar o dia 3", "")) == frase


@pytest.mark.parametrize(
    "frase",
    ["O museu abre às 9h e fecha às 18h.", "A caminhada leva 20 minutos.", "No dia 3 você visita 4 lugares.", "Confira o horário no site oficial antes de ir."],
)
def test_R2_R8_no_fluxo_completo_planejamento_sem_pergunta_de_valor_nao_e_apagado(monkeypatch, frase):
    r = _responder(monkeypatch, frase, "me ajude a organizar o dia 3")
    assert frase in r.mensagem_do_assistente.texto_da_mensagem and "Não consegui" not in r.mensagem_do_assistente.texto_da_mensagem


@pytest.mark.parametrize("frase", ["O museu abre às 9h e fecha às 18h.", "A caminhada leva 20 minutos.", "Meia hora de fila é normal."])
def test_R2_falso_positivo_de_planejamento_numa_pergunta_de_valor_so_perde_o_que_junta_preco_e_numero(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, True) == frase  # sem léxico de preço: nada sai mesmo com a pergunta de valor


def test_R2_o_orcamento_da_viagem_nao_e_apagado_nem_numa_pergunta_de_valor():
    frase = "Seu orçamento de R$ 3.000 por pessoa comporta isso."
    assert sem_valor_nem_canal_sem_fonte(frase, True) == frase


def test_R3_lista_numerada_e_quebras_de_linha_sao_preservadas(monkeypatch):
    lista = "Sugestões para o dia 2:\n1. Louvre pela manhã (22 euros).\n2. Almoço no Marais.\n3. Orsay à tarde."
    r = _responder(monkeypatch, lista, _PERGUNTA)
    linhas = r.mensagem_do_assistente.texto_da_mensagem.split("\n")
    assert linhas[:4] == ["Sugestões para o dia 2:", "1. Louvre pela manhã.", "2. Almoço no Marais.", "3. Orsay à tarde."]  # só o trecho do valor saiu


def test_R3_item_de_lista_inteiro_com_valor_sai_e_os_outros_ficam(monkeypatch):
    r = _responder(monkeypatch, "Opções:\n1. O ingresso custa 22 euros.\n2. Almoço no Marais.", _PERGUNTA)
    assert r.mensagem_do_assistente.texto_da_mensagem.split("\n")[:2] == ["Opções:", "2. Almoço no Marais."]


def test_R4_referencia_por_substantivo_depois_de_frase_atribuida_nao_elogia(monkeypatch):
    for continuacao in ("O restaurante é excelente.", "O bar é ótimo.", "O hotel é o melhor da região.", "A loja é imperdível."):
        r = _responder_com_web(
            monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino fica ao lado.",
            f"O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino fica ao lado. {continuacao}",
        )
        texto = r.mensagem_do_assistente.texto_da_mensagem
        assert "Golpe Fino" in texto and continuacao not in texto, continuacao


@pytest.mark.parametrize(
    ("fala", "fica"),
    [
        ("O ingresso custa 18 euros.", False),  # a fonte diz 22: o valor do modelo não confere
        ("O ingresso custa 22 euros.", True),
        ("O ingresso custa vinte e dois euros.", False),  # por extenso não dá para conferir
        ("A entrada é gratuita para menores de 18 anos.", False),  # a fonte não diz gratuidade
        ("O ingresso inteiro custa 22 euros e a meia 11 euros.", False),  # 11 não está na fonte
    ],
)
def test_R5_com_fonte_web_o_valor_da_fala_precisa_estar_na_fonte(monkeypatch, fala, fica):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: ingresso padrão 22 euros.", f"{fala} O museu fica no centro da cidade.")
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert (fala in texto) is fica and "O museu fica no centro da cidade." in texto and r.fontes


def test_R5_gratuidade_que_a_fonte_diz_fica(monkeypatch):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros. Entrada gratuita para menores de 18 anos.", "A entrada é gratuita para menores de 18 anos.")
    assert "gratuita para menores de 18 anos" in r.mensagem_do_assistente.texto_da_mensagem


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Siga pela Av.paulista até o fim.", "Siga pela Av.paulista até o fim."),
        ("Fale com o Dr.silva amanhã.", "Fale com o Dr.silva amanhã."),
        ("Compre em TICKETS.COM agora.", "Compre em agora."),
        ("Veja LOUVRE.FR hoje.", "Veja LOUVRE.FR hoje."),  # domínio confirmado, em maiúsculas, fica
        ("Compre em ticketlouvre.paris hoje.", "Compre em hoje."),
        ("Veja bit.ly/louvre agora.", "Veja agora."),
    ],
)
def test_R6_R7_abreviacao_colada_nao_e_dominio_e_dominio_em_maiusculas_sai(texto, esperado):
    assert remover_urls_nao_confirmadas(texto, {"louvre.fr"}, {"louvre.fr"}) == esperado


# ---------- reavaliação 2 da revisão 2: G1 (falsos positivos), G2 (sinais fortes sempre), G3 (R5 só valores), G4 ----------

from app.ia.turno import _pergunta_de_valor, conferir_valores_com_fonte  # noqa: E402


@pytest.mark.parametrize(
    "frase",
    [
        "Reserve meia hora para a fila; o museu abre às 9h.", "A entrada principal fica na Pirâmide; chegue às 9h.",
        "Use a entrada da Porte des Lions, a 2 minutos da estação.", "Deixe a tarde do dia 3 livre.", "Tempo livre das 14h às 16h.",
        "A meia-noite o Sena fica lindo; volte ao hotel até 1h.", "Com a faixa de até 5000 reais, priorizei atrações próximas.",
        "Reserve 3 horas para o museu.", "A caminhada leva 20 minutos e 1,5 km.", "O dia 2 tem 3 atividades e 2 refeições.",
        "Seu orçamento de R$ 3.000 por pessoa comporta essa atividade.", "O Wi-Fi do hotel é gratuito.", "Chegue 30 minutos antes.",
        "A visita dura 2 horas e meia.", "O ingresso vale por 2 dias.",
    ],
)
def test_G1_planejamento_nao_e_apagado_nem_com_o_filtro_ativo(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, True, True) == frase


def test_G1_o_gate_so_olha_a_pessoa_e_nunca_as_falas_do_assistente():
    # "Não confirmei o valor nem o canal de venda." e "Reserve 3 horas…" são falas do ASSISTENTE: não ligam nada
    assert _pergunta_de_valor("e no dia 3?", "me ajude a organizar o dia 3") is False
    assert _pergunta_de_valor("Reserve 3 horas para o museu.") is False  # sem "reserv*" no gate
    assert _pergunta_de_valor("onde é a entrada do museu?") is False  # "entrada" sozinha não é pergunta de valor
    assert _pergunta_de_valor("quanto custa o ingresso?") is True
    assert _pergunta_de_valor("e a entrada é gratuita?") is True
    assert _pergunta_de_valor("e no dia 3?", "quanto custa o ingresso do Louvre?") is True  # a mensagem anterior DA PESSOA conta


def test_G1_dois_turnos_depois_da_pergunta_de_ingresso_o_planejamento_sai_intacto(monkeypatch):
    """Turno 1: a pessoa pergunta o ingresso. Turno 2: "e no dia 3?" (o assistente já escreveu "Não confirmei o valor…" e "Reserve…")."""

    memoria = _cenario(monkeypatch)

    async def turno1(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", texto="Museu do Louvre"))
        await executar(NOME_DETALHES, _args(ref="b1"))
        return _saida("Reserve meia hora para a fila.", "pergunta")

    _falar(_servico(memoria, _Modelo(turno1), [_louvre_com_site()]), _PERGUNTA)

    async def turno2(executar):
        return _saida("No dia 3 reserve 3 horas para o museu. A entrada principal fica no lado norte; chegue às 9h.", "pergunta")

    r = _falar(_servico(memoria, _Modelo(turno2), []), "e no dia 3?")
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "Reserve 3 horas" in texto or "reserve 3 horas" in texto
    assert "A entrada principal fica no lado norte; chegue às 9h." in texto and "Não consegui confirmar" not in texto


def test_G1_a_frase_fixa_so_entra_se_a_pessoa_perguntou_valor_neste_turno():
    # pergunta só na mensagem anterior: remove o que for valor (fraco), mas não troca por frase fixa
    assert sem_valor_nem_canal_sem_fonte("O ingresso custa 22 euros.", True, False) == ""
    assert sem_valor_nem_canal_sem_fonte("O ingresso custa 22 euros.", True, True) == "Não consegui confirmar o valor atual."


@pytest.mark.parametrize(
    "frase",
    [
        "No dia 2, visite o Louvre (ingresso de 22 €) e depois almoce no Marais.",
        "Visite o Louvre; a entrada é gratuita no primeiro domingo do mês.",
        "Visite o Louvre (R$ 120) e almoce no Marais.", "No domingo o ingresso é de graça.", "A visita ao museu é sem custo aos domingos.",
        "Paga-se 63 dirhams na entrada.", "O Louvre cobra 22 EUR.",
    ],
)
def test_G2_sinais_fortes_saem_SEMPRE_sem_pergunta_de_preco_e_sem_frase_fixa(frase):
    texto = sem_valor_nem_canal_sem_fonte(frase, False, False)
    assert "22" not in texto and "120" not in texto and "63" not in texto and "gratuita" not in texto and "de graça" not in texto and "sem custo" not in texto
    assert "Não consegui" not in texto  # sem pergunta de valor não há frase fixa


def test_G2_so_o_trecho_entre_parenteses_sai_e_o_resto_da_frase_fica():
    assert sem_valor_nem_canal_sem_fonte("No dia 2, visite o Louvre (ingresso de 22 €) e depois almoce no Marais.", False, False) == (
        "No dia 2, visite o Louvre e depois almoce no Marais."
    )


def test_G2_no_fluxo_completo_a_gratuidade_oferecida_sem_pedido_nao_chega_a_pessoa(monkeypatch):
    r = _responder(monkeypatch, "Visite o Louvre; a entrada é gratuita no primeiro domingo do mês. O museu fica no centro da cidade.", "o que fazer no domingo?")
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "gratuita" not in texto and "O museu fica no centro da cidade." in texto and "Não consegui" not in texto


@pytest.mark.parametrize(
    "frase",
    ["Bilhete: 22 euros.", "Os bilhetes custam 22.", "O passe de 2 dias sai por 52.", "Tickets a partir de 17.", "Passes a 52 euros."],
)
def test_G4_bilhete_passe_e_ticket_entram_no_lexico_com_o_gate_ligado(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, True, False) == ""


@pytest.mark.parametrize(
    "fala",
    ["O ingresso custa 22 euros e o museu abre às 9h.", "O ingresso custa 22 euros. O museu abre às 9h e fecha às 18h."],
)
def test_G3_o_r5_compara_so_numeros_de_valor_e_nao_horarios(fala):
    assert conferir_valores_com_fonte(fala, "Museu do Louvre: ingresso 22 euros.") == fala


def test_G3_valor_que_nao_confere_sai_mesmo_com_horario_na_frase():
    assert conferir_valores_com_fonte("O ingresso custa 18 euros e o museu abre às 9h.", "Museu do Louvre: ingresso 22 euros.") == "Não consegui confirmar o valor atual."
    assert conferir_valores_com_fonte("O ingresso custa 18 euros. O museu abre às 9h.", "Museu do Louvre: ingresso 22 euros.") == "O museu abre às 9h."


# ---------- reavaliação 3: H1 (valor curto com a pergunta de preço neste turno) e H2 (moeda por extenso) ----------


@pytest.mark.parametrize("frase", ["Inteira 22, meia 11.", "Sai 16.", "Vale 22.", "O passe fica em 52.", "Ingresso: 22.", "Meia 11."])
def test_H1_valor_curto_sai_quando_a_pessoa_perguntou_preco_neste_turno(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, True, True) == "Não consegui confirmar o valor atual."


@pytest.mark.parametrize(
    "frase",
    ["Meia hora de fila.", "Fica em 2 minutos da estação.", "Vale a pena chegar às 9h.", "A fila sai às 10h.", "A entrada fica a 300 m daqui.", "Vale 2 horas."],
)
def test_H1_duracao_horario_e_distancia_nao_sao_valor_nem_com_a_pergunta_de_preco(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, True, True) == frase


def test_H1_sem_a_pergunta_neste_turno_o_valor_curto_nao_e_tocado():
    assert sem_valor_nem_canal_sem_fonte("Inteira 22, meia 11.", False, False) == "Inteira 22, meia 11."


@pytest.mark.parametrize("frase", ["O ingresso custa vinte euros.", "A entrada custa cerca de vinte e dois euros.", "Cobram trinta reais."])
def test_H2_moeda_por_extenso_com_verbo_de_preco_sai_sempre_sem_pergunta(frase):
    assert sem_valor_nem_canal_sem_fonte(frase, False, False) == ""


def test_H2_numero_por_extenso_sem_moeda_nem_verbo_nao_e_tocado():
    assert sem_valor_nem_canal_sem_fonte("São cinco atrações em dois dias.", False, False) == "São cinco atrações em dois dias."


# ---------- prova real (30/11): P1 nomes, P2 aviso, P3 utm_* ----------

from app.ia.verificacao import AVISO_NOMES_NAO_VERIFICADOS, nomes_proprios_nao_verificados  # noqa: E402
from app.validacao import url_sem_rastreio  # noqa: E402

# Textos REAIS do modelo (antes do filtro) que a verificação de nomes da T16 removeu na prova real:
T1_REAL = (
    "Você compra pelo sistema de ingressos do Louvre, escolhendo a data e o horário da visita. A fonte consultada indica que o ingresso "
    "individual custa €22, é nominal e válido só para a data/horário escolhidos; a entrada principal para quem reserva horário online é a Pirâmide."
)
T2_REAL = (
    "€22 para residentes/cidadãos do EEE e €32 para não residentes, segundo a fonte consultada. "
    "Menores de 18 anos e residentes do EEE com menos de 26 anos têm entrada gratuita."
)
_RESUMO_REAL = "Museu do Louvre: ingresso individual €22 (EEA residents) e €32 para não residentes; ingresso nominal; a entrada para quem reserva horário é a Pyramid. Menores de 18 anos: entrada gratuita."


def test_P1_diagnostico_os_tokens_que_viraram_nome_eram_Piramide_e_EEE():
    """Os tokens que a T16 barrou na prova real: ['Pirâmide'] (T1) e ['EEE'] (T2). Agora só valem COM fonte web e o token no resumo."""

    from tests.test_ia_assistente import _contexto_com_proposta

    contexto = _contexto_com_proposta()
    frases = ["A entrada principal é a Pirâmide.", "€22 para residentes do EEE.", "Menores de 18 anos e residentes do EEE têm entrada gratuita."]
    for frase in frases:
        assert nomes_proprios_nao_verificados(frase, contexto, (), "", ())  # sem fonte web: continuam barrados (não são comuns em geral)
    termos = frozenset({"pyramid", "eea", "ingresso"})  # tokens do resumo da busca (mapa bilíngue: Pirâmide↔Pyramid, EEE↔EEA)
    for frase in frases:
        assert nomes_proprios_nao_verificados(frase, contexto, (), "", (), termos) == []


def test_P1_menores_e_residentes_abrem_frase_sem_virar_nome_mesmo_sem_fonte():
    from tests.test_ia_assistente import _contexto_com_proposta

    assert nomes_proprios_nao_verificados("Menores de 18 anos têm desconto.", _contexto_com_proposta(), (), "", ()) == []
    assert nomes_proprios_nao_verificados("Residentes pagam menos.", _contexto_com_proposta(), (), "", ()) == []


@pytest.mark.parametrize(
    "texto",
    [
        "Recomendo o Cúpula, ótimo para drinks.", "Jante no Le Pátio, tem a melhor vista.", "O Pátio é o melhor restaurante da região.",
        "O Obelisco tem a melhor pizza da cidade.", "A Esplanada serve o melhor brunch.", "O bar ID é excelente.", "Jante no Saguão, nota 4,8.",
        "A Pirâmide é um ótimo restaurante.",
    ],
)
def test_P1_as_8_frases_do_revisor_ficam_barradas_sem_fonte_e_com_fonte_quando_o_token_nao_esta_no_resumo_ou_a_frase_tem_estabelecimento(texto):
    from tests.test_ia_assistente import _contexto_com_proposta

    contexto = _contexto_com_proposta()
    assert nomes_proprios_nao_verificados(texto, contexto, (), "", ())  # sem fonte web
    assert nomes_proprios_nao_verificados(texto, contexto, (), "", (), frozenset({"ingresso", "preco", "louvre"}))  # com fonte, token ausente do resumo
    # com fonte e o token (ou equivalente) NO resumo, a frase com tipo de estabelecimento, elogio, nota ou recomendação continua barrada
    todos = frozenset({"pyramid", "pyramide", "eea", "eu", "id", "dome", "courtyard", "obelisk", "esplanade", "lobby", "hall", "usa", "vat"})
    assert nomes_proprios_nao_verificados(texto, contexto, (), "", (), todos)


@pytest.mark.parametrize("termo", ["Pirâmide", "Cúpula", "Pátio", "Obelisco", "Saguão", "EEE", "UE", "ID"])
def test_P1_token_so_vale_se_ele_ou_o_equivalente_estiver_no_resumo(termo):
    from tests.test_ia_assistente import _contexto_com_proposta

    contexto = _contexto_com_proposta()
    frase = f"A entrada é pelo {termo}."
    assert nomes_proprios_nao_verificados(frase, contexto, (), "", (), frozenset({"louvre", "ingresso"})) != []
    equivalente = {"Pirâmide": "pyramid", "Cúpula": "dome", "Pátio": "courtyard", "Obelisco": "obelisk", "Saguão": "lobby", "EEE": "eea", "UE": "eu", "ID": "id"}[termo]
    assert nomes_proprios_nao_verificados(frase, contexto, (), "", (), frozenset({equivalente})) == []


@pytest.mark.parametrize("texto", ["O Restaurante Pirâmide é ótimo.", "Visite o Bar Pirâmide.", "Jante no Restaurante EEE.", "O Golpe Fino fica ao lado."])
def test_P1_sem_abrir_brecha_nome_com_tipo_continua_barrado_mesmo_com_o_token_no_resumo(texto):
    from tests.test_ia_assistente import _contexto_com_proposta

    assert nomes_proprios_nao_verificados(texto, _contexto_com_proposta(), (), "", (), frozenset({"pyramid", "eea", "golpe", "fino"})) != []


def test_P1_no_fluxo_completo_sem_fonte_web_a_estrutura_inventada_nao_passa(monkeypatch):
    r = _responder(monkeypatch, "Recomendo o Cúpula, ótimo para drinks.", "onde jantar?")
    assert "Cúpula" not in r.mensagem_do_assistente.texto_da_mensagem


def test_P1_no_fluxo_completo_com_fonte_a_frase_de_estabelecimento_com_token_do_resumo_continua_barrada(monkeypatch):
    r = _responder_com_web(monkeypatch, _RESUMO_REAL, "O ingresso custa €22. A Pirâmide é um ótimo restaurante.", mensagem="Quanto custa o ingresso do Louvre?")
    assert "ótimo restaurante" not in r.mensagem_do_assistente.texto_da_mensagem


def test_P1_fixture_T1_real_a_frase_com_fonte_nao_e_mais_removida(monkeypatch):
    r = _responder_com_web(monkeypatch, _RESUMO_REAL, T1_REAL, mensagem="Onde compro ingressos para o Louvre?")
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "Pirâmide" in texto and "custa €22" in texto and "Fonte: louvre.fr" in texto
    assert AVISO_NOMES_NAO_VERIFICADOS not in r.avisos  # P2


def test_P1_fixture_T2_real_a_frase_de_gratuidade_com_fonte_nao_e_mais_removida(monkeypatch):
    r = _responder_com_web(monkeypatch, _RESUMO_REAL, T2_REAL, mensagem="Quanto custa o ingresso do Louvre?")
    texto = r.mensagem_do_assistente.texto_da_mensagem
    assert "€22 para residentes do EEE" in texto.replace("cidadãos do EEE", "do EEE") or "€22" in texto
    assert "Menores de 18 anos" in texto and "gratuita" in texto
    assert AVISO_NOMES_NAO_VERIFICADOS not in r.avisos


@pytest.mark.parametrize(
    "texto",
    [
        "O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino fica ao lado. Ele é ótimo.",  # A2/Golpe Fino
        "O ingresso custa 22 euros. No site há o Restaurante Golpe Fino; reserve lá.",  # M1
        "Quer que eu pesquise o Bar Fulano? Ele tem nota 4,8 e é o melhor da cidade.",  # A1
    ],
)
def test_P1_as_brechas_A1_A2_M1_e_Golpe_Fino_continuam_bloqueadas(monkeypatch, texto):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino fica ao lado.", texto)
    saida = r.mensagem_do_assistente.texto_da_mensagem
    assert "ótimo" not in saida and "melhor da cidade" not in saida and "reserve lá" not in saida and "nota 4,8" not in saida


def test_P2_o_aviso_de_nomes_so_aparece_quando_um_estabelecimento_foi_retirado(monkeypatch):
    r = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros.", "O ingresso custa 22 euros. Compre o Paris Museum Pass.")
    assert AVISO_NOMES_NAO_VERIFICADOS in r.avisos and "Paris Museum Pass" not in r.mensagem_do_assistente.texto_da_mensagem
    limpo = _responder_com_web(monkeypatch, "Museu do Louvre: 22 euros.", "O ingresso custa 22 euros.")
    assert AVISO_NOMES_NAO_VERIFICADOS not in limpo.avisos


def test_P2_sem_nome_barrado_nao_ha_aviso_nem_quando_so_ha_frase_atribuida_a_fonte(monkeypatch):
    r = _responder_com_web(
        monkeypatch, "Museu do Louvre: 22 euros. Restaurante Golpe Fino fica ao lado.",
        "O ingresso custa 22 euros. Segundo o site, o Restaurante Golpe Fino fica ao lado.",
    )
    assert "Golpe Fino" in r.mensagem_do_assistente.texto_da_mensagem and AVISO_NOMES_NAO_VERIFICADOS not in r.avisos


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        ("https://www.louvre.fr/en/visit/hours-admission/tickets-and-prices?utm_source=openai", "https://www.louvre.fr/en/visit/hours-admission/tickets-and-prices"),
        ("https://contact.louvre.fr/?a=1&utm_source=openai&utm_medium=x&b=2", "https://contact.louvre.fr/?a=1&b=2"),
        ("https://www.louvre.fr/?UTM_Campaign=z", "https://www.louvre.fr/"),
        ("https://www.louvre.fr/x?fbclid=abc", "https://www.louvre.fr/x"),
        ("https://www.louvre.fr/x?lang=pt", "https://www.louvre.fr/x?lang=pt"),
        ("https://www.louvre.fr/", "https://www.louvre.fr/"),
    ],
)
def test_P3_utm_e_rastreadores_saem_da_url_e_o_resto_fica(url, esperado):
    assert url_sem_rastreio(url) == esperado
    assert busca_web.fonte_valida("t", url).url == esperado


def test_P3_a_url_sem_utm_e_o_que_vai_para_fontes_e_para_o_historico(monkeypatch):
    memoria = _cenario(monkeypatch)
    from app.ia.ferramentas import NOME_WEB
    from tests.test_tarefa16_assistente import WebFalsa, _servico_web
    from app.ia.busca_web import FonteWeb

    web = WebFalsa(fontes=(FonteWeb("Louvre", "https://www.louvre.fr/en/visit?utm_source=openai"),))

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta="preço do ingresso do Museu do Louvre"))
        return _saida("O ingresso custa 22 euros.", "pergunta")

    r = asyncio.run(_servico_web(memoria, _Modelo(roteiro), web).conversar(_CONTA, _VIAGEM, "Quanto custa o ingresso para o Louvre?"))
    assert [f.url for f in r.fontes] == ["https://www.louvre.fr/en/visit"]
    fala = next(m for m in memoria.mensagens if m.quem_escreveu == "assistente")
    assert fala.fontes[0]["url"] == "https://www.louvre.fr/en/visit"


def test_P3_mensagem_antiga_gravada_com_utm_volta_limpa_na_leitura():
    mensagem = SimpleNamespace(
        id=uuid.uuid4(), id_da_conversa=uuid.uuid4(), ordem_da_mensagem=2, quem_escreveu="assistente", texto_da_mensagem="oi",
        data_envio=datetime(2026, 11, 30, tzinfo=timezone.utc), fontes_consultadas_em=HOJE,
        fontes=[{"titulo": "ok", "url": "https://www.louvre.fr/x?utm_source=openai", "origem": "web"}],
    )
    assert [f.url for f in saida_da_mensagem(mensagem).fontes] == ["https://www.louvre.fr/x"]


# ---------- R5: gratuidade reconhecida também no resumo em inglês/francês ----------

_FRASE_T2_GRATUIDADE = "Menores de 18 anos e residentes do EEE com menos de 26 anos têm entrada gratuita."


@pytest.mark.parametrize(
    "resumo",
    [
        "Admission is free for under-18s and EEA residents under 26.", "Free admission for visitors under 18.", "Free entry for under-26 EEA residents.",
        "Entry is free of charge for minors.", "There is no charge for under-18s.", "Complimentary admission for children.",
        "Gratuit pour les moins de 18 ans.", "Entrée gratuite pour les moins de 26 ans.", "Entrada gratuita para menores de 18 anos.",
    ],
)
def test_R5_gratuidade_dita_na_fonte_em_ingles_ou_frances_mantem_a_frase(resumo):
    assert conferir_valores_com_fonte(_FRASE_T2_GRATUIDADE, resumo) == _FRASE_T2_GRATUIDADE


@pytest.mark.parametrize(
    "resumo",
    ["Single ticket €22 for EEA residents and €32 for non-residents.", "Tickets €22 must be booked online for a time slot.", "Billet individuel 22 € pour les résidents de l'EEE."],
)
def test_R5_resumo_sem_gratuidade_remove_a_frase_de_gratuidade(resumo):
    assert conferir_valores_com_fonte(_FRASE_T2_GRATUIDADE, resumo) == "Não consegui confirmar o valor atual."
    assert conferir_valores_com_fonte(f"O ingresso custa €22. {_FRASE_T2_GRATUIDADE}", resumo) == "O ingresso custa €22."


def test_R5_fluxo_completo_da_T2_real_com_resumo_em_ingles(monkeypatch):
    resumo = "Museu do Louvre: single ticket €22 (EEA residents), €32 non-residents. Admission is free for under-18s and EEA residents under 26."
    r = _responder_com_web(monkeypatch, resumo, T2_REAL, mensagem="Quanto custa o ingresso do Louvre?")
    assert "têm entrada gratuita" in r.mensagem_do_assistente.texto_da_mensagem
    busca_web.esquecer_cache()  # a segunda busca não pode reaproveitar o resumo da primeira
    sem = _responder_com_web(monkeypatch, "Museu do Louvre: single ticket €22 (EEA residents), €32 non-residents.", T2_REAL, mensagem="Quanto custa o ingresso do Louvre?")
    assert "gratuita" not in sem.mensagem_do_assistente.texto_da_mensagem and "€22" in sem.mensagem_do_assistente.texto_da_mensagem
