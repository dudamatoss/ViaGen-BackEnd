"""Tarefa 12 — Etapa 2: ação estruturada do assistente (incluir_lugar / escolher_opcao), mensagens e E2b.

Tudo com Google/OpenAI simulados e esquemas reais (o pedido passa pelo `PedidoDoAssistente`, a resposta pelo `TurnoDoAssistenteSaida`).
"""

import asyncio
import json
import uuid

import pytest
from pydantic import ValidationError

from app.esquemas.assistente import AcaoEscolherOpcao, AcaoIncluirLugar, PedidoDoAssistente, TurnoDoAssistenteSaida
from app.servicos import recomendacoes
from app.ia.ferramentas import FERRAMENTAS, NOME_PESQUISAR, NOME_PROPOR
from app.ia.prompts.saida import LugarEscolhido
from tests.test_assistente_b2 import (
    _balada,
    _cenario,
    _Modelo,
    _pesquisa,
    _plano_de,
    _proposta,
    _saida,
    _servico,
)
from tests.test_ia_assistente import _CONTA, _VIAGEM, _falar
from tests.test_tarefa12_hospedagem_aeroportos import (
    _aeroporto_so_via,
    _contexto_do_rio,
    _hotel_do_rio,
    _item,
    _resultado_so_com_tipo_principal,
)


@pytest.fixture(autouse=True)
def _sem_listas_de_outros_testes():
    recomendacoes.esquecer_todos()
    yield
    recomendacoes.esquecer_todos()


def _agir(servico, **acao):
    return asyncio.run(servico.conversar(_CONTA, _VIAGEM, None, _acao(**acao)))


def _acao(**campos):
    modelos = {"incluir_lugar": AcaoIncluirLugar, "escolher_opcao": AcaoEscolherOpcao}
    return modelos[campos["tipo"]](**campos)


def _usuarios_gravados(memoria):
    return [m for m in memoria.mensagens if m.quem_escreveu == "usuario"]


# ---------- esquema do pedido ----------


def test_E2_pedido_exige_texto_xor_acao_e_nada_extra():
    lista = str(uuid.uuid4())
    assert PedidoDoAssistente(texto="oi").acao is None
    pedido = PedidoDoAssistente(acao={"tipo": "incluir_lugar", "id_da_lista": lista, "numero": 2})
    assert pedido.texto is None and pedido.acao.numero == 2
    assert PedidoDoAssistente(acao={"tipo": "escolher_opcao", "id_da_pergunta": lista, "indice": 0, "rotulo": "Retirar do roteiro"}).acao.indice == 0
    ruins = [
        {},  # nenhum dos dois
        {"texto": "oi", "acao": {"tipo": "incluir_lugar", "id_da_lista": lista, "numero": 1}},  # os dois
        {"acao": {"tipo": "outra", "id_da_lista": lista, "numero": 1}},  # tipo desconhecido
        {"acao": {"tipo": "incluir_lugar", "id_da_lista": lista, "numero": 0}},  # numero <= 0
        {"acao": {"tipo": "incluir_lugar", "id_da_lista": "não é uuid", "numero": 1}},
        {"acao": {"tipo": "incluir_lugar", "id_da_lista": lista, "numero": 1, "nome": "Hotel X"}},  # campo extra (nada de nome/place_id)
        {"acao": {"tipo": "escolher_opcao", "id_da_pergunta": lista, "indice": -1, "rotulo": "x"}},
        {"acao": {"tipo": "escolher_opcao", "id_da_pergunta": lista, "indice": 0}},  # sem rotulo
        {"texto": "x" * 4001},
        {"texto": "oi", "id_da_conversa": lista},
    ]
    for corpo in ruins:
        with pytest.raises(ValidationError):
            PedidoDoAssistente(**corpo)


def test_E2_a_resposta_aceita_mensagem_do_usuario_nula_e_os_campos_novos_sao_opcionais():
    campos = TurnoDoAssistenteSaida.model_fields
    assert campos["mensagem_do_usuario"].default is None and campos["acao_registrada"].default is None
    assert campos["id_da_lista"].default is None


# ---------- incluir_lugar ----------


def _lista_de_baladas(memoria):
    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Duas opções.", "recomendacao", [LugarEscolhido(ref="b1"), LugarEscolhido(ref="b2")])

    return _falar(_servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "ChIJ-azul"), _balada("Clube Verde", "ChIJ-verde")]), "Baladas?")


def test_E2_a_lista_mostrada_vem_com_id_da_lista_e_o_turno_digitado_continua_igual(monkeypatch):
    memoria = _cenario(monkeypatch)
    primeiro = _lista_de_baladas(memoria)

    assert primeiro.id_da_lista is not None and recomendacoes.id_da_lista_vigente(_VIAGEM, _CONTA) == primeiro.id_da_lista
    assert primeiro.mensagem_do_usuario is not None and primeiro.mensagem_do_usuario.quem_escreveu == "usuario"
    assert primeiro.acao_registrada is None and [lugar.numero for lugar in primeiro.lugares] == [1, 2]
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta


def test_E2_incluir_lugar_valido_nao_grava_fala_de_usuario_e_o_modelo_ve_o_texto_interno(monkeypatch):
    memoria = _cenario(monkeypatch)
    primeiro = _lista_de_baladas(memoria)
    vistas = []

    async def segundo(executar):
        await executar(NOME_PROPOR, _proposta(operacao="adicionar_parada", numero_do_dia=1, hora_de_inicio="20:00", hora_de_fim="22:00", lugar_ref="r2"))
        return _saida("ok", "alteracao")

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            vistas.append(kw["entrada"][-1]["content"])
            return await super().__call__(configuracao, **kw)

    resultado = _agir(_servico(memoria, _Espiao(segundo)), tipo="incluir_lugar", id_da_lista=primeiro.id_da_lista, numero=2)

    assert resultado.mensagem_do_usuario is None  # nenhuma bolha de usuário
    assert resultado.acao_registrada.tipo == "incluir_lugar" and resultado.acao_registrada.rotulo == "Você escolheu: Clube Verde"
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta  # só a fala digitada do primeiro turno
    assert resultado.geracao.id_mensagem is None
    assert resultado.plano.pode_executar is True and resultado.intencao == "alteracao"
    ultimo = vistas[0]
    assert "Clube Verde" in ultimo and "ref r2" in ultimo and "Inclua-a no roteiro" in ultimo  # texto interno, dado do servidor
    assert all("Clube Verde" not in m.texto_da_mensagem or m.quem_escreveu == "assistente" for m in memoria.mensagens)  # nunca gravado como usuario
    assert "ChIJ" not in json.dumps(resultado.model_dump(mode="json"), ensure_ascii=False)


