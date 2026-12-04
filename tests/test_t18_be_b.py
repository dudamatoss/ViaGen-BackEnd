"""T18 / BE-B: assistente. Sugestão de estabelecimento responde no chat com link do mapa, sem alterar o roteiro.

Só dublês: nada de rede, banco, OpenAI ou Google. Reaproveita o cenário (modelo falso + memória) dos testes do assistente.
"""

import asyncio
import json

import pytest

from app.esquemas.assistente import AcaoEscolherOpcao
from app.ia.ferramentas import ArgumentosDePesquisa, NOME_PESQUISAR, NOME_PROPOR
from app.ia.link_do_mapa import BASE_DA_URL, url_do_lugar
from app.ia.prompts.saida import LugarEscolhido
from app.ia.trava_de_inclusao import deve_recusar, pedido_explicito_de_inclusao
from app.ia.turno import FonteWeb, _fontes_persistidas, frase_de_oferta
from app.servicos import recomendacoes
from app.servicos.contexto_da_viagem import PontoDoContexto
from tests.test_assistente_b2 import _balada, _cenario, _item, _Modelo, _plano_de, _saida, _servico
from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar
from tests.test_tarefa12_etapa2_zero_perguntas import _contexto, _pesquisar


@pytest.fixture(autouse=True)
def _limpo():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _cafe(nome="Café Pasta", id_google="ChIJ-cafe-0001", **campos):
    return _balada(nome, id_google, categoria="Cafeteria", **campos)


def _recomendar(executar_extra=None):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro"))
        if executar_extra is not None:
            await executar_extra(executar)
        return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1", motivo="Tranquilo e bem avaliado")])

    return roteiro


# --- link do mapa ---------------------------------------------------------------------------------------------------------


def test_url_do_lugar_tem_o_formato_exato_e_escapa_tudo():
    url = url_do_lugar("Café & Cia #1?", "Rua A, 10 — Lisboa", "ChIJ-abc_123456")
    assert url.startswith(BASE_DA_URL) and url.startswith("https://www.google.com/maps/search/?api=1&query=")
    assert url == (
        "https://www.google.com/maps/search/?api=1&query=Caf%C3%A9%20%26%20Cia%20%231%3F%2C%20Rua%20A%2C%2010%20%E2%80%94%20Lisboa"
        "&query_place_id=ChIJ-abc_123456"
    )
    assert "\n" not in url_do_lugar("Nome\ncom\nquebra", None, "ChIJ-abc_123456") and "%0A" not in url_do_lugar("Nome\ncom\nquebra", None, "ChIJ-abc_123456")
    longo = url_do_lugar("N" * 400, "Rua", "ChIJ-abc_123456")
    assert longo.count("N") == 300  # corta o nome em 300 antes de codificar; o endereço é o primeiro a sair


@pytest.mark.parametrize("place_id", [None, "", "curto", "tem espaço-12345", "ChIJ&query=x", "a" * 600, "ChIJ/../etc"])
def test_place_id_fora_do_formato_nao_vira_link(place_id):
    assert url_do_lugar("Café", "Rua", place_id) is None
    assert url_do_lugar("", "Rua", "ChIJ-abc_123456") is None  # sem nome não há o que abrir


# --- recomendação responde no chat, sem proposta ---------------------------------------------------------------------------


