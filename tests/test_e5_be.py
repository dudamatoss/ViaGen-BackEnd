"""Tarefa 14 / Etapa 5: regressões de segurança e correções do BackEnd. Sem banco, sem Google, sem OpenAI."""

import uuid

import pytest
from unittest.mock import AsyncMock

from tests.test_rotas_limites import _VIAGEM, _cabecalho, _cliente
from app.limitador import CATEGORIA_GOOGLE

# -- T14-04: confirmar não é bloqueado pela cota do Google ------------------------------------


def test_t14_04_confirmar_alteracao_com_a_cota_do_google_esgotada_chega_ao_servico(monkeypatch):
    from app.rotas.confirmacao import obter_execucao

    execucao = AsyncMock()
    with _cliente(monkeypatch, viagen_limite_google_chamadas_dia=2) as cliente:
        cliente.app.dependency_overrides[obter_execucao] = lambda: execucao
        for _ in range(2):  # a cota do dia já foi gasta (geração, pesquisa...)
            cliente.app.state.limitador.consumir(str(_cabecalho_id()), CATEGORIA_GOOGLE, 2)
        resposta = cliente.post(f"/viagens/{_VIAGEM}/confirmacoes/{uuid.uuid4()}/execucao", headers=_cabecalho())

    assert resposta.status_code != 429  # a execução trata cota esgotada sem falhar (_MOTIVO_COTA)
    execucao.confirmar.assert_awaited_once()


def _cabecalho_id():
    from tests.test_rotas_limites import _ID

    return _ID


# -- T14-36: CoordenadasAusentes importado em servicos/deslocamento ------------------------------


def test_t14_36_extra_da_cadeia_sem_coordenada_devolve_none_em_vez_de_nameerror():
    from types import SimpleNamespace

    from app.servicos.deslocamento import _extra_da_cadeia

    parada = SimpleNamespace(id=uuid.uuid4())
    plano = SimpleNamespace(ida=SimpleNamespace(latitude=None, longitude=None), primeira=parada, retorno=None, ultima=None)

    assert _extra_da_cadeia(plano, "ida", parada) is None  # hospedagem/aeroporto sem coordenada: sem trecho extra


# -- T14-46: _contexto_do_plano confere que a proposta é da viagem ------------------------------


def test_t14_46_contexto_do_plano_recusa_proposta_de_outra_viagem():
    import asyncio

    import pytest

    from app.erros import RecursoNaoEncontrado
    from app.servicos.deslocamento import DeslocamentoServico

    servico = DeslocamentoServico(AsyncMock())
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_lugares"):
        setattr(servico, nome, AsyncMock())
    servico._viagens.buscar_do_usuario.return_value = object()
    servico._propostas.pertence_a_viagem.return_value = False  # a proposta é de outra viagem

    with pytest.raises(RecursoNaoEncontrado):
        asyncio.run(servico._contexto_do_plano(uuid.uuid4(), uuid.uuid4(), uuid.uuid4()))
    servico._dias.listar.assert_not_called()  # nem lista os dias da proposta alheia


# -- T14-05: identificação do cálculo de deslocamentos tem prazo ------------------------------


def test_t14_05_locais_depois_do_prazo_nao_consulta_o_google():
    import asyncio
    import time

    from app.modelos.parada import Parada
    from app.servicos.identificacao_de_parada import IdentificacaoDeParada
    from tests.apoio_e5 import identificacao_sem_google

    identificacao, chamadas = identificacao_sem_google()
    parada = Parada(id=uuid.uuid4(), id_do_dia=uuid.uuid4(), ordem_no_dia=1, nome_da_parada="Torre", cidade="Lisboa", pais="Portugal",
                    horario_visita="ainda_nao_verificado", tipo_da_parada="atracao")

    locais = asyncio.run(identificacao.locais(uuid.uuid4(), [parada], ate=time.monotonic() - 1))

    assert locais == [None] and chamadas == []  # prazo vencido: nenhuma consulta nova
    assert parada.id in identificacao.nao_consultadas  # e a falta de prazo não vira "falha definitiva"