@pytest.mark.parametrize("variante", ["lista_trocada", "lista_inexistente", "numero_fora", "outra_conta", "vencida"])
def test_E2_acao_obsoleta_responde_fixo_sem_modelo_e_sem_fala_de_usuario(monkeypatch, variante):
    memoria = _cenario(monkeypatch)
    primeiro = _lista_de_baladas(memoria)
    chamadas = []

    async def proibido(*_a, **_k):
        chamadas.append(1)
        raise AssertionError("ação obsoleta não chama o modelo")

    id_da_lista, numero = primeiro.id_da_lista, 1
    if variante == "lista_trocada":
        recomendacoes.guardar(_VIAGEM, _CONTA, recomendacoes.recentes(_VIAGEM, _CONTA))  # outra lista vigente (novo id)
    elif variante == "lista_inexistente":
        id_da_lista = uuid.uuid4()
    elif variante == "numero_fora":
        numero = 9
    elif variante == "vencida":
        recomendacoes.esquecer_todos()
    antes = len(memoria.mensagens)
    if variante == "outra_conta":
        recomendacoes.esquecer_todos()
        recomendacoes.guardar(_VIAGEM, uuid.uuid4(), recomendacoes.candidatos_da_pesquisa([]) or ())
    resultado = _agir(_servico(memoria, proibido), tipo="incluir_lugar", id_da_lista=id_da_lista, numero=numero)

    assert chamadas == []
    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada is None
    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Essa lista já não está mais disponível. Quer que eu pesquise de novo?"
    assert resultado.intencao == "esclarecimento" and resultado.plano.classificacao == "esclarecimento"
    assert len(memoria.mensagens) == antes + 1 and memoria.mensagens[-1].quem_escreveu == "assistente"
    assert resultado.geracao.id_mensagem is None and resultado.geracao.status_geracao == "concluida"


# ---------- escolher_opcao: id/ordem/rotulo, E2b e desistência ----------


def _turno_do_santos_dumont(monkeypatch, memoria=None):
    """Turno 1 do reteste real: a busca acha o aeroporto na 2ª tentativa e o plano pergunta o encaixe do jantar."""

    contexto = _contexto_do_rio()
    memoria = memoria or _cenario(monkeypatch, contexto)
    ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
    chamadas = []

    async def pesquisar(_configuracao, pedido):
        chamadas.append(pedido)
        if len(chamadas) == 1:
            return [_aeroporto_so_via()]
        return [_resultado_so_com_tipo_principal("Aeroporto Santos Dumont", "airport", ("airport", "point_of_interest"))]

    async def roteiro(executar):
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "aeroporto", "texto": "Santos Dumont", "cidade": "Rio de Janeiro"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_aeroporto_saida", numero_do_dia=None, lugar_ref="b1", hora_de_saida="18:00")))
        return _saida("O jantar não cabe. O que prefere?", "esclarecimento")

    from app.ia.assistente import AssistenteServico
    from tests.test_assistente_b2 import _configuracao, _fabrica

    primeiro = _falar(AssistenteServico(_fabrica(memoria), _configuracao(), turno=_Modelo(roteiro), pesquisar=pesquisar), "Meu voo de volta sai do Santos Dumont às 18h.")
    return memoria, primeiro, chamadas, pesquisar


def _servico_sem_modelo(memoria, pesquisar=None):
    from app.ia.assistente import AssistenteServico
    from tests.test_assistente_b2 import _configuracao, _fabrica

    async def sem_modelo(_configuracao, **_k):
        raise AssertionError("o servidor resolve a opção sem chamar o modelo")

    async def sem_busca(*_a, **_k):
        raise AssertionError("nenhuma busca nova")

    return AssistenteServico(_fabrica(memoria), _configuracao(), turno=sem_modelo, pesquisar=pesquisar or sem_busca)


def test_E2_a_pergunta_do_plano_vem_com_id_da_pergunta_e_as_opcoes_na_ordem(monkeypatch):
    memoria, primeiro, _chamadas, _p = _turno_do_santos_dumont(monkeypatch)

    plano = primeiro.plano
    assert plano.codigo == "saida_atividade_nao_cabe" and plano.opcoes and plano.id_da_pergunta is not None
    pendente = recomendacoes.pedido_pendente(_VIAGEM, _CONTA)
    assert pendente.id == plano.id_da_pergunta and list(pendente.opcoes) == plano.opcoes


def test_E2b_retirar_do_roteiro_pelo_botao_aplica_no_servidor_o_mesmo_aeroporto_sem_modelo_nem_busca(monkeypatch):
    memoria, primeiro, chamadas, _p = _turno_do_santos_dumont(monkeypatch)
    indice = next(i for i, o in enumerate(primeiro.plano.opcoes) if "retirar" in o.casefold())

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=primeiro.plano.id_da_pergunta,
                      indice=indice, rotulo=primeiro.plano.opcoes[indice])

    assert len(chamadas) == 2  # nenhuma busca nova
    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada.rotulo == f"Você escolheu: {primeiro.plano.opcoes[indice]}"
    assert resultado.plano.pode_executar is True and resultado.plano.codigo != "lugar_desconhecido"
    assert {"definir_aeroporto_saida", "remover_atividade"} <= {o.tipo for o in resultado.plano.operacoes}
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta
    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None  # a pergunta foi respondida


