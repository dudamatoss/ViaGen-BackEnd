"""Tarefa 20: fonte oficial, busca garantida em pergunta de preço e filtro de nomes. Provedor sempre por dublê."""

import asyncio
import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from app.ia import busca_web
from app.ia import cliente as modulo_do_cliente
from app.ia.assistente import AssistenteServico
from app.ia.busca_web import FonteWeb, ler_resposta
from app.ia.ferramentas import NOME_WEB, ExecutorDeFerramentas, pede_preco_de_lugar
from app.esquemas.mensagem import FonteDaMensagem
from app.ia.fonte_oficial import candidatos_do_assunto, classificar, compartilhado, dominios_do_lugar
from app.ia.prompts.saida import SaidaDoTurno
from app.ia.turno import _redigir_com_fonte, sem_alegar_oficial
from app.servicos import recomendacoes
from tests.test_assistente_b1 import _resultado
from tests.test_assistente_b2 import _args, _cenario, _fabrica, _Modelo, _pesquisador, _saida
from tests.test_ia_assistente import _CONTA, _VIAGEM
from tests.test_ia_assistente import _configuracao as _configuracao_do_assistente
from tests.test_ia_geracao_roteiro import _configuracao, _contexto


def _candidato(nome, site):
    return SimpleNamespace(nome=nome, site=site, cidade="Roma", pais="Itália")


def _citacoes(*urls):
    anotacoes = [{"type": "url_citation", "url": url, "title": url} for url in urls]
    return {"output": [{"type": "message", "content": [{"text": "Inteira 18 euros.", "annotations": anotacoes}]}]}


def test_oficial_na_quarta_citacao_vem_primeiro_e_so_tres_saem():
    corpo = _citacoes("https://a.example/1", "https://b.example/2", "https://c.example/3", "https://ticketing.colosseo.it/pt")
    _texto, fontes = ler_resposta(corpo, ("colosseo.it",))
    assert [(f.url, f.oficial) for f in fontes] == [
        ("https://ticketing.colosseo.it/pt", True), ("https://a.example/1", False), ("https://b.example/2", False),
    ]


@pytest.mark.parametrize(
    "url",
    ["https://colosseo-tickets.com/x", "https://colosseo.it.exemplo.com/x", "https://falsocolosseo.it/x"],
)
def test_dominio_imitador_nao_e_oficial(url):
    assert classificar([FonteWeb("t", url)], ("colosseo.it",))[0].oficial is False


def test_dominio_pai_plataforma_e_link_do_mapa_nunca_sao_oficiais():
    assert classificar([FonteWeb("t", "https://beniculturali.it/x")], ("parco.beniculturali.it",))[0].oficial is False
    assert dominios_do_lugar([_candidato("Coliseu", "https://www.facebook.com/coliseu")]) == ()
    assert classificar([FonteWeb("t", "https://colosseo.it", origem="google_maps")], ("colosseo.it",))[0].oficial is False


def test_so_o_lugar_perguntado_define_o_dominio():
    candidatos = [_candidato("Coliseu", "https://colosseo.it"), _candidato("Hotel Roma", "https://hotelroma.example")]
    achados = candidatos_do_assunto(candidatos, ("preço do ingresso do Coliseu, Roma",), frozenset({"roma"}))
    assert [c.nome for c in achados] == ["Coliseu"]


@pytest.mark.parametrize(
    "mensagem, esperado",
    [
        ("Quanto custa o ingresso para o Coliseu?", True),
        ("qual é o valor do ingresso para o colisseo", True),
        ("me mande o link de onde compra ingressos no panteão", True),
        ("quanto tempo leva até o Coliseu?", False),
        ("qual o orçamento da viagem?", False),
        ("coloque o Coliseu no dia 2", False),
    ],
)
def test_gatilho_da_pergunta_de_preco(mensagem, esperado):
    assert pede_preco_de_lugar(mensagem) is esperado


def _executor(mensagem, ligada=True):
    return ExecutorDeFerramentas(
        configuracao=_configuracao().model_copy(update={"viagen_busca_web_ativa": ligada}),
        contexto=_contexto("Roma"),
        mensagem=mensagem,
        recentes=(),
        pesquisar=None,
        escopo=(uuid.uuid4(), uuid.uuid4()),
    )


def test_garantir_busca_so_com_a_flag_e_pergunta_de_preco_sem_pesquisa():
    pergunta = "Quanto custa o ingresso para o Coliseu?"
    assert _executor(pergunta).garantir_busca(None)[1] == NOME_WEB
    assert _executor(pergunta, ligada=False).garantir_busca(None) is None
    assert _executor("o que fazer em Roma?").garantir_busca(None) is None
    ja_pesquisou = _executor(pergunta)
    ja_pesquisou.buscas_web = 1
    assert ja_pesquisou.garantir_busca(None) is None