def test_recomendacao_traz_link_estruturado_horario_e_fecho_sem_url_no_texto_e_sem_cartao(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    resultado = _falar(_servico(memoria, _Modelo(_recomendar()), [_cafe()]), "Me indica um café perto do Cristo Redentor.")

    texto = resultado.mensagem_do_assistente.texto_da_mensagem
    lugar = resultado.lugares[0]
    assert resultado.intencao == "recomendacao" and resultado.plano.pode_executar is False
    assert lugar.url_do_mapa.startswith(BASE_DA_URL) and "query_place_id=ChIJ-cafe-0001" in lugar.url_do_mapa
    assert lugar.horarios == ["segunda-feira: 22:00–05:00", "terça-feira: Fechado"]  # por padrão, sem a pessoa pedir
    assert lugar.avaliacao == 4.6
    assert "http" not in texto and "ChIJ" not in texto  # nunca no texto (nem vai à OpenAI no histórico)
    assert texto.rstrip().endswith("Se quiser, posso adicionar este café ao seu roteiro.")
    # persistido em campo estruturado, rotulado, sem data de consulta
    assert [(f.origem, f.titulo) for f in resultado.fontes] == [("mapa_do_lugar", "Café Pasta")]
    assert resultado.consultado_em is None
    gravada = next(m for m in reversed(memoria.mensagens) if m.quem_escreveu == "assistente")  # o que foi para o banco
    assert [f["origem"] for f in gravada.fontes] == ["mapa_do_lugar"] and gravada.fontes_consultadas_em is None
    assert gravada.fontes[0]["url"] == lugar.url_do_mapa and "http" not in gravada.texto_da_mensagem


def test_frase_final_e_do_servidor_e_concorda_com_a_categoria():
    from app.ia.turno import LugarExibido
    from app.servicos.recomendacoes import candidatos_da_pesquisa

    def exibido(nome, categoria):
        candidato = candidatos_da_pesquisa([_balada(nome, "ChIJ-xxx-000001", categoria=categoria)])[0]
        return LugarExibido(numero=1, candidato=candidato)

    assert frase_de_oferta([exibido("A", "Cafeteria")]) == "Se quiser, posso adicionar este café ao seu roteiro."
    assert frase_de_oferta([exibido("A", "Restaurante italiano")]) == "Se quiser, posso adicionar este restaurante ao seu roteiro."
    assert frase_de_oferta([exibido("A", "Bar")]) == "Se quiser, posso adicionar este bar ao seu roteiro."
    assert frase_de_oferta([exibido("A", "Mirante")]) == "Se quiser, posso adicionar este lugar ao seu roteiro."
    assert frase_de_oferta([exibido("A", "Bar"), exibido("B", "Bar")]) == "Se quiser, posso adicionar algum deles ao seu roteiro."


def test_no_maximo_3_lugares_por_resposta(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro"))
        return _saida("Separei opções.", "recomendacao", [LugarEscolhido(ref=f"b{i}") for i in range(1, 5)])

    resultados = [_cafe(f"Café {i}", f"ChIJ-cafe-000{i}") for i in range(1, 5)]
    resultado = _falar(_servico(memoria, _Modelo(roteiro), resultados), "Cafés?")
    assert len(resultado.lugares) == 3 and len(resultado.fontes) == 3  # o CHECK de `mensagens.fontes` aceita 1 a 3


# --- C2: convivência de fontes (máx. 3) ------------------------------------------------------------------------------------


def _link(n):
    return FonteWeb(titulo=f"L{n}", url=f"https://www.google.com/maps/search/?api=1&query=L{n}&query_place_id=ChIJ-{n:011d}", origem="mapa_do_lugar")


WEB = FonteWeb(titulo="Louvre", url="https://louvre.fr/ingressos", origem="web")
SITE = FonteWeb(titulo="Site", url="https://www.cafe.com/", origem="google_maps")


def test_fonte_web_reserva_uma_vaga_e_os_links_de_lugar_caem_para_2():
    finais = _fontes_persistidas((WEB,), (_link(1), _link(2), _link(3)))
    assert [f.origem for f in finais] == ["mapa_do_lugar", "mapa_do_lugar", "web"]


def test_sem_web_os_3_links_ficam_e_o_site_do_google_so_entra_se_sobrar_vaga():
    assert [f.origem for f in _fontes_persistidas((SITE,), (_link(1), _link(2), _link(3)))] == ["mapa_do_lugar"] * 3
    assert [f.origem for f in _fontes_persistidas((SITE,), (_link(1),))] == ["mapa_do_lugar", "google_maps"]
    assert [f.origem for f in _fontes_persistidas((WEB, SITE), (_link(1),))] == ["mapa_do_lugar", "web", "google_maps"]


def test_url_repetida_nao_ocupa_duas_vagas():
    assert len(_fontes_persistidas((SITE, SITE), ())) == 1


def test_link_de_lugar_sozinho_nao_ganha_data_de_consulta(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    resultado = _falar(_servico(memoria, _Modelo(_recomendar()), [_cafe()]), "Café?")
    assert resultado.consultado_em is None and resultado.mensagem_do_assistente.fontes_consultadas_em is None


def test_fonte_mapa_do_lugar_sobrevive_ao_recarregar_o_historico():
    from app.servicos.mensagem import _fontes

    mensagem = type("M", (), {"fontes": [{"titulo": "Café", "url": "https://www.google.com/maps/search/?api=1&query=Caf&query_place_id=ChIJ-abc_123456", "origem": "mapa_do_lugar"}]})()
    assert [f.origem for f in _fontes(mensagem)] == ["mapa_do_lugar"]


# --- B4: trava determinística ----------------------------------------------------------------------------------------------


def _tentar_incluir(hora="12:00:00", fim="13:00:00"):
    async def extra(executar):
        await executar(
            NOME_PROPOR,
            _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio=hora, hora_de_fim=fim, cidade="Rio de Janeiro", pais="Brasil")),
        )

    return extra


def _com_a_trava(monkeypatch, mensagem):
    memoria = _cenario(monkeypatch, _contexto())
    modelo = _Modelo(_recomendar(_tentar_incluir()))
    return _falar(_servico(memoria, modelo, [_cafe()]), mensagem), modelo


@pytest.mark.parametrize(
    "mensagem",
    ["Me indica um café perto do MASP.", "Tem algum café bom ali?", "Qual o horário desse café?", "Não inclua nada, só me diga um café."],
)
def test_sugestao_sem_pedido_de_inclusao_nao_vira_cartao(monkeypatch, mensagem):
    resultado, modelo = _com_a_trava(monkeypatch, mensagem)
    assert resultado.plano.pode_executar is False and resultado.plano.id_da_confirmacao is None
    assert resultado.intencao == "recomendacao" and resultado.lugares
    assert any("não pediu para incluí-lo" in json.dumps(obs, ensure_ascii=False) for obs in modelo.observacoes)


@pytest.mark.parametrize("mensagem", ["Coloca o café no dia 1 às 12h.", "Inclui esse café no almoço do dia 1", "Adiciona o primeiro no dia 1 ao meio-dia"])
def test_pedido_explicito_de_inclusao_vira_cartao(monkeypatch, mensagem):
    resultado, _modelo = _com_a_trava(monkeypatch, mensagem)
    assert resultado.plano.pode_executar is True and resultado.plano.exige_confirmacao is True
    assert resultado.intencao == "alteracao"


def test_sim_depois_da_oferta_registrada_pelo_servidor_vira_cartao_e_nao_sem_oferta(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    turnos = {"n": 0}

    async def roteiro(executar):
        turnos["n"] += 1
        if turnos["n"] == 1:
            await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro"))
            return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1")])
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="12:00:00", hora_de_fim="13:00:00", cidade="Rio de Janeiro", pais="Brasil")))
        return _saida("ok", "alteracao")

    servico = _servico(memoria, _Modelo(roteiro), [_cafe()])
    primeiro = _falar(servico, "Me indica um café.")
    assert primeiro.plano.pode_executar is False
    segundo = _falar(servico, "Pode ser")
    assert segundo.plano.pode_executar is True  # "pode" depois da oferta do servidor é aceite
    assert segundo.intencao == "alteracao"