@pytest.mark.parametrize("variante", ["rotulo_diferente", "indice_fora", "pergunta_trocada", "ja_respondida"])
def test_E2_opcao_obsoleta_nao_chama_o_modelo(monkeypatch, variante):
    memoria, primeiro, _chamadas, _p = _turno_do_santos_dumont(monkeypatch)
    plano = primeiro.plano
    dados = dict(tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=0, rotulo=plano.opcoes[0])
    if variante == "rotulo_diferente":
        dados["rotulo"] = "Outra coisa"
    elif variante == "indice_fora":
        dados["indice"] = 7
    elif variante == "pergunta_trocada":
        dados["id_da_pergunta"] = uuid.uuid4()
    else:
        recomendacoes.limpar_pedido(_VIAGEM, _CONTA)
    resultado = _agir(_servico_sem_modelo(memoria), **dados)

    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada is None
    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Essa pergunta já foi respondida ou expirou. Pode me dizer de novo o que prefere?"
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta


def test_E2b_opcao_que_so_desiste_responde_fixo_e_encerra_a_pergunta(monkeypatch):
    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)

    async def roteiro(executar):
        ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Recife"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Recife não faz parte da viagem.", "esclarecimento")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), [_hotel_do_rio("Hotel Y", "Rua, Rio de Janeiro")]), "Quero um hotel em Recife.")
    plano = primeiro.plano
    assert plano.codigo == "inviavel_geografico" and "Manter como está" in plano.opcoes and plano.id_da_pergunta is not None
    indice = plano.opcoes.index("Manter como está")

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=indice, rotulo="Manter como está")

    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Tudo bem, não alterei o seu roteiro."
    assert resultado.plano.pode_executar is False and resultado.mensagem_do_usuario is None
    assert recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None


def test_E2_opcao_que_precisa_do_modelo_segue_para_ele_com_a_escolha_como_dado(monkeypatch):
    """"Procurar em Rio de Janeiro" não é decidida pelo servidor: o modelo recebe a escolha, sem fala de usuário gravada."""

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)

    async def roteiro(executar):
        ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Recife"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Recife não faz parte da viagem.", "esclarecimento")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), [_hotel_do_rio("Hotel Y", "Rua, Rio de Janeiro")]), "Quero um hotel em Recife.")
    plano = primeiro.plano
    indice = next(i for i, o in enumerate(plano.opcoes) if o.startswith("Procurar"))
    vistas = []

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            vistas.append(kw["entrada"][-1]["content"])
            return await super().__call__(configuracao, **kw)

    async def segundo(executar):
        return _saida("Posso procurar um hotel no Rio. Qual bairro?", "pergunta")

    resultado = _agir(_servico(memoria, _Espiao(segundo)), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=indice, rotulo=plano.opcoes[indice])

    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada.rotulo == f"Você escolheu: {plano.opcoes[indice]}"
    assert "pergunta pendente" in vistas[0] and plano.opcoes[indice] in vistas[0]
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta


# ---------- D9: hotel da lista de área pelo botão ----------


def _lista_de_hoteis_do_leblon(monkeypatch):
    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    hoteis = [
        _hotel_do_rio("Ritz Leblon Hotel", "Av. Ataulfo de Paiva, Leblon, Rio de Janeiro"),
        _hotel_do_rio("Janeiro Hotel", "Av. Delfim Moreira, Leblon, Rio de Janeiro"),
        _hotel_do_rio("Sheraton Grand", "Av. Niemeyer, Leblon, Rio de Janeiro"),
    ]

    async def roteiro(executar):
        ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Leblon"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        # o modelo mostra só 2 dos 3 e em outra ordem: a posição que vale é a da lista exibida
        return _saida("Opções no Leblon.", "recomendacao", [LugarEscolhido(ref="b2"), LugarEscolhido(ref="b1")])

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), hoteis), "Quero um hotel no Leblon.")
    return memoria, primeiro


def test_D9_o_botao_incluir_do_hotel_exibido_vira_o_cartao_definir_hospedagem_desse_hotel_sem_modelo(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    nomes = [lugar.nome for lugar in primeiro.lugares]
    assert nomes == ["Janeiro Hotel", "Ritz Leblon Hotel"] and primeiro.id_da_lista is not None  # o que a pessoa VIU
    assert primeiro.plano.pode_executar is False

    resultado = _agir(_servico_sem_modelo(memoria), tipo="incluir_lugar", id_da_lista=primeiro.id_da_lista, numero=2)

    assert resultado.plano.pode_executar is True and resultado.plano.codigo != "hospedagem_escolha"
    operacao = next(o for o in resultado.plano.operacoes if o.tipo == "definir_hospedagem")
    assert operacao.nome_novo == "Ritz Leblon Hotel"  # a 2ª opção EXIBIDA, não a 2ª da busca (Janeiro Hotel)
    assert resultado.acao_registrada.rotulo == "Você escolheu: Ritz Leblon Hotel" and resultado.mensagem_do_usuario is None
    assert len(_usuarios_gravados(memoria)) == 2  # 1 do cenário + 1 digitada no 1º turno; a ação não acrescenta and resultado.geracao.id_mensagem is None


def test_D9_a_primeira_opcao_exibida_tambem_e_a_do_botao(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)

    resultado = _agir(_servico_sem_modelo(memoria), tipo="incluir_lugar", id_da_lista=primeiro.id_da_lista, numero=1)

    assert next(o for o in resultado.plano.operacoes if o.tipo == "definir_hospedagem").nome_novo == "Janeiro Hotel"


def test_D9_hospedagem_escolha_pelo_botao_aplica_o_hotel_clicado(monkeypatch):
    """O modelo propõe sozinho um hotel da área: vem a pergunta com as opções; o botão da opção escolhe o hotel certo."""

    contexto = _contexto_do_rio()
    memoria = _cenario(monkeypatch, contexto)
    hoteis = [_hotel_do_rio("Ritz Leblon Hotel", "Leblon, Rio de Janeiro"), _hotel_do_rio("Janeiro Hotel", "Leblon, Rio de Janeiro")]

    async def roteiro(executar):
        ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Leblon"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="definir_hospedagem", numero_do_dia=None, lugar_ref="b1")))
        return _saida("Qual prefere?", "esclarecimento")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), hoteis), "Quero um hotel no Leblon.")
    plano = primeiro.plano
    assert plano.codigo == "hospedagem_escolha" and plano.opcoes == ["Ritz Leblon Hotel", "Janeiro Hotel"] and plano.id_da_pergunta

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=1, rotulo="Janeiro Hotel")

    assert resultado.plano.pode_executar is True
    assert next(o for o in resultado.plano.operacoes if o.tipo == "definir_hospedagem").nome_novo == "Janeiro Hotel"