def test_o_turno_forca_a_pesquisa_mesmo_na_ultima_folga_e_ainda_responde(monkeypatch):
    """O modelo gasta duas rodadas em ferramentas e responde na 3ª sem pesquisar: a 4ª é forçada e há uma 5ª para a resposta."""

    pedidos, executadas = [], []

    def resposta(ferramenta=None, texto="ok"):
        saida = [] if ferramenta is None else [SimpleNamespace(type="function_call", name=ferramenta, call_id="c", arguments="{}")]
        return SimpleNamespace(
            status="completed", output=saida, output_parsed=SaidaDoTurno(intencao="pergunta", texto=texto), model="m", usage=None
        )

    fila = [resposta("pesquisar_lugares"), resposta("detalhes_do_lugar"), resposta(texto="não sei"), resposta(NOME_WEB), resposta(texto="18 euros")]

    async def chamar(_cliente, pedido, _formato):
        pedidos.append(pedido["tool_choice"])
        return fila.pop(0)

    async def executar(nome, _argumentos):
        executadas.append(nome)
        return "{}"

    monkeypatch.setattr(modulo_do_cliente, "_chamar", chamar)
    monkeypatch.setattr(modulo_do_cliente, "obter_cliente", lambda _c: None)
    monkeypatch.setattr(modulo_do_cliente, "_itens_para_reenviar", lambda *_a: [])
    uso = asyncio.run(
        modulo_do_cliente.solicitar_turno(
            _configuracao(), instrucoes="i", entrada=[], ferramentas=[], executar=executar,
            garantir_busca=lambda _s: ("pesquise", NOME_WEB),
        )
    )
    assert pedidos[3] == {"type": "function", "name": NOME_WEB} and executadas[-1] == NOME_WEB
    assert uso.saida.texto == "18 euros" and uso.rodadas == 5


def _com_fonte(mensagem, resumo_nomes, oficial=True):
    executor = _executor(mensagem)
    executor.nomes_da_fonte = resumo_nomes
    executor.fontes = [FonteWeb("t", "https://colosseo.it", oficial=oficial)]
    return executor


def test_resposta_de_preco_mantem_nomes_que_vem_da_fonte():
    texto = "O ingresso Full Experience inclui o Fórum Romano e o Monte Palatino por 24 euros."
    executor = _com_fonte("Quanto custa o ingresso para o Coliseu?", ("Full Experience", "Fórum Romano", "Monte Palatino"))
    assert _redigir_com_fonte(texto, executor.contexto, (), executor) == texto


@pytest.mark.parametrize(
    "texto",
    [
        "O ingresso é vendido pelo parceiro Roma Tickets com desconto de 20 euros.",
        "No Restaurante Bellatrix a entrada custa 10 euros.",
        "O Roma Magic Pass tem ingresso incrível, imperdível.",
    ],
)
def test_comercial_estabelecimento_e_elogio_continuam_barrados(texto):
    executor = _com_fonte("Quanto custa o ingresso para o Coliseu?", ("Roma Tickets", "Restaurante Bellatrix", "Roma Magic Pass"))
    assert _redigir_com_fonte(texto, executor.contexto, (), executor) is None


def test_sem_fonte_oficial_o_texto_nao_diz_oficial():
    assert sem_alegar_oficial("Compre no site oficial ou na bilheteria oficial.") == "Compre no site consultado ou na bilheteria consultada."