def test_t14_05_o_servico_de_deslocamento_passa_um_prazo_a_identificacao(monkeypatch):
    import asyncio
    import time

    from app.configuracao import Configuracao
    from app.servicos import deslocamento as modulo
    from app.servicos.deslocamento import DeslocamentoServico
    from app.servicos.identificacao_de_parada import TETO_DA_ASSOCIACAO_EM_SEGUNDOS

    visto = {}

    async def locais(self, id_da_viagem, paradas, *, ate=None):
        visto["ate"] = ate
        return [None for _ in paradas]

    monkeypatch.setattr(modulo.IdentificacaoDeParada, "locais", locais)
    servico = DeslocamentoServico(AsyncMock())
    antes = time.monotonic()
    asyncio.run(servico._locais(uuid.uuid4(), [object()], Configuracao.__new__(Configuracao)))

    assert visto["ate"] is not None
    assert antes + TETO_DA_ASSOCIACAO_EM_SEGUNDOS - 1 <= visto["ate"] <= time.monotonic() + TETO_DA_ASSOCIACAO_EM_SEGUNDOS + 1


# -- T14-73: um cálculo por dia por vez ------------------------------------------------------


def _dia_pronto(monkeypatch, liberar, entrou, chamadas):
    from app.mapas.deslocamento import TrechoMedido
    from tests.test_deslocamento import _lugar, _parada, _servico

    servico, _sessao = _servico()
    lugares = [uuid.uuid4(), uuid.uuid4()]
    paradas = [_parada(1, lugares[0]), _parada(2, lugares[1])]
    servico._paradas.listar.return_value = paradas
    servico._lugares.buscar_por_ids.return_value = [_lugar(lugares[0], "38.71", "-9.13"), _lugar(lugares[1], "38.72", "-9.14")]

    async def medir(*_a, **_k):
        chamadas.append(1)
        entrou.set()
        await liberar.wait()
        return [TrechoMedido(100, 60, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    return servico


def test_t14_73_dois_calculos_do_mesmo_dia_so_gastam_uma_chamada_e_o_segundo_da_409(monkeypatch):
    import asyncio

    import pytest

    from app.erros import Conflito
    from app.esquemas.deslocamento import PedidoDoDia
    from tests.test_deslocamento import _CONTA, _DIA, _PROPOSTA, _VIAGEM, _configuracao

    async def executar():
        liberar, entrou, chamadas = asyncio.Event(), asyncio.Event(), []
        primeiro = _dia_pronto(monkeypatch, liberar, entrou, chamadas)
        segundo = _dia_pronto(monkeypatch, liberar, entrou, chamadas)
        tarefa = asyncio.create_task(primeiro.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))
        await entrou.wait()  # o primeiro já está medindo no Google
        with pytest.raises(Conflito):
            await asyncio.wait_for(  # sem a trava o 2º também entraria no Google e esperaria aqui: estoura o prazo
                segundo.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()), 2
            )
        liberar.set()
        resultado = await tarefa
        # terminou: o dia volta a poder ser calculado
        liberar2, entrou2, chamadas2 = asyncio.Event(), asyncio.Event(), []
        liberar2.set()
        terceiro = _dia_pronto(monkeypatch, liberar2, entrou2, chamadas2)
        await terceiro.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao())
        return resultado, chamadas, chamadas2

    resultado, chamadas, chamadas2 = asyncio.run(executar())
    assert len(chamadas) == 1 and len(chamadas2) == 1  # o segundo pedido não gastou chamada paga
    assert len(resultado.trechos) == 1


# -- T14-38: trocar o e-mail derruba as outras sessões e mantém a atual ------------------------


def _servico_de_conta():
    from app.servicos.usuario import UsuarioServico

    sessao = AsyncMock()
    servico = UsuarioServico(sessao)
    servico._usuarios = AsyncMock()
    return servico, sessao, servico._usuarios