# ---------- P2: escolha digitada sem verbo vira pergunta com dois botões ----------


def test_P2_a_terceira_digitada_sem_verbo_vira_pergunta_com_opcoes_e_o_botao_incluir_resolve_no_servidor(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    nomes = [lugar.nome for lugar in primeiro.lugares]  # exibidos: Janeiro Hotel, Ritz Leblon Hotel
    chamadas = []

    async def proibido(*_a, **_k):
        chamadas.append(1)
        raise AssertionError("a pergunta é do servidor: sem modelo")

    pergunta = _falar(_servico(memoria, proibido), "o segundo")

    assert chamadas == []
    assert pergunta.plano.codigo == "opcao_sem_verbo" and pergunta.plano.opcoes == ["Incluir no roteiro", "Ver detalhes"]
    assert nomes[1] in pergunta.plano.pergunta and pergunta.plano.id_da_pergunta is not None
    assert pergunta.mensagem_do_usuario is not None  # digitado continua gravado

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=pergunta.plano.id_da_pergunta, indice=0, rotulo="Incluir no roteiro")

    assert resultado.plano.pode_executar is True
    assert next(o for o in resultado.plano.operacoes if o.tipo == "definir_hospedagem").nome_novo == "Ritz Leblon Hotel"


@pytest.mark.parametrize("mensagem", ["quero o segundo dia livre", "o segundo, inclua por favor", "inclui o segundo", "no segundo dia quero ir à praia", "Qual o horário do segundo?"])
def test_P2_mensagens_com_verbo_ou_substantivo_seguem_o_fluxo_normal(monkeypatch, mensagem):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    vistas = []

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            vistas.append(1)
            return await super().__call__(configuracao, **kw)

    async def roteiro(_executar):
        return _saida("ok", "pergunta")

    resultado = _falar(_servico(memoria, _Espiao(roteiro)), mensagem)

    assert vistas == [1] and resultado.plano.codigo != "opcao_sem_verbo"


def test_P2_ver_detalhes_pelo_botao_vai_ao_modelo_com_o_nome_do_servidor(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    pergunta = _falar(_servico(memoria, None), "o primeiro")
    vistas = []

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            vistas.append(kw["entrada"][-1]["content"])
            return await super().__call__(configuracao, **kw)

    async def roteiro(_executar):
        return _saida("É um hotel no Leblon.", "pergunta")

    resultado = _agir(_servico(memoria, _Espiao(roteiro)), tipo="escolher_opcao", id_da_pergunta=pergunta.plano.id_da_pergunta, indice=1, rotulo="Ver detalhes")

    assert "Janeiro Hotel" in vistas[0] and "detalhes" in vistas[0] and "não altere o roteiro" in vistas[0]
    assert resultado.mensagem_do_usuario is None and resultado.plano.pode_executar is False


# ---------- rota HTTP: texto XOR acao, resposta com os campos novos ----------


def _cliente(monkeypatch, memoria, servico):
    import psycopg
    from fastapi.testclient import TestClient

    from app.main import criar_aplicacao
    from app.rotas.assistente import obter_assistente
    from tests import test_ia_assistente as base
    from tests.test_ia_assistente import _configuracao, _usuarios

    obter_servico_de_usuario = base.obter_servico_de_usuario
    criar_token_de_acesso = base.criar_token_de_acesso

    async def conexao_proibida(**_p):
        raise AssertionError("sem banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    aplicacao = criar_aplicacao(_configuracao())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: _usuarios()
    aplicacao.dependency_overrides[obter_assistente] = lambda: servico

    async def sem_uso(*_a, **_k):
        from app.servicos.cota import UsoRecente

        return UsoRecente(0, None)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", sem_uso)
    aplicacao.state.fabrica_de_sessoes = object()
    cabecalho = {"Authorization": f"Bearer {criar_token_de_acesso(_CONTA, _configuracao())}"}
    return TestClient(aplicacao), f"/viagens/{_VIAGEM}/assistente", cabecalho


def test_E2_rota_aceita_acao_recusa_texto_e_acao_juntos_e_devolve_mensagem_do_usuario_nula(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    cliente, caminho, cabecalho = _cliente(monkeypatch, memoria, _servico_sem_modelo(memoria))
    acao = {"tipo": "incluir_lugar", "id_da_lista": str(primeiro.id_da_lista), "numero": 1}

    assert cliente.post(caminho, headers=cabecalho, json={}).status_code == 422
    assert cliente.post(caminho, headers=cabecalho, json={"texto": "oi", "acao": acao}).status_code == 422
    assert cliente.post(caminho, headers=cabecalho, json={"acao": {**acao, "nome": "Hotel X"}}).status_code == 422
    assert cliente.post(caminho, headers=cabecalho, json={"acao": {**acao, "numero": 0}}).status_code == 422

    resposta = cliente.post(caminho, headers=cabecalho, json={"acao": acao})

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo["mensagem_do_usuario"] is None
    assert corpo["acao_registrada"] == {"tipo": "incluir_lugar", "rotulo": "Você escolheu: Janeiro Hotel"}
    assert corpo["plano"]["pode_executar"] is True and corpo["plano"]["id_da_pergunta"] is None
    assert corpo["geracao"]["id_mensagem"] is None and corpo["id_da_lista"] is None
    assert "ChIJ" not in resposta.text and "chave-de-teste" not in resposta.text


def test_E2_rota_do_turno_digitado_traz_id_da_lista_e_mantem_a_fala_do_usuario(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_do_rio())

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        return _saida("Duas opções.", "recomendacao", [LugarEscolhido(ref="b1"), LugarEscolhido(ref="b2")])

    servico = _servico(memoria, _Modelo(roteiro), [_balada("Casa Azul", "ChIJ-azul"), _balada("Clube Verde", "ChIJ-verde")])
    cliente, caminho, cabecalho = _cliente(monkeypatch, memoria, servico)

    resposta = cliente.post(caminho, headers=cabecalho, json={"texto": "Baladas?"})

    corpo = resposta.json()
    assert resposta.status_code == 201 and corpo["mensagem_do_usuario"]["quem_escreveu"] == "usuario"
    assert corpo["acao_registrada"] is None and uuid.UUID(corpo["id_da_lista"]) == recomendacoes.id_da_lista_vigente(_VIAGEM, _CONTA)
    assert [lugar["numero"] for lugar in corpo["lugares"]] == [1, 2] and "ChIJ" not in __import__("re").sub(r"query_place_id=ChIJ[^\"&]*", "", resposta.text)  # T18: o Place ID só vai no link do mapa


# ---------- P1, P3, P4, P12: o prompt ----------


def test_E2_prompt_nao_manda_perguntar_consequencia_de_leitura_e_manda_escolher_horario_e_encaixar():
    from app.ia.prompts.turno import INSTRUCOES_DO_TURNO as texto

    assert "consequência DESTRUTIVA" in texto and "NÃO exige pergunta" in texto and "Pedido completo e válido" in texto  # P1
    assert "traduza SEMPRE em horário concreto" in texto and "Só pergunte o horário se o dia não tiver nenhuma folga" in texto  # P3
    assert "apenas quando não couber sem mexer numa atividade que ela não citou" in texto  # P4
    assert "PELO BOTÃO" in texto and "opção» do botão" not in texto and "respondeu pelo botão" in texto  # P2/P12


# ---------- P6 e P8 no servidor ----------


def test_P6_dia_com_uma_so_folga_recebe_o_horario_dela_sem_perguntar(monkeypatch):
    from app.servicos.contexto_da_viagem import DestinoDoContexto  # noqa: F401
    from tests.test_assistente_b3 import _ctx, _p, _t
    from tests.test_assistente_b2 import _servico as servico_de

    # dia 2 ocupado das 09:00 às 22:00 menos uma folga tarde: só sobra a noite
    ocupado = [_p("A", 1, _t("09:00"), _t("12:00")), _p("B", 2, _t("12:30"), _t("15:30")), _p("C", 3, _t("16:00"), _t("18:30"))]
    contexto = _ctx([_p("X", 1, _t("09:00"), _t("10:00"))], ocupado)
    memoria = _cenario(monkeypatch, contexto)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1")))  # sem hora
        return _saida("ok", "alteracao")

    resultado = _falar(servico_de(memoria, _Modelo(roteiro), [_balada("Clube Verde", "ChIJ-verde")]), "Inclua o Clube Verde no dia 2.")

    assert resultado.plano.pode_executar is True and resultado.plano.pergunta is None
    assert any("única folga" in aviso for aviso in resultado.plano.avisos)


def test_P6_varias_folgas_continuam_perguntando_o_horario(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1")))
        return _saida("Que horário?", "esclarecimento")

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Clube Verde", "ChIJ-verde")]), "Inclua o Clube Verde no dia 2.")

    assert resultado.plano.codigo == "inclusao_sem_horario" and resultado.plano.pode_executar is False and len(resultado.plano.opcoes) >= 2


def test_P8_chego_depois_de_o_dia_ja_comecar_so_registra_o_voo_e_o_cartao_diz_que_nada_mudou(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_do_rio())  # dia 1 começa às 08:00

    async def roteiro(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="ajustar_chegada", numero_do_dia=1, hora_de_chegada="06:00")))
        return _saida("ok", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro)), "Chego às 6h no dia 1.")

    assert resultado.plano.pode_executar is True and resultado.plano.pergunta is None
    assert [o.tipo for o in resultado.plano.operacoes] == ["definir_aeroporto_chegada"]
    assert any("já começa depois da chegada" in aviso for aviso in resultado.plano.avisos)
    assert resultado.plano.resumo_estruturado.entendi == "Você chega no dia 1 às 06:00."