@pytest.mark.parametrize("falha", [False, True])
def test_coliseu_de_ponta_a_ponta_o_servidor_acha_o_site_e_marca_ou_oferece_o_link(monkeypatch, falha):
    """O modelo só pesquisa na web: o servidor busca o lugar no mapa para saber o site (C4)."""

    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    memoria = _cenario(monkeypatch)
    recebidos = []

    async def web(_configuracao, consulta, *, id_da_viagem, id_do_usuario, dominios_oficiais=()):
        recebidos.append(dominios_oficiais)
        if falha:
            raise busca_web.BuscaWebIndisponivel("sem resultado com fonte")
        fontes = tuple(classificar([FonteWeb("Revenda", "https://revenda.example/"), FonteWeb("Oficial", "https://colosseo.it/pt")], dominios_oficiais))
        return busca_web.ResultadoDaBuscaWeb("Coliseu: inteira 18 euros.", fontes, date(2026, 12, 7))

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta="preço do ingresso do Coliseu"))
        return _saida("Não consegui confirmar o valor." if falha else "A inteira custa 18 euros no site oficial.", "pergunta")

    lugar = _resultado("Coliseu", "ChIJ-coliseu").model_copy(update={"site": "https://colosseo.it/"})
    servico = AssistenteServico(
        _fabrica(memoria),
        _configuracao_do_assistente(viagen_busca_web_ativa=True),
        turno=_Modelo(roteiro),
        pesquisar=_pesquisador([lugar]),
        buscar_na_web=web,
    )
    resultado = asyncio.run(servico.conversar(_CONTA, _VIAGEM, "Quanto custa o ingresso para o Coliseu?"))

    assert recebidos == [("colosseo.it",)]
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    if falha:
        assert [(f.url, f.origem, f.oficial) for f in resultado.fontes] == [("https://colosseo.it/", "google_maps", False)]
        assert "18" not in texto
    else:
        assert resultado.fontes[0].url == "https://colosseo.it/pt" and resultado.fontes[0].oficial is True
        assert "18 euros" in texto and "consultado em 07/12/2026" in texto
        gravada = [m for m in memoria.mensagens if m.quem_escreveu == "assistente"][-1]
        assert gravada.fontes[0]["oficial"] is True and "oficial" not in gravada.fontes[1]


# ---------- B2: quem é oficial ----------


@pytest.mark.parametrize(
    "site, fonte, oficial",
    [
        ("https://www.colosseo.it/", "https://ticketing.colosseo.it/x", True),
        ("https://colosseo.it", "https://WWW.Colosseo.it.:443/x", True),
        ("https://www.colosseo.it/", "https://colosseo.it.exemplo.com/x", False),
        ("https://www.colosseo.it/", "https://colosseo-tickets.com/x", False),
        ("https://www.colosseo.it/", "https://xcolosseo.it/x", False),
        ("https://www.colosseo.it/", "https://col\u043esseo.it/x", False),  # "o" cirílico
        ("https://coliseu.wixsite.com/site", "https://coliseu.wixsite.com/site", False),
        ("https://sites.google.com/view/coliseu", "https://sites.google.com/view/coliseu", False),
        ("https://linktr.ee/coliseu", "https://linktr.ee/coliseu", False),
        ("https://www.tripadvisor.it/coliseu", "https://www.tripadvisor.it/coliseu", False),
        ("https://www.gov.br/museus", "https://qualquer.gov.br/x", False),
        ("https://www.gov.br/museus", "https://www.gov.br/museus/ingressos", True),
    ],
)
def test_regra_do_oficial(site, fonte, oficial):
    assert classificar([FonteWeb("t", fonte)], dominios_do_lugar([_candidato("Coliseu", site)]))[0].oficial is oficial


@pytest.mark.parametrize(
    "dominio",
    "musement.com klook.com headout.com civitatis.com booking.com expedia.com.br ticketmaster.it hellotickets.com tiqets.com "
    "getyourguide.pt viator.com google.com.br maps.app.goo.gl g.page instagram.com".split(),
)
def test_agregadores_e_hosts_compartilhados_nunca_sao_oficiais(dominio):
    assert compartilhado(dominio)
    assert dominios_do_lugar([_candidato("Coliseu", f"https://{dominio}/coliseu")]) == ()


def test_mensagem_antiga_le_oficial_falso():
    antiga = FonteDaMensagem.model_validate({"titulo": "t", "url": "https://colosseo.it", "origem": "web"})
    assert antiga.oficial is False


# ---------- B3: o que dispara a rodada paga ----------


@pytest.mark.parametrize(
    "mensagem",
    [
        "Quanto custa o ingresso do Coliseu?",
        "preço da entrada do Rijksmuseum",
        "qual é o valor do ingresso para o colisseo",
        "qual valor do ingresso para entrar no panteão",
        "me mande o link de onde compra ingressos no panteão",
    ],
)
def test_b3_dispara_uma_vez_so(mensagem):
    executor = _executor(mensagem)
    assert executor.garantir_busca(None)[1] == NOME_WEB
    assert executor.garantir_busca(None) is None


@pytest.mark.parametrize(
    "mensagem",
    [
        "Reserve meia hora para a fila",
        "a entrada principal fica na Pirâmide",
        "Seu orçamento de R$ 3.000 está bom",
        "quanto tempo leva até Bruges?",
        "qual a distância?",
        "quanto é a distância até Bruges?",
        "quanto custa a viagem toda?",
        "quanto custa?",
        "quanto custa o ingresso?",
        "o que fazer em Roma?",
    ],
)
def test_b3_nao_dispara_nem_consulta_o_mapa_ou_a_web(mensagem):
    executor = _executor(mensagem)
    assert executor.pergunta_de_preco() is False and executor.garantir_busca(None) is None