def test_t14_38_trocar_o_email_sobe_a_versao_e_devolve_token_novo_valido_para_a_sessao_atual():
    import asyncio

    from app.senhas import proteger_senha
    from app.tokens import ler_token
    from tests.test_usuario_servico import _atualizacao, _configuracao_jwt, _usuario

    async def executar():
        servico, sessao, repositorio = _servico_de_conta()
        pessoa = _usuario(senha_protegida=proteger_senha("segredo-de-teste"), versao_do_token=3)
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.buscar_id_por_email.return_value = None
        repositorio.incrementar_versao_do_token.return_value = 4
        configuracao = _configuracao_jwt()
        saida = await servico.atualizar(
            pessoa.id, pessoa.id, _atualizacao(email="novo@exemplo.com", senha_atual="segredo-de-teste"), configuracao
        )
        return saida, ler_token(saida.token_de_acesso, configuracao), repositorio, sessao, pessoa

    saida, dados, repositorio, sessao, pessoa = asyncio.run(executar())

    repositorio.incrementar_versao_do_token.assert_awaited_once_with(pessoa.id)  # as outras sessões caem
    assert dados.versao == 4 and dados.id_do_usuario == pessoa.id  # a atual continua, com a versão nova
    assert saida.tipo_do_token == "Bearer" and saida.expira_em > 0 and saida.email == "novo@exemplo.com"
    sessao.commit.assert_awaited_once()  # tudo na mesma transação


def test_t14_38_alterar_so_o_perfil_nao_mexe_na_versao_nem_devolve_token():
    import asyncio

    from tests.test_usuario_servico import _atualizacao, _configuracao_jwt, _usuario

    async def executar():
        servico, _sessao, repositorio = _servico_de_conta()
        pessoa = _usuario()
        repositorio.buscar_por_id.return_value = pessoa
        repositorio.buscar_id_por_email.return_value = None
        saida = await servico.atualizar(pessoa.id, pessoa.id, _atualizacao(nome_completo="Outro Nome"), _configuracao_jwt())
        return saida, repositorio

    saida, repositorio = asyncio.run(executar())
    repositorio.incrementar_versao_do_token.assert_not_called()
    assert getattr(saida, "token_de_acesso", None) is None


def test_t14_38_a_rota_passa_a_configuracao_e_o_contrato_ganha_os_campos_do_token(monkeypatch):
    from app.esquemas.usuario import UsuarioAtualizado
    from tests.test_rotas_limites import _ID, _servico_de_usuario, _usuario

    servico = _servico_de_usuario()
    servico.atualizar.return_value = UsuarioAtualizado(**_usuario().model_dump(), token_de_acesso="novo", tipo_do_token="Bearer", expira_em=60)
    with _cliente(monkeypatch, servico=servico) as cliente:
        resposta = cliente.patch(f"/usuarios/{_ID}", json={"nome_completo": "Pessoa Nova"}, headers=_cabecalho())

    assert resposta.status_code == 200 and resposta.json()["token_de_acesso"] == "novo"
    assert servico.atualizar.await_args.args[3] is not None  # a configuração chega ao serviço


# -- T14-37: as travas do assistente não ficam para sempre ---------------------------------


def test_t14_37_viagem_alheia_ou_inexistente_nao_deixa_trava_para_tras():
    import asyncio

    import pytest

    from app.erros import RecursoNaoEncontrado
    from app.ia import assistente as modulo

    servico = modulo.AssistenteServico.__new__(modulo.AssistenteServico)
    servico._contexto = AsyncMock(side_effect=RecursoNaoEncontrado())

    async def executar():
        for _ in range(50):  # UUIDs aleatórios: viagens que não são da conta
            with pytest.raises(RecursoNaoEncontrado):
                await servico.conversar(uuid.uuid4(), uuid.uuid4(), texto="oi")

    asyncio.run(executar())
    assert modulo._travas == {}