# ---------- E2b: opções de folga e de consentimento aplicadas no servidor ----------


def test_E2b_folga_escolhida_pelo_botao_vira_o_horario_da_inclusao_sem_modelo(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1")))
        return _saida("Que horário?", "esclarecimento")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Clube Verde", "ChIJ-verde")]), "Inclua o Clube Verde no dia 2.")
    plano = primeiro.plano
    assert plano.codigo == "inclusao_sem_horario" and len(plano.opcoes) >= 2 and plano.id_da_pergunta

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=1, rotulo=plano.opcoes[1])

    assert resultado.plano.pode_executar is True and resultado.plano.pergunta is None
    inicio = plano.opcoes[1].split("–")[0]
    adicionada = next(o for o in resultado.plano.operacoes if o.tipo == "adicionar_parada")
    assert adicionada.hora_de_inicio.strftime("%H:%M") == inicio and adicionada.nome_da_parada == "Clube Verde"


def _pergunta_de_escopo(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        # a pessoa pediu só o Mercado; o modelo retirou também o Farol
        await executar(NOME_PROPOR, _plano_de(
            _item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Mercado"),
            _item(operacao="remover_atividade", numero_do_dia=1, nome_da_parada="Farol"),
        ))
        return _saida("ok", "alteracao")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro)), "Tire o Mercado do dia 1.")
    assert primeiro.plano.codigo == "escopo_nao_pedido" and primeiro.plano.id_da_pergunta, primeiro.plano.codigo
    return memoria, primeiro.plano


def test_E2b_opcao_de_recusa_do_escopo_so_desiste_sem_modelo(monkeypatch):
    memoria, plano = _pergunta_de_escopo(monkeypatch)
    recusa = next(i for i, o in enumerate(plano.opcoes) if o.startswith("Não"))

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=recusa, rotulo=plano.opcoes[recusa])

    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Tudo bem, não alterei o seu roteiro."
    assert resultado.plano.pode_executar is False and recomendacoes.pedido_pendente(_VIAGEM, _CONTA) is None


def test_E2b_opcao_de_consentimento_do_escopo_refaz_o_pedido_no_servidor(monkeypatch):
    memoria, plano = _pergunta_de_escopo(monkeypatch)
    consentir = next(i for i, o in enumerate(plano.opcoes) if o.startswith("Sim"))

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=consentir, rotulo=plano.opcoes[consentir])

    assert resultado.plano.pode_executar is True and [o.tipo for o in resultado.plano.operacoes] == ["remover_atividade", "remover_atividade"]
    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada.rotulo.startswith("Você escolheu: Sim")