def test_b3_nunca_depois_de_falha_nem_com_a_cota_esgotada():
    falhou = _executor("Quanto custa o ingresso do Coliseu?")
    falhou.busca_web_falhou = True
    assert falhou.garantir_busca(None) is None

    def cobrar():
        raise AssertionError("nao deve cobrar")

    cobrar.ha_folga = lambda: False
    marca = busca_web.definir_cobranca_da_busca(cobrar)
    try:
        assert _executor("Quanto custa o ingresso do Coliseu?").garantir_busca(None) is None
    finally:
        busca_web.restaurar_cobranca_da_busca(marca)


@pytest.mark.parametrize("mensagem, forca", [("Quanto custa o ingresso do Coliseu?", True), ("quanto tempo leva até Bruges?", False)])
def test_b3_contando_chamadas_do_modelo_e_da_web(monkeypatch, mensagem, forca):
    chamadas_do_modelo, buscas = [], []
    executor = _executor(mensagem)

    async def web(*_a, **_k):
        buscas.append(1)
        raise busca_web.BuscaWebIndisponivel("falhou")

    executor._buscar_na_web = web

    async def sem_mapa(_args):
        return "{}"

    executor._pesquisar_lugares = sem_mapa

    def resposta(ferramenta=None):
        saida = [] if ferramenta is None else [
            SimpleNamespace(type="function_call", name=ferramenta, call_id="c", arguments='{"consulta":"ingresso do Coliseu"}')
        ]
        return SimpleNamespace(
            status="completed", output=saida, output_parsed=SaidaDoTurno(intencao="pergunta", texto="x"), model="m", usage=None
        )

    async def chamar(_cliente, pedido, _formato):
        chamadas_do_modelo.append(pedido["tool_choice"])
        return resposta(NOME_WEB if isinstance(pedido["tool_choice"], dict) else None)

    monkeypatch.setattr(modulo_do_cliente, "_chamar", chamar)
    monkeypatch.setattr(modulo_do_cliente, "obter_cliente", lambda _c: None)
    monkeypatch.setattr(modulo_do_cliente, "_itens_para_reenviar", lambda *_a: [])
    asyncio.run(
        modulo_do_cliente.solicitar_turno(
            _configuracao(), instrucoes="i", entrada=[], ferramentas=[], executar=executor.executar,
            garantir_busca=executor.garantir_busca,
        )
    )
    # Com disparo: resposta, rodada forçada e resposta final (a falha da busca não força de novo).
    assert (len(chamadas_do_modelo), len(buscas)) == ((3, 1) if forca else (1, 0))


# ---------- revisão de código: B2 (revenda), M1 (busca escondida) e M2 (gatilho) ----------

_REVENDAS = [
    ("Ingressos sem fila com a Skip Line Roma por 39 euros.", "Skip Line Roma"),
    ("O ingresso com guia da Golden Tours custa 59 euros.", "Golden Tours"),
    ("O ingresso inclui transfer da Roma Express por 45 euros.", "Roma Express"),
    ("Ingresso: 39 euros pela Colosseum Tickets Online.", "Colosseum Tickets Online"),
    ("O ingresso de 30 euros é vendido pela Vesta Roma.", "Vesta Roma"),
]


@pytest.mark.parametrize("oficial", [True, False])
@pytest.mark.parametrize("texto, nome", _REVENDAS)
def test_anuncio_de_revenda_sem_atribuicao_e_barrado_mesmo_com_fonte_oficial(texto, nome, oficial):
    executor = _com_fonte("Quanto custa o ingresso para o Coliseu?", (nome,), oficial)
    assert _redigir_com_fonte(texto, executor.contexto, (), executor) is None


def test_sem_fonte_oficial_nome_da_fonte_volta_a_exigir_atribuicao():
    executor = _com_fonte("Quanto custa o ingresso para o Coliseu?", ("Full Experience", "Fórum Romano"), oficial=False)
    sem = "O ingresso Full Experience inclui o Fórum Romano por 24 euros."
    com = "Segundo o site consultado, o ingresso Full Experience inclui o Fórum Romano por 24 euros."
    assert _redigir_com_fonte(sem, executor.contexto, (), executor) is None
    assert _redigir_com_fonte(com, executor.contexto, (), executor) == com


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("Veja os sites oficiais.", "Veja os sites consultados."),
        ("Há bilheterias oficiais.", "Há bilheterias consultadas."),
        ("Os portais oficiais e os canais oficiais.", "Os portais consultados e os canais consultados."),
        ("A página oficial.", "A página consultada."),
    ],
)
def test_concordancia_ao_tirar_o_oficial(texto, esperado):
    assert sem_alegar_oficial(texto) == esperado