def test_nao_obrigado_depois_da_oferta_nao_prepara_nada(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    turnos = {"n": 0}

    async def roteiro(executar):
        turnos["n"] += 1
        if turnos["n"] == 1:
            await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro"))
            return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1")])
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="r1", hora_de_inicio="12:00:00", hora_de_fim="13:00:00", cidade="Rio de Janeiro", pais="Brasil")))
        return _saida("Tudo bem.", "pergunta")

    servico = _servico(memoria, _Modelo(roteiro), [_cafe()])
    _falar(servico, "Me indica um café.")
    segundo = _falar(servico, "Não, obrigado.")
    assert segundo.plano.pode_executar is False


def test_a_trava_nao_barra_o_que_nao_inclui_lugar_pesquisado():
    from app.ia.composto.tipos import ItemDeOperacao

    voo = ItemDeOperacao(operacao="ajustar_saida", hora_de_saida="21:00")
    remover = ItemDeOperacao(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado")
    kw = dict(oferta_de_inclusao=False, por_clique=False, pergunta_pendente=False, hotel_escolhido=False, encaixe_automatico=False)
    assert deve_recusar([voo], "meu voo sai às 21h", **kw) is False
    assert deve_recusar([remover], "tira o mercado", **kw) is False
    incluir = ItemDeOperacao(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1")
    assert deve_recusar([incluir], "um café?", **kw) is True
    assert deve_recusar([incluir], "um café?", **{**kw, "por_clique": True}) is False  # clique estruturado
    assert deve_recusar([incluir], "dia 2", **{**kw, "pergunta_pendente": True}) is False
    assert deve_recusar([incluir], "um café?", **{**kw, "hotel_escolhido": True}) is False
    assert deve_recusar([incluir], "a opção 2 no dia 1 às 21h", **{**kw, "oferta_de_inclusao": True}) is False
    assert deve_recusar([incluir], "a opção 2 no dia 1 às 21h", **kw) is True  # sem oferta registrada, só "opção" não autoriza


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [("coloca o café no dia 2", True), ("troque pelo segundo", True), ("põe o primeiro", True), ("quero um café", False), ("não coloque nada", False), ("sem incluir", False)],
)
def test_verbo_explicito_de_inclusao(texto, esperado):
    assert pedido_explicito_de_inclusao(texto) is esperado


# --- perto_de -------------------------------------------------------------------------------------------------------------


def test_perto_de_usa_a_coordenada_de_uma_atividade_do_roteiro_sem_consulta_extra(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    vistos = []

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro", perto_de="Cristo Redentor"))
        return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1")])

    _falar(_servico(memoria, _Modelo(roteiro), [_cafe()], vistos), "Um café perto do Cristo Redentor?")
    assert len(vistos) == 1  # uma única busca paga
    assert vistos[0].latitude is not None and vistos[0].raio_metros == 1500


def test_perto_de_com_ref_de_lugar_ja_pesquisado(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    vistos = []

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="ponto_turistico", texto="Torre", cidade="Rio de Janeiro"))
        await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro", perto_de="b1"))
        return _saida("Separei uma opção.", "recomendacao", [LugarEscolhido(ref="b1")])

    _falar(_servico(memoria, _Modelo(roteiro), [_cafe()], vistos), "Um café perto da Torre?")
    assert len(vistos) == 2 and vistos[1].raio_metros == 1500 and vistos[1].latitude is not None


def test_perto_de_desconhecido_pede_para_pesquisar_o_nome_antes_sem_gastar_busca(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto())
    vistos = []

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisar(categoria="cafeteria", cidade="Rio de Janeiro", perto_de="Torre Inexistente"))
        return _saida("Qual torre?", "pergunta")

    modelo = _Modelo(roteiro)
    _falar(_servico(memoria, modelo, [_cafe()], vistos), "Um café perto da Torre Inexistente?")
    assert vistos == [] and "Pesquise o nome dele antes" in json.dumps(modelo.observacoes[0], ensure_ascii=False)