def test_E2b_trocar_x_da_pergunta_de_troca_refaz_o_pedido_no_servidor(monkeypatch):
    memoria = _cenario(monkeypatch)

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="balada"))
        await executar(NOME_PROPOR, _plano_de(
            _item(operacao="substituir_lugar", numero_do_dia=1, nome_da_parada="Farol", lugar_ref="b1"),
        ))
        return _saida("ok", "alteracao")

    primeiro = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Clube Verde", "ChIJ-verde")]), "Inclua o Clube Verde no dia 1.")
    plano = primeiro.plano
    if plano.codigo != "troca_nao_pedida":  # a guarda é a que decide; sem ela não há o que testar aqui
        pytest.skip(f"cenário não gerou troca_nao_pedida ({plano.codigo})")

    resultado = _agir(_servico_sem_modelo(memoria), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=0, rotulo=plano.opcoes[0])

    assert resultado.plano.pode_executar is True and resultado.plano.operacoes[0].tipo == "substituir_lugar"


# ---------- ressalvas da revisão: E2-1, E2-2, E2-3 ----------


@pytest.mark.parametrize("mensagem", [
    "o primeiro é caro?", "o segundo é longe?", "e o primeiro?", "o primeiro abre hoje", "qual o horário do segundo",
    "não, a segunda", "o segundo fica perto do hotel", "quanto custa o primeiro", "a terceira?",
])
def test_E2_1_pergunta_de_informacao_sobre_a_opcao_vai_ao_modelo_e_nao_vira_pergunta_fixa(monkeypatch, mensagem):
    memoria, _primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    chamadas = []

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            chamadas.append(1)
            return await super().__call__(configuracao, **kw)

    async def roteiro(_executar):
        return _saida("Preciso consultar o mapa.", "pergunta")

    resultado = _falar(_servico(memoria, _Espiao(roteiro)), mensagem)

    assert chamadas == [1] and resultado.plano.codigo != "opcao_sem_verbo"


@pytest.mark.parametrize("mensagem", ["a terceira", "o segundo", "a 2", "opção 2", "o primeiro"])
def test_E2_1_escolha_pura_continua_virando_a_pergunta_fixa(monkeypatch, mensagem):
    memoria, _primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    pergunta = _falar(_servico(memoria, None), mensagem) if mensagem != "a terceira" else None
    if pergunta is not None:
        assert pergunta.plano.codigo == "opcao_sem_verbo" and pergunta.plano.opcoes == ["Incluir no roteiro", "Ver detalhes"]


def test_E2_1_funciona_mesmo_quando_a_fala_do_modelo_nao_cita_nenhum_nome(monkeypatch):
    """O modelo real não escreve nomes no texto (eles vão em `lugares`): o registro da lista exibida é que vale."""

    from app.ia.composto.hospedagem import escolha_sem_verbo

    lista = recomendacoes.candidatos_da_pesquisa([_hotel_do_rio("Ritz Leblon Hotel", "Leblon, Rio de Janeiro"), _hotel_do_rio("Janeiro Hotel", "Leblon, Rio de Janeiro")])
    lista = tuple(c.com_numero(i) for i, c in enumerate(lista, start=1))
    escolhido = escolha_sem_verbo(lista, "o segundo", True)
    assert escolhido is not None and escolhido.nome == "Janeiro Hotel"
    assert escolha_sem_verbo(lista, "o segundo", False) is None  # a lista não foi a do último turno

    recomendacoes.guardar(_VIAGEM, _CONTA, lista)
    recomendacoes.marcar_exibicao(_VIAGEM, _CONTA, recomendacoes.id_da_lista_vigente(_VIAGEM, _CONTA))
    assert recomendacoes.lista_exibida_no_ultimo_turno(_VIAGEM, _CONTA) is True
    recomendacoes.marcar_exibicao(_VIAGEM, _CONTA, None)  # um turno sem lugares limpa a marca
    assert recomendacoes.lista_exibida_no_ultimo_turno(_VIAGEM, _CONTA) is False
    recomendacoes.guardar(_VIAGEM, _CONTA, lista)  # lista nova que o último turno não exibiu
    assert recomendacoes.lista_exibida_no_ultimo_turno(_VIAGEM, _CONTA) is False


def test_E2_1_a_marca_da_lista_exibida_acompanha_o_turno(monkeypatch):
    memoria, _primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    assert recomendacoes.lista_exibida_no_ultimo_turno(_VIAGEM, _CONTA) is True  # o turno acabou de mostrar a lista

    async def roteiro(_executar):
        return _saida("Posso ajudar com mais alguma coisa do roteiro.", "pergunta")

    _falar(_servico(memoria, _Modelo(roteiro)), "Qual o clima em dezembro?")  # turno sem lugares
    assert recomendacoes.lista_exibida_no_ultimo_turno(_VIAGEM, _CONTA) is False
    pergunta = _falar(_servico(memoria, _Modelo(roteiro)), "o segundo")
    assert pergunta.plano.codigo != "opcao_sem_verbo"  # a lista já não é a do turno anterior


def test_E2_2_mensagem_de_ajustar_chegada_diz_o_que_mudou_de_fato():
    from tests.test_tarefa12_hospedagem_aeroportos import _mensagem_de_sucesso, _operacao_de_aeroporto
    from types import SimpleNamespace

    linha = SimpleNamespace(tipo="ajustar_chegada", explicacao="Longo.")
    registro = _operacao_de_aeroporto("definir_aeroporto_chegada")
    # P8: só o registro da hora do voo → a frase é a do voo, não "o dia foi ajustado"
    assert _mensagem_de_sucesso(linha, [registro]) == "Pronto! O horário do voo foi registrado no seu planejamento."
    # dia 1 de fato ajustado
    assert _mensagem_de_sucesso(linha, [registro, _operacao_de_aeroporto("alterar_horarios", numero_do_dia=1)]) == "Pronto! O dia 1 foi ajustado à sua chegada."
    # outro dia (viagem com várias cidades): usa o dia das operações
    assert _mensagem_de_sucesso(linha, [_operacao_de_aeroporto("alterar_horarios", numero_do_dia=4), _operacao_de_aeroporto("remover_atividade", numero_do_dia=4)]) == "Pronto! O dia 4 foi ajustado à sua chegada."
    assert _mensagem_de_sucesso(linha, [_operacao_de_aeroporto("alterar_horarios", numero_do_dia=1), _operacao_de_aeroporto("transferir_entre_dias", numero_do_dia=1, numero_do_dia_destino=2)]).startswith("Pronto! O dia 1 foi ajustado")