@pytest.mark.parametrize(
    "mensagem",
    [
        "Quanto custa o táxi do aeroporto até o hotel?",
        "quanto custa o metrô em Roma?",
        "quanto custa a gasolina até Bruges?",
        "quanto custa o voo de Roma para Bruxelas?",
        "preço da passagem para o Atomium",
        "Quanto custa o ingresso para Crianças?",
        "quanto custa o ingresso para Estudantes?",
    ],
)
def test_m2_nao_forca_a_busca(mensagem):
    assert _executor(mensagem).garantir_busca(None) is None


def test_m1_a_busca_escondida_serve_so_para_o_site():
    executor = _executor("Quanto custa o ingresso do Coliseu?")
    executor._pesquisar = _pesquisador(
        [
            _resultado(nome, f"ChIJ-{n}").model_copy(update={"site": f"https://{n}.example.it/"})
            for n, nome in enumerate(("Coliseu", "Cantina Bellatrix", "Bar Vesta"))
        ]
    )
    asyncio.run(executor._procurar_o_site_do_lugar("preço do ingresso do Coliseu"))
    assert executor.lugares_do_turno == {} and executor.todos_os_candidatos() == ()
    assert executor.dominios_do_assunto("ingresso do Coliseu") == ("0.example.it",)


def test_m1_resposta_com_nome_nao_verificado_nao_mostra_cartoes_da_busca_escondida(monkeypatch):
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    memoria = _cenario(monkeypatch)

    async def web(*_a, **_k):
        raise busca_web.BuscaWebIndisponivel("sem resultado com fonte")

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta="preço do ingresso do Coliseu"))
        return _saida("A Cantina Bellatrix vende o ingresso mais barato.", "recomendacao")

    lugares = [_resultado(nome, f"ChIJ-{nome[:3]}") for nome in ("Coliseu", "Cantina Bellatrix", "Bar Vesta")]
    servico = AssistenteServico(
        _fabrica(memoria), _configuracao_do_assistente(viagen_busca_web_ativa=True), turno=_Modelo(roteiro),
        pesquisar=_pesquisador(lugares), buscar_na_web=web,
    )
    resultado = asyncio.run(servico.conversar(_CONTA, _VIAGEM, "Quanto custa o ingresso para o Coliseu?"))
    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    assert not resultado.lugares and "Bellatrix" not in texto and "Bar Vesta" not in texto


@pytest.mark.parametrize(
    "url, convite",
    [
        ("https://colosseo.it/pt", "Confira nos links abaixo."),
        ("https://revenda.example/", "Confira nos links abaixo (não são do site oficial)."),
    ],
)
def test_resposta_toda_barrada_avisa_quando_nenhum_link_e_oficial(monkeypatch, url, convite):
    recomendacoes.esquecer_todos()
    busca_web.esquecer_cache()
    memoria = _cenario(monkeypatch)

    async def web(_c, _consulta, *, id_da_viagem, id_do_usuario, dominios_oficiais=()):
        fontes = tuple(classificar([FonteWeb("t", url)], dominios_oficiais))
        return busca_web.ResultadoDaBuscaWeb("Coliseu: 39 euros.", fontes, date(2026, 12, 7))

    async def roteiro(executar):
        await executar(NOME_WEB, _args(consulta="preço do ingresso do Coliseu"))
        return _saida("Ingressos sem fila com a Skip Line Roma por 39 euros.", "pergunta")

    lugar = _resultado("Coliseu", "ChIJ-coliseu").model_copy(update={"site": "https://colosseo.it/"})
    servico = AssistenteServico(
        _fabrica(memoria), _configuracao_do_assistente(viagen_busca_web_ativa=True), turno=_Modelo(roteiro),
        pesquisar=_pesquisador([lugar]), buscar_na_web=web,
    )
    resultado = asyncio.run(servico.conversar(_CONTA, _VIAGEM, "Quanto custa o ingresso para o Coliseu?"))
    primeira = resultado.mensagem_do_assistente.texto_da_mensagem.split("\n")[0]
    assert primeira == f"Não consegui confirmar o valor atual. {convite}"