def test_t14_37_dois_turnos_da_mesma_viagem_continuam_serializados_e_a_trava_some_no_fim():
    import asyncio

    from app.ia import assistente as modulo

    ordem = []

    async def turno(nome, id_da_viagem, soltar):
        async with modulo._turno_da_viagem(id_da_viagem):
            ordem.append(f"{nome}-entra")
            await soltar.wait()
            ordem.append(f"{nome}-sai")

    async def executar():
        viagem, soltar = uuid.uuid4(), asyncio.Event()
        a = asyncio.create_task(turno("a", viagem, soltar))
        await asyncio.sleep(0)
        b = asyncio.create_task(turno("b", viagem, soltar))
        await asyncio.sleep(0.01)
        assert ordem == ["a-entra"]  # b espera a trava de a
        soltar.set()
        await asyncio.gather(a, b)

    asyncio.run(executar())
    assert ordem == ["a-entra", "a-sai", "b-entra", "b-sai"]
    assert modulo._travas == {}


# -- T14-44: o texto digitado não vai para o log INFO -------------------------------------


def test_t14_44_busca_do_assistente_nao_registra_o_texto_da_pessoa_em_info(caplog):
    import asyncio
    import logging
    from types import SimpleNamespace

    from app.ia import ferramentas as modulo
    from app.mapas.pesquisa import montar_consulta  # noqa: F401  (o corpo é montado pelo mesmo código de produção)
    from app.esquemas.pesquisa_lugar import PedidoDePesquisa

    segredo = "restaurante-do-meu-sogro-Joao-Silva"
    executor = modulo.ExecutorDeFerramentas.__new__(modulo.ExecutorDeFerramentas)
    executor._configuracao = object()
    executor._pesquisar = AsyncMock(return_value=[])
    args = modulo.ArgumentosDePesquisa(categoria="restaurante", texto=segredo, cidade="Lisboa", numero_do_dia=1, ordem_no_dia=2)
    pedido = PedidoDePesquisa(texto=segredo, destino="Lisboa", categoria="restaurante", limite=5)

    with caplog.at_level(logging.INFO, logger="viagen.ia"):
        asyncio.run(executor._buscar(pedido, args, "proximidade"))
    assert segredo not in caplog.text  # INFO: só categoria, tamanho e contagens
    assert "pesquisa tentativa=proximidade" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="viagen.ia"):
        asyncio.run(executor._buscar(pedido, args, "proximidade"))
    assert segredo in caplog.text  # o detalhe continua disponível, em DEBUG, para diagnóstico


def test_t14_44_mensagem_de_erro_do_google_nao_vai_para_o_log_acima_de_debug(caplog):
    import logging

    import httpx

    from app.mapas.cliente import classificar_falha as reclassificar

    corpo = {"error": {"status": "INVALID_ARGUMENT", "message": "texto da pessoa: restaurante-do-meu-sogro"}}
    resposta = httpx.Response(400, json=corpo, request=httpx.Request("POST", "https://places.googleapis.com/x"))
    erro = httpx.HTTPStatusError("x", request=resposta.request, response=resposta)

    with caplog.at_level(logging.INFO, logger="viagen.mapas"):
        reclassificar(erro)
    assert "restaurante-do-meu-sogro" not in caplog.text
    assert "INVALID_ARGUMENT" in caplog.text  # o status (enumeração do Google) segue útil


# -- T14-47 (D-G1 / D-G2): refeição fora do horário ----------------------------------------


def test_t14_47_almocar_tarde_e_pedido_explicito_e_restaurante_novo_as_16h_avisa():
    from app.ia.composto.horarios import aviso_de_refeicao

    assert aviso_de_refeicao("Almoço no Mercado", (15 * 60 + 30, 0), mensagem="Quero almoçar tarde no dia 3, às 15h30.") is None
    assert aviso_de_refeicao("Almoço no Mercado", (15 * 60 + 30, 0), mensagem="Muda o almoço para as 15h30.") is not None
    # restaurante incluído às 16h: avisa; lanchonete, brunch e bar continuam sem aviso
    assert aviso_de_refeicao("Taberna da Rua", (16 * 60, 0), tipo="restaurante", mensagem="Inclui a Taberna às 16h.") is not None
    assert aviso_de_refeicao("Lanchonete Central", (16 * 60, 0), tipo="restaurante", mensagem="Inclui às 16h.") is None