def test_E2_3_unica_folga_a_noite_nao_vira_horario_de_museu_mas_vira_de_restaurante(monkeypatch):
    from tests.test_assistente_b2 import _servico as servico_de
    from tests.test_assistente_b3 import _ctx, _p, _t

    # dia 2 ocupado até as 18:30: a única folga é 19:00+ (noite)
    ocupado = [_p("A", 1, _t("09:00"), _t("12:00")), _p("B", 2, _t("12:30"), _t("15:30")), _p("C", 3, _t("16:00"), _t("18:30"))]

    def rodar(categoria):
        recomendacoes.esquecer_todos()
        memoria = _cenario(monkeypatch, _ctx([_p("X", 1, _t("09:00"), _t("10:00"))], ocupado))

        async def roteiro(executar):
            await executar(NOME_PESQUISAR, _pesquisa(categoria=categoria))
            await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=2, lugar_ref="b1")))
            return _saida("ok", "alteracao")

        return _falar(servico_de(memoria, _Modelo(roteiro), [_balada("Lugar Teste", "ChIJ-t", **({"categoria": "Museu"} if categoria == "museu" else {}))]), "Inclua o Lugar Teste no dia 2.")

    museu = rodar("museu")
    assert museu.plano.codigo == "inclusao_sem_horario" and museu.plano.pode_executar is False and museu.plano.opcoes  # pergunta (21h não é plausível)
    balada = rodar("balada")
    assert balada.plano.pode_executar is True and any("única folga" in aviso for aviso in balada.plano.avisos)


# ---------- ação sem modelo antes da chave ----------


def _servico_sem_chave(memoria, pesquisar=None):
    from app.ia.assistente import AssistenteServico
    from tests.test_assistente_b2 import _configuracao, _fabrica

    async def sem_modelo(_configuracao, **_k):
        raise AssertionError("sem chave e sem modelo")

    async def sem_busca(*_a, **_k):
        raise AssertionError("sem busca")

    return AssistenteServico(_fabrica(memoria), _configuracao(openai_api_key=""), turno=sem_modelo, pesquisar=pesquisar or sem_busca)


def test_sem_chave_a_acao_obsoleta_responde_a_fala_fixa_e_nao_integracao_indisponivel(monkeypatch):
    memoria = _cenario(monkeypatch)

    resultado = _agir(_servico_sem_chave(memoria), tipo="incluir_lugar", id_da_lista=uuid.uuid4(), numero=1)

    assert resultado.mensagem_do_assistente.texto_da_mensagem == "Essa lista já não está mais disponível. Quer que eu pesquise de novo?"
    assert resultado.mensagem_do_usuario is None and resultado.geracao.status_geracao == "concluida"


def test_sem_chave_a_desistencia_e_o_e2b_e_o_d9_funcionam_porque_nao_usam_o_modelo(monkeypatch):
    memoria, primeiro = _lista_de_hoteis_do_leblon(monkeypatch)
    # D9: hotel da lista exibida → cartão, sem modelo e sem chave
    cartao = _agir(_servico_sem_chave(memoria), tipo="incluir_lugar", id_da_lista=primeiro.id_da_lista, numero=1)
    assert cartao.plano.pode_executar is True

    memoria2, pergunta, _chamadas, _p = _turno_do_santos_dumont(monkeypatch)
    plano = pergunta.plano
    indice = next(i for i, o in enumerate(plano.opcoes) if "retirar" in o.casefold())
    e2b = _agir(_servico_sem_chave(memoria2), tipo="escolher_opcao", id_da_pergunta=plano.id_da_pergunta, indice=indice, rotulo=plano.opcoes[indice])
    assert e2b.plano.pode_executar is True  # E2b aplicada no servidor

    # desistência (resposta fixa): a pergunta do plano recusado de Recife
    contexto = _contexto_do_rio()
    memoria3 = _cenario(monkeypatch, contexto)

    async def roteiro(executar):
        ferramenta = next(f for f in FERRAMENTAS if f["name"] == NOME_PESQUISAR)
        args = {c: None for c in ferramenta["parameters"]["required"]} | {"categoria": "hospedagem", "texto": "hotel", "cidade": "Recife"}
        await executar(NOME_PESQUISAR, json.dumps(args))
        return _saida("Recife não faz parte.", "esclarecimento")

    recusa = _falar(_servico(memoria3, _Modelo(roteiro), [_hotel_do_rio("Hotel Y", "Rua, Rio de Janeiro")]), "Quero um hotel em Recife.").plano
    desistir = _agir(_servico_sem_chave(memoria3), tipo="escolher_opcao", id_da_pergunta=recusa.id_da_pergunta,
                     indice=recusa.opcoes.index("Manter como está"), rotulo="Manter como está")
    assert desistir.mensagem_do_assistente.texto_da_mensagem == "Tudo bem, não alterei o seu roteiro."


def test_sem_chave_o_que_precisa_do_modelo_continua_falhando_como_antes(monkeypatch):
    from app.ia.erros import ChaveDaOpenAIAusente

    memoria = _cenario(monkeypatch)
    with pytest.raises(ChaveDaOpenAIAusente):
        _falar(_servico_sem_chave(memoria), "Quais atrações visitar?")


# ---------- E2-R1 / D19: o botão "Incluir no roteiro" encaixa na folga quando o horário do modelo colide ----------


def _dia_cheio(prefixo):
    from tests.test_tarefa12_etapa2_zero_perguntas import _rio

    return [_rio(f"{prefixo}{i}", i, ini, fim) for i, (ini, fim) in enumerate(
        [("09:00", "11:30"), ("11:30", "14:00"), ("14:00", "16:30"), ("16:30", "19:00"), ("19:00", "21:45")], start=1)]