def test_argumento_perto_de_e_opcional_e_a_ferramenta_o_exige_nulo_no_esquema_estrito():
    from app.ia.ferramentas import FERRAMENTAS

    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    assert "perto_de" in ferramenta["parameters"]["required"] and "perto_de" in ferramenta["parameters"]["properties"]
    assert ArgumentosDePesquisa(categoria="cafeteria").perto_de is None


# --- B3: obrigatório no assistente ---------------------------------------------------------------------------------------


def _contexto_com_ponto_obrigatorio():
    contexto = _contexto()
    cristo = next(p for d in contexto.proposta.dias for p in d.paradas if p.nome_da_parada == "Cristo Redentor")
    ponto = PontoDoContexto(ordem=1, nome="Cristo Redentor", place_id="ChIJ-cristo-0001", texto=None, local=None, cidade="Rio de Janeiro", pais="Brasil", lugar=cristo.lugar)
    destino = contexto.destinos[0].model_copy(update={"pontos": [ponto]})
    return contexto.model_copy(update={"destinos": [destino]})


def test_remover_ponto_obrigatorio_vira_pergunta_com_motivo_e_so_a_confirmacao_gera_o_cartao(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_com_ponto_obrigatorio())

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Cristo Redentor")))
        return _saida("ok", "alteracao")

    servico = _servico(memoria, _Modelo(roteiro), [])
    primeiro = _falar(servico, "Tira o Cristo Redentor do dia 1.")
    assert primeiro.plano.pode_executar is False and primeiro.plano.codigo == "ponto_obrigatorio"
    assert "foi escolhido por você" in primeiro.plano.pergunta and "deixa de ser uma prioridade" in primeiro.plano.pergunta
    assert primeiro.plano.opcoes == ["Remover mesmo assim", "Manter como está"]
    # "Remover mesmo assim" (clique): o servidor repete o pedido com o consentimento explícito e sai o cartão
    clique = AcaoEscolherOpcao(tipo="escolher_opcao", id_da_pergunta=primeiro.plano.id_da_pergunta, indice=0, rotulo="Remover mesmo assim")
    segundo = asyncio.run(servico.conversar(_CONTA, _VIAGEM, None, clique))
    assert segundo.plano.pode_executar is True and segundo.plano.exige_confirmacao is True


def test_manter_como_esta_nao_altera_nada(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_com_ponto_obrigatorio())

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Cristo Redentor")))
        return _saida("ok", "alteracao")

    servico = _servico(memoria, _Modelo(roteiro), [])
    primeiro = _falar(servico, "Tira o Cristo Redentor do dia 1.")
    clique = AcaoEscolherOpcao(tipo="escolher_opcao", id_da_pergunta=primeiro.plano.id_da_pergunta, indice=1, rotulo="Manter como está")
    segundo = asyncio.run(servico.conversar(_CONTA, _VIAGEM, None, clique))
    assert segundo.plano.pode_executar is False
    assert "Tudo bem" in segundo.mensagem_do_assistente.texto_da_mensagem


def test_remover_parada_que_nao_e_obrigatoria_segue_o_fluxo_normal(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_com_ponto_obrigatorio())

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Jantar na Lapa")))
        return _saida("ok", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro), []), "Tira o Jantar na Lapa do dia 1.")
    assert resultado.plano.pode_executar is True