# -- T14-06 (entrega 1): nenhuma transação aberta durante o Google ---------------------------


def _parada_sem_lugar():
    from app.modelos.parada import Parada
    from app.persistencia import registrar_modelos

    registrar_modelos()
    return Parada(id=uuid.uuid4(), id_do_dia=uuid.uuid4(), ordem_no_dia=1, nome_da_parada="Torre", cidade="Lisboa", pais="Portugal",
                  horario_visita="ainda_nao_verificado", tipo_da_parada="atracao")


def _identificacao_com_sessao_falsa(sessao, **opcoes):
    from unittest.mock import MagicMock

    from app.servicos.identificacao_de_parada import IdentificacaoDeParada

    return IdentificacaoDeParada(
        sessao, sessao.repositorio(), sessao.repositorio(), sessao.repositorio(), sessao.repositorio(), MagicMock(), **opcoes
    )


def test_t14_06_identificacao_nao_tem_transacao_aberta_quando_chama_o_google(monkeypatch):
    import asyncio

    from app.servicos import identificacao_de_parada as modulo
    from tests.apoio_e5 import SessaoComTransacao

    sessao = SessaoComTransacao()
    vistas = []

    async def google(*_a, **_k):
        vistas.append(sessao.in_transaction())  # o "Google" afirma o estado da sessão no momento da chamada
        return []

    monkeypatch.setattr(modulo, "pesquisar_no_google", google)
    monkeypatch.setattr(modulo, "autocompletar_lugar", google)
    identificacao = _identificacao_com_sessao_falsa(sessao, sem_transacao_no_google=True)

    asyncio.run(identificacao.locais(uuid.uuid4(), [_parada_sem_lugar()]))

    assert vistas and vistas == [False] * len(vistas)  # nenhuma chamada com transação aberta
    assert sessao.commits >= 1


def test_t14_06_sem_o_modo_a_transacao_continua_aberta_como_na_geracao(monkeypatch):
    """Controle: a geração (escrita pendente do rascunho) NÃO usa o modo; este teste prova que o teste acima mede algo."""

    import asyncio

    from app.servicos import identificacao_de_parada as modulo
    from tests.apoio_e5 import SessaoComTransacao

    sessao = SessaoComTransacao()
    vistas = []

    async def google(*_a, **_k):
        vistas.append(sessao.in_transaction())
        return []

    monkeypatch.setattr(modulo, "pesquisar_no_google", google)
    monkeypatch.setattr(modulo, "autocompletar_lugar", google)
    asyncio.run(_identificacao_com_sessao_falsa(sessao).locais(uuid.uuid4(), [_parada_sem_lugar()]))

    assert vistas and all(vistas)


def test_t14_06_a_ligacao_so_grava_se_o_lugar_da_parada_nao_mudou_nesse_meio_tempo():
    import asyncio
    from types import SimpleNamespace

    from tests.apoio_e5 import SessaoComTransacao

    sessao = SessaoComTransacao()
    identificacao = _identificacao_com_sessao_falsa(sessao, sem_transacao_no_google=True)
    outro_lugar = uuid.uuid4()
    identificacao._paradas.ligar_lugar_se_igual = AsyncMock(return_value=False)  # alguém ligou outro lugar enquanto o Google respondia
    identificacao._paradas.id_do_lugar = AsyncMock(return_value=outro_lugar)
    parada, lugar = _parada_sem_lugar(), SimpleNamespace(id=uuid.uuid4())

    resultado = asyncio.run(identificacao._ligar(parada, lugar))

    assert resultado is None and parada.id_lugar == outro_lugar  # a edição da pessoa vale; o lugar do Google não sobrescreve
    identificacao._paradas.ligar_lugar_se_igual.assert_awaited_once_with(parada.id, lugar.id, None)