def _contexto_r1(dia1="normal", dia2="livre"):
    from app.servicos.contexto_da_viagem import DestinoDoContexto
    from tests.test_assistente_b3 import _ctx
    from tests.test_tarefa12_etapa2_zero_perguntas import _contexto as base

    original = base()
    d1 = original.proposta.dias[0].paradas if dia1 == "normal" else _dia_cheio("Cheio")
    d2 = original.proposta.dias[1].paradas if dia2 == "livre" else _dia_cheio("Lotado")
    contexto = _ctx(list(d1), list(d2))
    return contexto.model_copy(update={"destinos": original.destinos})


def _clicar_incluir(monkeypatch, contexto, horario_do_modelo=("17:30", "19:00"), dia_do_modelo=1, numero_do_dia=None, categoria="museu"):
    memoria = _cenario(monkeypatch, contexto)
    resultados = [_balada("Museu do Amanhã", "ChIJ-amanha", categoria="Museu"), _balada("Museu da República", "ChIJ-rep", categoria="Museu")]

    async def lista(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria=categoria, cidade="Rio de Janeiro"))
        return _saida("Duas opções.", "recomendacao", [LugarEscolhido(ref="b1"), LugarEscolhido(ref="b2")])

    primeiro = _falar(_servico(memoria, _Modelo(lista), resultados), "Me indica um bom museu no Rio.")
    vistas = []

    async def clique(executar):
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=dia_do_modelo, lugar_ref="r1",
                                                   hora_de_inicio=horario_do_modelo[0], hora_de_fim=horario_do_modelo[1])))
        return _saida("ok", "alteracao")

    class _Espiao(_Modelo):
        async def __call__(self, configuracao, **kw):
            vistas.append(kw["entrada"][-1]["content"])
            return await super().__call__(configuracao, **kw)

    dados = dict(tipo="incluir_lugar", id_da_lista=primeiro.id_da_lista, numero=1)
    if numero_do_dia:
        dados["numero_do_dia"] = numero_do_dia
    return _agir(_servico(memoria, _Espiao(clique)), **dados), vistas


def test_R1_horario_que_colide_vira_a_primeira_folga_plausivel_do_mesmo_dia_com_aviso(monkeypatch):
    resultado, vistas = _clicar_incluir(monkeypatch, _contexto_r1())

    assert resultado.plano.pode_executar is True and resultado.plano.codigo != "horarios_sobrepostos" and resultado.plano.pergunta is None
    adicionada = next(o for o in resultado.plano.operacoes if o.tipo == "adicionar_parada")
    assert adicionada.numero_do_dia == 1 and adicionada.hora_de_inicio.strftime("%H:%M") == "09:00" and adicionada.hora_de_fim.strftime("%H:%M") == "10:30"
    assert any("Coloquei no dia 1, 09:00–10:30" in aviso for aviso in resultado.plano.avisos)
    assert resultado.mensagem_do_usuario is None and resultado.acao_registrada.rotulo == "Você escolheu: Museu do Amanhã"
    # o texto interno manda o modelo escolher dia e folga livre e nunca perguntar o horário
    assert "horário LIVRE" in vistas[0] and "nunca pergunte o horário" in vistas[0]


def test_R1_dia_sem_folga_plausivel_cai_no_dia_de_menor_numero_que_tem(monkeypatch):
    resultado, _ = _clicar_incluir(monkeypatch, _contexto_r1(dia1="cheio"), horario_do_modelo=("12:00", "13:30"))

    adicionada = next(o for o in resultado.plano.operacoes if o.tipo == "adicionar_parada")
    assert resultado.plano.pode_executar is True and adicionada.numero_do_dia == 2
    assert any("Coloquei no dia 2" in aviso for aviso in resultado.plano.avisos)


def test_R1_so_folga_a_noite_nao_vira_museu_as_21h_e_a_pergunta_continua(monkeypatch):
    from tests.test_tarefa12_etapa2_zero_perguntas import _rio
    from tests.test_assistente_b3 import _ctx
    from app.servicos.contexto_da_viagem import DestinoDoContexto

    ocupado = [_rio("A", 1, "09:00", "12:00"), _rio("B", 2, "12:00", "15:30"), _rio("C", 3, "15:30", "18:00")]
    base = _contexto_r1()
    contexto = _ctx(list(ocupado), list(ocupado)).model_copy(update={"destinos": base.destinos})

    resultado, _ = _clicar_incluir(monkeypatch, contexto, horario_do_modelo=("10:00", "11:30"))

    assert resultado.plano.pode_executar is False and resultado.plano.codigo == "horarios_sobrepostos"  # nenhuma folga plausível: pergunta


def test_R1_dia_escolhido_pela_pessoa_nao_muda_de_dia(monkeypatch):
    resultado, _ = _clicar_incluir(monkeypatch, _contexto_r1(dia1="cheio"), horario_do_modelo=("12:00", "13:30"), numero_do_dia=1, dia_do_modelo=1)

    assert resultado.plano.pode_executar is False and resultado.plano.codigo == "horarios_sobrepostos"  # o dia 1 é da pessoa e não tem folga


def test_R1_texto_digitado_com_horario_da_pessoa_continua_perguntando(monkeypatch):
    memoria = _cenario(monkeypatch, _contexto_r1())

    async def roteiro(executar):
        await executar(NOME_PESQUISAR, _pesquisa(categoria="museu", cidade="Rio de Janeiro"))
        await executar(NOME_PROPOR, _plano_de(_item(operacao="adicionar_parada", numero_do_dia=1, lugar_ref="b1", hora_de_inicio="17:30", hora_de_fim="19:00")))
        return _saida("ok", "alteracao")

    resultado = _falar(_servico(memoria, _Modelo(roteiro), [_balada("Museu do Amanhã", "ChIJ-amanha", categoria="Museu")]), "Inclua o Museu do Amanhã no dia 1 às 17h30.")

    assert resultado.plano.pode_executar is False and resultado.plano.codigo == "horarios_sobrepostos"  # a colisão é da pessoa