def test_t14_06_calcular_dia_libera_a_conexao_antes_do_routes(monkeypatch):
    import asyncio

    from app.esquemas.deslocamento import PedidoDoDia
    from app.mapas.deslocamento import TrechoMedido
    from app.servicos.deslocamento import DeslocamentoServico
    from tests.apoio_e5 import SessaoComTransacao
    from tests.test_deslocamento import _CONTA, _DIA, _PROPOSTA, _VIAGEM, _Dia, _Viagem, _configuracao, _lugar, _parada

    sessao = SessaoComTransacao()
    servico = DeslocamentoServico(sessao)
    for nome in ("_viagens", "_propostas", "_dias", "_paradas", "_lugares", "_destinos", "_pontos_destino", "_trajetos", "_trechos_da_hospedagem"):
        setattr(servico, nome, sessao.repositorio())
    lugares = [uuid.uuid4(), uuid.uuid4()]
    paradas = [_parada(1, lugares[0]), _parada(2, lugares[1])]
    servico._viagens.buscar_do_usuario = AsyncMock(return_value=_Viagem())
    servico._dias.buscar_da_proposta = AsyncMock(return_value=_Dia())
    servico._paradas.listar = AsyncMock(side_effect=_com_sessao(sessao, paradas))
    servico._lugares.buscar_por_ids = AsyncMock(side_effect=_com_sessao(sessao, [_lugar(lugares[0], "38.71", "-9.13"), _lugar(lugares[1], "38.72", "-9.14")]))
    servico._trajetos.listar_por_saidas = AsyncMock(return_value=[])
    servico._trechos_da_hospedagem.listar_dos_dias = AsyncMock(return_value=[])
    servico._trajetos.adicionar = AsyncMock(side_effect=_com_id)
    vistas = []

    async def rota(*_a, **_k):
        vistas.append(sessao.in_transaction())
        return [TrechoMedido(100, 60, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", rota)
    asyncio.run(servico.calcular_dia(_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao()))

    assert vistas == [False]  # o Routes foi chamado com a sessão sem transação


def _com_sessao(sessao, valor):
    async def chamada(*_a, **_k):
        sessao.aberta = True  # ler abre a transação
        return valor

    return chamada


async def _com_id(linha):
    linha.id = uuid.uuid4()
    return linha


def test_t14_06_a_reidentificacao_da_confirmacao_usa_o_modo_sem_transacao(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from app.servicos import execucao_de_alteracao as modulo
    from app.servicos.identificacao_de_parada import ResultadoDaAssociacao
    from tests.apoio_e5 import SessaoComTransacao

    sessao = SessaoComTransacao()
    visto = {}

    @asynccontextmanager
    async def fabrica():
        yield sessao

    class Repo:
        def __init__(self, _sessao):
            pass

        async def buscar_por_id(self, identificador):
            sessao.aberta = True
            return SimpleNamespace(id=identificador, nome_da_parada="Torre", tipo_da_parada="atracao", id_lugar=None)

    def da_sessao(_sessao, _configuracao, **opcoes):
        visto.update(opcoes)
        return SimpleNamespace(associar=AsyncMock(return_value=ResultadoDaAssociacao()))

    monkeypatch.setattr(modulo, "ParadaRepository", Repo)
    monkeypatch.setattr(modulo.IdentificacaoDeParada, "da_sessao", staticmethod(da_sessao))
    execucao = modulo.ExecucaoDeAlteracao(lambda: fabrica(), AsyncMock())
    asyncio.run(execucao._identificar(uuid.uuid4(), [uuid.uuid4()]))

    assert visto == {"sem_transacao_no_google": True}


# -- T14-71: lock da proposta (ordem, leitura depois do lock, cobertura estática) ---------------


def test_t14_71_confirmar_trava_conversa_confirmacao_e_proposta_nessa_ordem_antes_de_ler_o_roteiro(monkeypatch):
    from types import SimpleNamespace

    from app.repositorios.confirmacao import ConfirmacaoRepository
    from app.repositorios.conversa import ConversaRepository
    from app.repositorios.proposta import PropostaRepository
    from app.servicos import execucao_de_alteracao as modulo
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA, _VIAGEM, _Mundo, _ligar, _rodar, _servico

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    ordem: list[str] = []
    original_conversa = ConversaRepository.bloquear_da_viagem
    original_confirmacao = ConfirmacaoRepository.bloquear
    original_carregar = modulo._carregar_alvos

    async def conversa(self, i):
        ordem.append("conversa")
        return await original_conversa(self, i)

    async def confirmacao(self, i):
        ordem.append("confirmacao")
        return await original_confirmacao(self, i)

    async def proposta(_self, i):
        ordem.append("proposta")
        return SimpleNamespace(id=i)

    async def carregar(*a, **k):
        ordem.append("le_o_roteiro")
        return await original_carregar(*a, **k)

    monkeypatch.setattr(ConversaRepository, "bloquear_da_viagem", conversa)
    monkeypatch.setattr(ConfirmacaoRepository, "bloquear", confirmacao)
    monkeypatch.setattr(PropostaRepository, "bloquear", proposta)
    monkeypatch.setattr(modulo, "_carregar_alvos", carregar)

    _rodar(_servico(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert ordem[:4] == ["conversa", "confirmacao", "proposta", "le_o_roteiro"]


_ESCRITAS_COM_LOCK = {
    "app/servicos/parada.py": ("cadastrar", "atualizar", "excluir"),
    "app/servicos/dia_roteiro.py": ("cadastrar", "atualizar", "excluir"),
    "app/servicos/trajeto.py": ("cadastrar", "atualizar", "excluir"),
    "app/servicos/proposta.py": ("atualizar", "excluir", "definir_atual"),
}


def test_t14_71_todo_servico_manual_que_grava_no_roteiro_trava_a_proposta_antes_de_gravar():
    """Estático (AST): em cada escrita manual há `bloquear_proposta(...)` e ele vem ANTES de `concluir()`/`adicionar`/`excluir`."""

    import ast
    from pathlib import Path

    raiz = Path(__file__).resolve().parents[1]
    faltando = []
    for arquivo, metodos in _ESCRITAS_COM_LOCK.items():
        arvore = ast.parse((raiz / arquivo).read_text())
        classe = next(n for n in arvore.body if isinstance(n, ast.ClassDef))
        for metodo in (m for m in classe.body if isinstance(m, ast.AsyncFunctionDef) and m.name in metodos):
            chamadas = [
                (n.lineno, n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))
                for n in ast.walk(metodo)
                if isinstance(n, ast.Call)
            ]
            travas = [l for l, nome in chamadas if nome == "bloquear_proposta"]
            gravacoes = [l for l, nome in chamadas if nome in ("concluir", "adicionar", "excluir", "atualizar") ]
            if not travas or (gravacoes and min(travas) > min(gravacoes)):
                faltando.append(f"{arquivo}::{metodo.name}")
    assert faltando == []


def test_t14_71_calculo_de_deslocamento_so_trava_a_proposta_depois_do_google():
    import ast
    from pathlib import Path

    fonte = (Path(__file__).resolve().parents[1] / "app/servicos/deslocamento.py").read_text()
    arvore = ast.parse(fonte)
    for nome in ("_medir_dia",):  # a rota de trecho (`_medir_trecho`) foi aposentada na pós-entrega
        funcao = next(n for n in ast.walk(arvore) if isinstance(n, ast.AsyncFunctionDef) and n.name == nome)
        linhas = {
            "google": [n.lineno for n in ast.walk(funcao) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "calcular_no_google"],
            "trava": [n.lineno for n in ast.walk(funcao) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "bloquear_proposta"],
        }
        assert linhas["google"] and linhas["trava"], nome
        assert min(linhas["trava"]) > max(linhas["google"]), f"{nome}: o lock não pode ser tomado antes/durante o Google"


# -- E5-R3: o cálculo relê o dia depois do lock e recusa se ele mudou ---------------------------


def _calculo_com_o_dia_mudando_durante_o_google(monkeypatch, mudar):
    import asyncio

    from app.esquemas.deslocamento import PedidoDoDia
    from app.mapas.deslocamento import TrechoMedido
    from tests.test_deslocamento import _CONTA, _DIA, _PROPOSTA, _VIAGEM, _configuracao, _lugar, _parada, _servico

    servico, sessao = _servico()
    lugares = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
    paradas = [_parada(i, lugar) for i, lugar in enumerate(lugares, start=1)]
    servico._paradas.listar.return_value = list(paradas)
    servico._lugares.buscar_por_ids.return_value = [_lugar(l, f"38.7{i}", "-9.13") for i, l in enumerate(lugares)]

    async def rota(*_a, **_k):
        mudar(servico, paradas)  # a pessoa mexe no dia enquanto o Routes responde
        return [TrechoMedido(100, 60, None), TrechoMedido(200, 90, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", rota)
    return servico, sessao, asyncio.run, (_CONTA, _VIAGEM, _PROPOSTA, _DIA, PedidoDoDia(), _configuracao())


@pytest.mark.parametrize("mudanca", ["reordenou", "excluiu"])
def test_e5_r3_dia_que_mudou_durante_o_google_da_409_roteiro_mudou_e_nao_grava(monkeypatch, mudanca):
    import pytest as _pytest

    from app.erros import ExecucaoRecusada

    def mudar(servico, paradas):
        if mudanca == "reordenou":
            paradas[1].ordem_no_dia, paradas[2].ordem_no_dia = 3, 2
            servico._paradas.listar.return_value = [paradas[0], paradas[2], paradas[1]]
        else:
            servico._paradas.listar.return_value = [paradas[0], paradas[2]]

    servico, sessao, rodar, args = _calculo_com_o_dia_mudando_durante_o_google(monkeypatch, mudar)
    with _pytest.raises(ExecucaoRecusada) as erro:
        rodar(servico.calcular_dia(*args))

    assert erro.value.motivo == "roteiro_mudou"
    servico._trajetos.adicionar.assert_not_called()
    sessao.commit.assert_not_awaited()


def test_e5_r3_dia_igual_depois_do_google_grava_normalmente(monkeypatch):
    servico, sessao, rodar, args = _calculo_com_o_dia_mudando_durante_o_google(monkeypatch, lambda *_: None)
    resultado = rodar(servico.calcular_dia(*args))

    assert len(resultado.trechos) == 2
    sessao.commit.assert_awaited_once()


# -- E5-R7: a proposta exibida é conferida de novo depois do lock ---------------------------


def test_e5_r7_proposta_trocada_entre_a_conferencia_e_o_lock_recusa_sem_gravar(monkeypatch):
    from types import SimpleNamespace

    from app.erros import ExecucaoRecusada
    from app.repositorios.proposta import PropostaRepository
    from tests.test_execucao_de_alteracao import _CONFIRMACAO, _CONTA, _VIAGEM, _Mundo, _ligar, _rodar, _servico

    mundo = _Mundo()
    _ligar(monkeypatch, mundo)
    original = PropostaRepository.buscar_exibida
    chamadas = []

    async def exibida(self, id_da_viagem):
        chamadas.append(1)
        real = await original(self, id_da_viagem)
        if len(chamadas) == 1:
            return real
        return SimpleNamespace(id=uuid.uuid4(), atual=True)  # na 2ª leitura (depois do lock) outra proposta é a vigente

    monkeypatch.setattr(PropostaRepository, "buscar_exibida", exibida)
    with pytest.raises(ExecucaoRecusada) as erro:
        _rodar(_servico(mundo, calcular=None).confirmar(_CONTA, _VIAGEM, _CONFIRMACAO))

    assert erro.value.motivo == "proposta_trocada" and len(chamadas) == 2
    assert mundo.commits == 0  # nada gravado
