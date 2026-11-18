"""HTTP dos limites de uso, de corpo e de dado inválido (AUD-02, AUD-09, AUD-15, AUD-35).

Serviços substituídos, relógio falso, nenhum banco, nenhuma chamada externa.
"""

import logging
import types
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DataError

from app.configuracao import Configuracao
from app.erros import (
    MENSAGEM_CORPO_GRANDE,
    CredenciaisInvalidas,
    LimiteDeNegocio,
    LimiteExcedido,
)
from app.esquemas.usuario import AcessoSaida, UsuarioSaida
from app.limitador import Limitador
from app.main import criar_aplicacao
from app.persistencia import criar_motor
from app.rotas.conta import obter_servico_de_usuario
from app.rotas.cotas import cota_da_geracao, cota_do_assistente, cota_google
from app.servicos.cota import UsoRecente
from app.servicos.usuario import UsuarioServico
from app.tokens import criar_token_de_acesso

_ID = uuid.UUID("6b9c1c2e-8f4a-4d1e-9a3b-1c2d3e4f5a6b")
_OUTRO = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_VIAGEM = uuid.UUID("11111111-2222-3333-4444-555555555555")
_INSTANTE = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
_SEGREDO = "d" * 32


def _configuracao(**limites) -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
        viagen_jwt_segredo=_SEGREDO,
        **limites,
    )


class _Relogio:
    def __init__(self) -> None:
        self.agora = 5000.0

    def __call__(self) -> float:
        return self.agora


def _usuario(identificador: uuid.UUID = _ID) -> UsuarioSaida:
    return UsuarioSaida(
        id=identificador,
        nome_completo="Pessoa",
        email="pessoa@exemplo.com",
        telefone=None,
        pais_onde_mora=None,
        caminho_da_foto=None,
        data_aceite_termos=_INSTANTE,
        data_criacao=_INSTANTE,
        data_atualizacao=_INSTANTE,
    )


def _servico_de_usuario(acesso_ok: bool = False) -> AsyncMock:
    servico = AsyncMock(spec=UsuarioServico)
    configuracao = _configuracao()

    async def autenticar(dados, _configuracao):
        if not acesso_ok or dados.senha != "uma-frase-de-exemplo":
            raise CredenciaisInvalidas()
        return AcessoSaida(
            token_de_acesso=criar_token_de_acesso(_ID, configuracao),
            expira_em=1800,
            usuario=_usuario(),
        )

    async def conta(identificador):
        return _usuario(identificador)

    servico.autenticar.side_effect = autenticar
    servico.buscar_autenticado.side_effect = conta
    servico.cadastrar.return_value = _usuario()
    return servico


def _cliente(monkeypatch, servico=None, relogio=None, **limites) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    configuracao = _configuracao(**limites)
    aplicacao = criar_aplicacao(configuracao)
    if relogio is not None:
        aplicacao.state.limitador = Limitador(configuracao, relogio)
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: (servico or _servico_de_usuario())
    return TestClient(aplicacao, raise_server_exceptions=False)


def _cabecalho(identificador: uuid.UUID = _ID) -> dict[str, str]:
    return {"Authorization": f"Bearer {criar_token_de_acesso(identificador, _configuracao())}"}


def _login(cliente, senha="errada-errada", email="pessoa@exemplo.com"):
    return cliente.post("/auth/login", json={"email": email, "senha": senha})


# -- login ---------------------------------------------------------------------


def test_login_depois_de_5_falhas_responde_429_com_retry_after_e_mensagem_em_portugues(monkeypatch):
    relogio = _Relogio()
    with _cliente(monkeypatch, relogio=relogio) as cliente:
        respostas = [_login(cliente) for _ in range(5)]
        bloqueada = _login(cliente)

    assert [r.status_code for r in respostas] == [401] * 5
    assert bloqueada.status_code == 429
    assert bloqueada.json() == {
        "codigo": "limite_excedido",
        "mensagem": "Muitas tentativas de entrada. Aguarde um pouco e tente de novo.",
    }
    assert bloqueada.headers["retry-after"] == "30"


def test_retry_after_cresce_a_cada_nova_falha_e_o_login_certo_zera(monkeypatch):
    relogio = _Relogio()
    servico = _servico_de_usuario(acesso_ok=True)
    with _cliente(monkeypatch, servico, relogio) as cliente:
        for _ in range(5):
            _login(cliente)
        primeira = int(_login(cliente).headers["retry-after"])
        relogio.agora += 31
        assert _login(cliente).status_code == 401  # tentativa permitida, falha de novo
        segunda = int(_login(cliente).headers["retry-after"])
        relogio.agora += segunda + 1
        certo = _login(cliente, senha="uma-frase-de-exemplo")
        depois = [_login(cliente) for _ in range(4)]

    assert segunda > primeira
    assert certo.status_code == 200
    assert [r.status_code for r in depois] == [401] * 4  # a contagem voltou a zero


def test_login_limita_tambem_e_mail_que_nao_existe(monkeypatch):
    relogio = _Relogio()
    with _cliente(monkeypatch, relogio=relogio) as cliente:
        for _ in range(5):
            _login(cliente, email="ninguem@exemplo.com")
        bloqueada = _login(cliente, email="ninguem@exemplo.com")
        outro = _login(cliente, email="outra@exemplo.com")

    assert bloqueada.status_code == 429
    assert outro.status_code == 401


def test_login_limitado_nao_chama_o_servico_nem_vaza_a_conta(monkeypatch, caplog):
    relogio = _Relogio()
    servico = _servico_de_usuario()
    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        with _cliente(monkeypatch, servico, relogio) as cliente:
            for _ in range(5):
                _login(cliente)
            chamadas = servico.autenticar.await_count
            _login(cliente)

    assert servico.autenticar.await_count == chamadas
    assert "login_recusado" in caplog.text
    assert "login_limitado" in caplog.text
    assert "pessoa@exemplo.com" not in caplog.text
    assert "errada-errada" not in caplog.text


# -- cadastro --------------------------------------------------------------------


def _cadastro(email="nova@exemplo.com"):
    return {
        "nome_completo": "Pessoa Nova",
        "email": email,
        "senha": "uma-frase-de-exemplo",
        "data_aceite_termos": "2026-11-03T19:00:00Z",
    }


def test_cadastro_limita_por_email_e_no_total(monkeypatch):
    relogio = _Relogio()
    with _cliente(
        monkeypatch,
        relogio=relogio,
        viagen_limite_cadastro_por_email_hora=2,
        viagen_limite_cadastro_global_hora=3,
    ) as cliente:
        a = [cliente.post("/auth/registrar", json=_cadastro()) for _ in range(3)]
        b = cliente.post("/usuarios", json=_cadastro("outra@exemplo.com"))
        c = cliente.post("/usuarios", json=_cadastro("mais@exemplo.com"))

    assert [r.status_code for r in a] == [201, 201, 429]
    assert b.status_code == 201
    assert c.status_code == 429  # teto global de 3
    assert c.headers["retry-after"].isdigit()
    assert c.json()["codigo"] == "limite_excedido"
    assert "cadastro" in c.json()["mensagem"].lower()


def test_cadastro_com_senha_comum_responde_422_com_mensagem_propria(monkeypatch):
    with _cliente(monkeypatch) as cliente:
        resposta = cliente.post("/auth/registrar", json={**_cadastro(), "senha": "12345678"})

    assert resposta.status_code == 422
    assert resposta.json()["campos"] == [{"campo": "senha", "mensagem": "senha muito comum ou previsível"}]


# -- cotas do Google ---------------------------------------------------------------


def test_cota_do_google_conta_chamadas_reais_e_responde_429(monkeypatch):
    from app.mapas.uso import cobrar_chamada_ao_google

    async def cidades(_configuracao, _pedido):
        for _ in range(3):  # a rota faz 3 chamadas reais ao Google
            cobrar_chamada_ao_google()
        return []

    monkeypatch.setattr("app.rotas.localidade.pesquisar_cidades", cidades)
    corpo = {"termo": "Roma", "sigla_do_pais": "IT"}
    with _cliente(monkeypatch, relogio=_Relogio(), viagen_limite_google_chamadas_dia=7) as cliente:
        ok = [cliente.post("/cidades/pesquisa", headers=_cabecalho(), json=corpo) for _ in range(2)]  # 6 chamadas
        no_meio = cliente.post("/cidades/pesquisa", headers=_cabecalho(), json=corpo)  # a 8ª passa do limite
        de_saida = cliente.post("/cidades/pesquisa", headers=_cabecalho(), json=corpo)  # cota já esgotada
        outro_usuario = cliente.post("/cidades/pesquisa", headers=_cabecalho(_OUTRO), json=corpo)

    assert [r.status_code for r in ok] == [200, 200]
    assert no_meio.status_code == 429  # estourou durante o pedido: CotaDoGoogleExcedida vira 429
    assert no_meio.json()["codigo"] == "limite_excedido"
    assert no_meio.headers["retry-after"].isdigit()
    assert de_saida.status_code == 429
    assert "limite diário" in de_saida.json()["mensagem"]
    assert de_saida.headers["retry-after"] == str(24 * 3600) or int(de_saida.headers["retry-after"]) <= 24 * 3600
    assert outro_usuario.status_code == 200


def test_rota_sem_chamada_real_nao_gasta_a_cota_do_google(monkeypatch):
    async def cidades(_configuracao, _pedido):
        return []  # por exemplo, resposta guardada ou termo vazio: nenhuma chamada ao Google

    monkeypatch.setattr("app.rotas.localidade.pesquisar_cidades", cidades)
    with _cliente(monkeypatch, relogio=_Relogio(), viagen_limite_google_chamadas_dia=1) as cliente:
        respostas = [
            cliente.post("/cidades/pesquisa", headers=_cabecalho(), json={"termo": "Roma", "sigla_do_pais": "IT"})
            for _ in range(5)
        ]

    assert [r.status_code for r in respostas] == [200] * 5


@pytest.mark.anyio
async def test_cliente_de_mapas_cobra_cada_requisicao_e_a_cota_vira_erro_de_mapas(monkeypatch):
    """O gancho do cliente HTTP gasta 1 uso por requisição real, em qualquer fluxo (R2 e O3)."""

    import httpx

    from app.mapas.cliente import _contar_chamada
    from app.mapas.erros import CotaDoGoogleExcedida, ErroDoGoogleMaps
    from app.mapas.uso import definir_cobranca, restaurar_cobranca

    limitador = Limitador(_configuracao(), _Relogio())
    pedido = _pedido_falso(limitador, viagen_limite_google_chamadas_dia=2)

    from app.rotas.cotas import _cobrar_google_do

    marca = definir_cobranca(_cobrar_google_do(pedido, _usuario()))
    try:
        requisicao = httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText")
        await _contar_chamada(requisicao)
        await _contar_chamada(requisicao)
        with pytest.raises(CotaDoGoogleExcedida) as erro:
            await _contar_chamada(requisicao)
    finally:
        restaurar_cobranca(marca)

    assert isinstance(erro.value, ErroDoGoogleMaps)  # os fluxos que toleram falha do mapa seguem sem a consulta
    assert erro.value.espera and erro.value.espera <= 24 * 3600
    await _contar_chamada(requisicao)  # sem cobrança ativa (fora de um pedido de usuário), nada é contado


def test_cliente_httpx_de_mapas_traz_o_gancho_de_contagem():
    from app.mapas import cliente as mapas
    from app.mapas.cliente import _contar_chamada

    configuracao = _configuracao(google_maps_api_key="chave-de-teste-que-nao-sai")
    mapas._cliente = None
    http = mapas.obter_cliente(configuracao)
    try:
        assert _contar_chamada in http.event_hooks["request"]
    finally:
        mapas._cliente = None


def test_paises_nao_gasta_cota_do_google(monkeypatch):
    with _cliente(monkeypatch, relogio=_Relogio(), viagen_limite_google_chamadas_dia=1) as cliente:
        respostas = [cliente.post("/paises/pesquisa", headers=_cabecalho(), json={"termo": "Bra"}) for _ in range(3)]

    assert [r.status_code for r in respostas] == [200, 200, 200]


def _coletar(rotas, saida):
    for rota in rotas:
        if hasattr(rota, "original_router"):
            _coletar(rota.original_router.routes, saida)
        elif hasattr(rota, "dependant"):
            chave = (rota.path, tuple(sorted(rota.methods - {"HEAD", "OPTIONS"})))
            saida[chave] = [d.call for d in rota.dependant.dependencies]


def test_toda_rota_que_chama_o_google_exige_a_cota(monkeypatch):
    with _cliente(monkeypatch) as cliente:
        rotas = {}
        _coletar(cliente.app.routes, rotas)

    precisam = [
        ("/lugares/pesquisa", ("POST",)),
        ("/lugares/selecao", ("POST",)),
        ("/cidades/pesquisa", ("POST",)),
        ("/pontos-turisticos/pesquisa", ("POST",)),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/trecho", ("POST",)),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/calculo", ("POST",)),
        ("/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/otimizacao", ("POST",)),
    ]
    for chave in precisam:
        assert cota_google in rotas[chave], chave
    assert cota_do_assistente in rotas[("/viagens/{id_da_viagem}/assistente", ("POST",))]
    assert cota_da_geracao in rotas[("/viagens/{id_da_viagem}/geracoes/roteiro", ("POST",))]


# -- cotas de IA ---------------------------------------------------------------------


def _pedido_falso(limitador: Limitador, **limites):
    estado = types.SimpleNamespace(
        limitador=limitador,
        configuracao=_configuracao(**limites),
        fabrica_de_sessoes=object(),
    )
    return types.SimpleNamespace(app=types.SimpleNamespace(state=estado))


@pytest.mark.anyio
async def test_cota_do_assistente_soma_o_banco_e_para_em_30(monkeypatch):
    usado = {"valor": 29}

    async def contar(_fabrica, _usuario, origem, **_):
        assert origem == "ajuste_do_assistente"
        return UsoRecente(usado["valor"], 600)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", contar)
    pedido = _pedido_falso(Limitador(_configuracao(), _Relogio()))

    turno = cota_do_assistente(pedido, _usuario())
    await turno.__anext__()  # 30º turno passa
    await turno.aclose()
    usado["valor"] = 30
    with pytest.raises(LimiteExcedido) as erro:
        await cota_do_assistente(pedido, _usuario()).__anext__()
    assert erro.value.espera == 600  # só o banco estourou: espera até a mais antiga sair da janela (O1)


@pytest.mark.anyio
async def test_cota_da_geracao_5_por_dia_e_1_por_vez(monkeypatch):
    async def sem_uso(*_args, **_kwargs):
        return UsoRecente(0, None)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", sem_uso)
    pedido = _pedido_falso(Limitador(_configuracao(), _Relogio()))

    primeira = cota_da_geracao(pedido, _usuario())
    await primeira.__anext__()  # geração 1 em andamento
    with pytest.raises(LimiteExcedido) as simultanea:
        await cota_da_geracao(pedido, _usuario()).__anext__()
    assert "em andamento" in str(simultanea.value)
    with pytest.raises(StopAsyncIteration):
        await primeira.__anext__()  # termina e libera a vaga

    for _ in range(4):  # gerações 2 a 5, uma de cada vez
        gerador = cota_da_geracao(pedido, _usuario())
        await gerador.__anext__()
        with pytest.raises(StopAsyncIteration):
            await gerador.__anext__()
    with pytest.raises(LimiteExcedido) as diaria:
        await cota_da_geracao(pedido, _usuario()).__anext__()  # a 6ª
    assert "limite diário" in str(diaria.value)


@pytest.mark.anyio
async def test_cota_da_geracao_usa_a_contagem_do_banco(monkeypatch):
    async def cinco(*_args, **_kwargs):
        return UsoRecente(5, 1234)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", cinco)
    pedido = _pedido_falso(Limitador(_configuracao(), _Relogio()))

    with pytest.raises(LimiteExcedido) as erro:
        await cota_da_geracao(pedido, _usuario()).__anext__()
    assert erro.value.espera == 1234


@pytest.fixture
def anyio_backend():
    return "asyncio"


# -- 413: limite de corpo ----------------------------------------------------------------


def test_corpo_acima_do_limite_responde_413_no_formato_padrao(monkeypatch):
    with _cliente(monkeypatch) as cliente:
        grande = cliente.post("/auth/login", content=b'{"email":"a@b.co","senha":"' + b"x" * 70000 + b'"}', headers={"content-type": "application/json"})

    assert grande.status_code == 413
    assert grande.json() == {"codigo": "corpo_grande", "mensagem": MENSAGEM_CORPO_GRANDE}


def test_corpo_dentro_do_limite_segue_normal(monkeypatch):
    with _cliente(monkeypatch) as cliente:
        pequeno = _login(cliente)
        leitura = cliente.get("/health")

    assert pequeno.status_code == 401
    assert leitura.status_code == 200


def test_corpo_em_pedacos_sem_content_length_tambem_e_contado(monkeypatch):
    def pedacos():
        for _ in range(80):
            yield b"x" * 1024

    with _cliente(monkeypatch) as cliente:
        resposta = cliente.post("/auth/login", content=pedacos(), headers={"content-type": "application/json"})

    assert resposta.status_code == 413
    assert resposta.json()["codigo"] == "corpo_grande"


def test_limite_de_corpo_e_configuravel(monkeypatch):
    with _cliente(monkeypatch, viagen_limite_corpo_bytes=1024) as cliente:
        resposta = cliente.post("/auth/login", content=b'{"email":"a@b.co","senha":"' + b"x" * 2000 + b'"}', headers={"content-type": "application/json"})

    assert resposta.status_code == 413


def test_413_registra_evento_sem_conteudo(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        with _cliente(monkeypatch) as cliente:
            cliente.post("/auth/login", content=b'{"senha":"' + b"segredo" * 20000 + b'"}', headers={"content-type": "application/json"})

    assert "corpo_grande_recusado" in caplog.text
    assert "segredo" not in caplog.text


# -- 422: dado recusado pelo banco ----------------------------------------------------------


def test_nul_ou_numero_fora_de_integer_no_banco_vira_422_e_nao_500(monkeypatch, caplog):
    servico = _servico_de_usuario()
    servico.cadastrar.side_effect = DataError(
        "INSERT INTO usuarios (...) VALUES (%(email)s)",
        {"email": "pessoa@exemplo.com", "senha": "hash-secreto"},
        psycopg.errors.NumericValueOutOfRange("integer out of range"),
    )
    with caplog.at_level(logging.WARNING):
        with _cliente(monkeypatch, servico) as cliente:
            resposta = cliente.post("/auth/registrar", json=_cadastro())

    assert resposta.status_code == 422
    assert resposta.json()["codigo"] == "dados_invalidos"
    assert "pessoa@exemplo.com" not in resposta.text + caplog.text
    assert "hash-secreto" not in resposta.text + caplog.text


def test_limite_de_negocio_vira_422_com_codigo_proprio(monkeypatch):
    servico = _servico_de_usuario()
    servico.cadastrar.side_effect = LimiteDeNegocio("Uma viagem aceita no máximo 10 destinos.")
    with _cliente(monkeypatch, servico) as cliente:
        resposta = cliente.post("/auth/registrar", json=_cadastro())

    assert resposta.status_code == 422
    assert resposta.json() == {"codigo": "limite_de_negocio", "mensagem": "Uma viagem aceita no máximo 10 destinos."}


def test_motor_nao_repete_parametros_nos_erros():
    motor = criar_motor(_configuracao())

    assert motor.sync_engine.hide_parameters is True


# -- 401 registrado sem dado pessoal -----------------------------------------------------------


def test_token_invalido_registra_evento_sem_token_nem_viagem(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        with _cliente(monkeypatch) as cliente:
            cliente.get(f"/viagens/{_VIAGEM}", headers={"Authorization": "Bearer token-secreto-invalido"})

    assert "nao_autenticado" in caplog.text
    assert "token-secreto-invalido" not in caplog.text
    assert str(_VIAGEM) not in caplog.text


# -- paginação de confirmações e notificações (AUD-35) -----------------------------------------------


def test_confirmacoes_aceitam_limite_e_deslocamento_com_padrao_20(monkeypatch):
    from app.rotas.confirmacao import obter_execucao

    execucao = AsyncMock()
    execucao.listar_pendentes.return_value = []
    with _cliente(monkeypatch) as cliente:
        cliente.app.dependency_overrides[obter_execucao] = lambda: execucao
        padrao = cliente.get(f"/viagens/{_VIAGEM}/confirmacoes", headers=_cabecalho())
        recorte = cliente.get(f"/viagens/{_VIAGEM}/confirmacoes?limite=5&deslocamento=10", headers=_cabecalho())
        fora = cliente.get(f"/viagens/{_VIAGEM}/confirmacoes?limite=101", headers=_cabecalho())

    assert padrao.status_code == 200
    assert padrao.json() == []
    assert execucao.listar_pendentes.await_args_list[0].kwargs == {"limite": 20, "deslocamento": 0}
    assert execucao.listar_pendentes.await_args_list[1].kwargs == {"limite": 5, "deslocamento": 10}
    assert fora.status_code == 422


def test_recorte_dos_planos_pendentes_acontece_depois_do_filtro(monkeypatch):
    import asyncio
    from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

    execucao = ExecucaoDeAlteracao.__new__(ExecucaoDeAlteracao)

    async def validos(self, *_args):
        return ["a", "b", "c", "d"]

    monkeypatch.setattr(ExecucaoDeAlteracao, "_pendentes_validos", validos)

    assert asyncio.run(execucao.listar_pendentes(_ID, _VIAGEM)) == ["a", "b", "c", "d"]  # uso interno: tudo
    assert asyncio.run(execucao.listar_pendentes(_ID, _VIAGEM, limite=2, deslocamento=1)) == ["b", "c"]


def test_notificacoes_aceitam_limite_e_deslocamento(monkeypatch):
    from app.esquemas.notificacao import NotificacaoSaida
    from app.rotas.dados_da_conta import obter_servico_de_notificacao

    linha = NotificacaoSaida(
        id_do_usuario=_ID,
        avisa_roteiro=True,
        avisa_viagem=True,
        avisa_novidades=False,
        data_atualizacao=_INSTANTE,
    )
    servico = AsyncMock()
    servico.listar.return_value = [linha]
    with _cliente(monkeypatch) as cliente:
        cliente.app.dependency_overrides[obter_servico_de_notificacao] = lambda: servico
        primeira = cliente.get(f"/usuarios/{_ID}/notificacoes", headers=_cabecalho())
        alem = cliente.get(f"/usuarios/{_ID}/notificacoes?deslocamento=1", headers=_cabecalho())
        zero = cliente.get(f"/usuarios/{_ID}/notificacoes?limite=1&deslocamento=0", headers=_cabecalho())
        fora = cliente.get(f"/usuarios/{_ID}/notificacoes?limite=0", headers=_cabecalho())

    assert len(primeira.json()) == 1
    assert alem.json() == []
    assert len(zero.json()) == 1
    assert fora.status_code == 422


def test_repositorio_de_confirmacoes_limita_a_consulta():
    from app.repositorios.confirmacao import ConfirmacaoRepository

    assert ConfirmacaoRepository.LIMITE_MAXIMO == 200


# -- NUL e inteiros enormes chegam como 422, não como 500 (AUD-15) --------------------------------------


def test_nul_no_json_responde_422_sem_chegar_ao_servico(monkeypatch):
    servico = _servico_de_usuario()
    with _cliente(monkeypatch, servico) as cliente:
        resposta = cliente.post("/auth/registrar", json={**_cadastro(), "nome_completo": "Pessoa\u0000Nova"})

    assert resposta.status_code == 422
    assert resposta.json()["codigo"] == "dados_invalidos"
    assert resposta.json()["campos"] == [{"campo": "corpo", "mensagem": "caractere inválido"}]
    servico.cadastrar.assert_not_called()


def test_inteiros_acima_de_int4_respondem_422(monkeypatch):
    from datetime import date, timedelta

    corpo = {
        "local_de_partida": "São Paulo",
        "quantidade_de_dias": 2**31,
        "quantidade_de_viajantes": 10**9,
        "data_de_inicio": (date.today() + timedelta(days=10)).isoformat(),
        "faixa_de_orcamento": "nao_definido",
    }
    with _cliente(monkeypatch) as cliente:
        resposta = cliente.post(f"/usuarios/{_ID}/viagens", headers=_cabecalho(), json=corpo)

    assert resposta.status_code == 422
    assert {c["campo"] for c in resposta.json()["campos"]} == {"quantidade_de_dias", "quantidade_de_viajantes"}


# -- Rodada 2: IP do cliente vindo do BFF (R1) ------------------------------------------------------------------


def _cliente_de(monkeypatch, ip_da_conexao, servico=None, relogio=None, **limites) -> TestClient:
    async def conexao_proibida(**_parametros):
        raise AssertionError("o teste não deve conectar ao banco")

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conexao_proibida)
    configuracao = _configuracao(**limites)
    aplicacao = criar_aplicacao(configuracao)
    aplicacao.state.limitador = Limitador(configuracao, relogio or _Relogio())
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: (servico or _servico_de_usuario())
    return TestClient(aplicacao, client=(ip_da_conexao, 50000), raise_server_exceptions=False)


def _login_de(cliente, ip, email="pessoa@exemplo.com", senha="errada-errada"):
    cabecalhos = {"X-Viagen-IP-Cliente": ip} if ip else {}
    return cliente.post("/auth/login", json={"email": email, "senha": senha}, headers=cabecalhos)


def test_atacante_em_outro_ip_nao_trava_a_vitima(monkeypatch):
    servico = _servico_de_usuario(acesso_ok=True)
    with _cliente_de(monkeypatch, "127.0.0.1", servico) as cliente:  # conexão do BFF (proxy confiável)
        for _ in range(5):
            assert _login_de(cliente, "198.51.100.7").status_code == 401
        atacante = _login_de(cliente, "198.51.100.7")
        vitima = _login_de(cliente, "203.0.113.20", senha="uma-frase-de-exemplo")

    assert atacante.status_code == 429
    assert vitima.status_code == 200


def test_cabecalho_de_ip_forjado_por_conexao_nao_confiavel_e_ignorado(monkeypatch):
    with _cliente_de(monkeypatch, "203.0.113.99") as cliente:  # não é o BFF
        respostas = [_login_de(cliente, f"198.51.100.{n}") for n in range(5)]  # troca o IP a cada tentativa
        sexta = _login_de(cliente, "198.51.100.77")

    assert [r.status_code for r in respostas] == [401] * 5
    assert sexta.status_code == 429  # continua sendo o mesmo IP: o da conexão


def test_proxy_confiavel_configuravel_por_rede(monkeypatch):
    with _cliente_de(monkeypatch, "10.1.2.3", viagen_proxies_confiaveis="10.0.0.0/8") as cliente:
        for _ in range(5):
            _login_de(cliente, "198.51.100.7")
        atacante = _login_de(cliente, "198.51.100.7")
        outro = _login_de(cliente, "198.51.100.8")

    assert atacante.status_code == 429
    assert outro.status_code == 401


def test_proxy_confiavel_sem_cabecalho_nao_aplica_atraso_por_email_e_ip(monkeypatch):
    # R1 (Rodada 4): IP desconhecido: sem atraso por par; só o teto por e-mail (20) vale
    with _cliente_de(monkeypatch, "127.0.0.1") as cliente:
        respostas = [_login_de(cliente, None) for _ in range(10)]
    assert {r.status_code for r in respostas} == {401}


def test_lote_k_13_erros_sem_cabecalho_nao_dao_429_mas_o_teto_por_email_dispara_no_21(monkeypatch):
    # Cenário do Tester do Lote K: BFF sem X-Viagen-IP-Cliente. 13 < 20 (teto por e-mail): sem 429.
    with _cliente_de(monkeypatch, "127.0.0.1") as cliente:
        primeiras = [_login_de(cliente, None).status_code for _ in range(13)]
        restantes = [_login_de(cliente, None).status_code for _ in range(7)]
        vigesimo_primeiro = _login_de(cliente, None)
    assert set(primeiras) == {401}
    assert set(restantes) == {401}  # 20 falhas: o teto só age na seguinte
    assert vigesimo_primeiro.status_code == 429


def test_proxy_confiavel_com_cabecalho_invalido_conta_como_ip_desconhecido(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1") as cliente:
        respostas = [_login_de(cliente, "isto-nao-e-ip") for _ in range(8)]
    assert {r.status_code for r in respostas} == {401}


def test_ip_desconhecido_ainda_sofre_o_teto_por_email(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1", viagen_limite_login_falhas_por_email=4) as cliente:
        for _ in range(4):
            _login_de(cliente, None)
        assert _login_de(cliente, None).status_code == 429


def test_proxy_confiavel_com_cabecalho_valido_aplica_atraso_por_par(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1") as cliente:
        for _ in range(5):
            _login_de(cliente, "198.51.100.7")
        mesmo = _login_de(cliente, "198.51.100.7")
        outro = _login_de(cliente, "198.51.100.8")
    assert mesmo.status_code == 429
    assert outro.status_code == 401


def test_conexao_direta_nao_confiavel_usa_o_ip_da_conexao_e_ignora_o_cabecalho(monkeypatch):
    with _cliente_de(monkeypatch, "198.51.100.5") as cliente:
        for n in range(5):
            _login_de(cliente, f"203.0.113.{n}")  # cabeçalho forjado diferente a cada vez
        assert _login_de(cliente, "203.0.113.99").status_code == 429


def test_cadastro_de_proxy_confiavel_sem_cabecalho_pula_o_balde_por_ip(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1", viagen_limite_cadastro_por_ip_hora=2) as cliente:
        sem = [cliente.post("/auth/registrar", json=_cadastro(f"s{n}@exemplo.com")) for n in range(4)]
        ruim = cliente.post(
            "/auth/registrar", json=_cadastro("r@exemplo.com"), headers={"X-Viagen-IP-Cliente": "lixo"}
        )
    assert [r.status_code for r in sem] == [201, 201, 201, 201]
    assert ruim.status_code == 201


def test_cadastro_sem_ip_ainda_respeita_email_e_global(monkeypatch):
    with _cliente_de(
        monkeypatch, "127.0.0.1", viagen_limite_cadastro_por_email_hora=2, viagen_limite_cadastro_global_hora=3
    ) as cliente:
        mesmo = [cliente.post("/auth/registrar", json=_cadastro("a@exemplo.com")) for _ in range(3)]
        outros = [cliente.post("/auth/registrar", json=_cadastro(f"o{n}@exemplo.com")) for n in range(3)]
    assert mesmo[2].status_code == 429  # por e-mail
    assert 429 in [r.status_code for r in outros]  # global


def test_cadastro_de_conexao_direta_continua_limitado_por_ip(monkeypatch):
    with _cliente_de(monkeypatch, "198.51.100.5", viagen_limite_cadastro_por_ip_hora=2) as cliente:
        r = [cliente.post("/auth/registrar", json=_cadastro(f"d{n}@exemplo.com")) for n in range(3)]
    assert [x.status_code for x in r] == [201, 201, 429]


def test_teto_por_email_vale_com_ips_diferentes_pelo_bff(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1", viagen_limite_login_falhas_por_email=4) as cliente:
        for numero in range(4):
            _login_de(cliente, f"198.51.100.{numero}")
        qualquer = _login_de(cliente, "203.0.113.20")

    assert qualquer.status_code == 429


def test_cadastro_limita_por_ip_do_cliente(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1", viagen_limite_cadastro_por_ip_hora=2) as cliente:
        def cadastrar(ip, email):
            return cliente.post("/auth/registrar", json=_cadastro(email), headers={"X-Viagen-IP-Cliente": ip})

        a = [cadastrar("198.51.100.7", f"u{n}@exemplo.com") for n in range(3)]
        outro_ip = cadastrar("203.0.113.20", "v@exemplo.com")

    assert [r.status_code for r in a] == [201, 201, 429]
    assert outro_ip.status_code == 201


def test_ip_do_cliente_ipv6_e_mapeado():
    from app.configuracao import Limites
    from app.ip_do_cliente import ip_do_cliente

    def pedido(host, cabecalho=None):
        return types.SimpleNamespace(
            client=types.SimpleNamespace(host=host), headers={"X-Viagen-IP-Cliente": cabecalho} if cabecalho else {}
        )

    padrao = Limites(_env_file=None)
    assert ip_do_cliente(pedido("::1", "2001:db8::1"), padrao) == "2001:db8::/64"
    # O8: todo o /64 é o mesmo cliente; outro /64 não
    assert ip_do_cliente(pedido("::1", "2001:db8:0:0:ffff:ffff:ffff:ffff"), padrao) == "2001:db8::/64"
    assert ip_do_cliente(pedido("::1", "2001:db8:0:1::1"), padrao) == "2001:db8:0:1::/64"
    assert ip_do_cliente(pedido("2001:db8:9::5"), padrao) == "2001:db8:9::/64"  # sem cabeçalho: IP da conexão
    assert ip_do_cliente(pedido("127.0.0.1", "::ffff:198.51.100.7"), padrao) == "198.51.100.7"
    assert ip_do_cliente(pedido("198.51.100.5", "203.0.113.9"), padrao) == "198.51.100.5"
    # R1 (Rodada 4): proxy confiável sem cabeçalho válido = IP desconhecido
    assert ip_do_cliente(pedido("127.0.0.1"), padrao) == "desconhecido"
    assert ip_do_cliente(pedido("::1", "lixo"), padrao) == "desconhecido"
    sem_proxy = Limites(_env_file=None, viagen_proxies_confiaveis="")
    assert ip_do_cliente(pedido("127.0.0.1", "203.0.113.9"), sem_proxy) == "127.0.0.1"


def test_rotacao_de_ipv6_dentro_do_mesmo_64_nao_escapa_do_atraso(monkeypatch):
    with _cliente_de(monkeypatch, "127.0.0.1") as cliente:
        for n in range(5):
            _login_de(cliente, f"2001:db8:0:0:{n:x}::1")  # um endereço novo a cada tentativa
        seguinte = _login_de(cliente, "2001:db8:0:0:abcd::99")
        outra_rede = _login_de(cliente, "2001:db8:0:1::1")

    assert seguinte.status_code == 429
    assert outra_rede.status_code == 401


def test_proxy_confiavel_invalido_impede_a_subida():
    from app.configuracao import Limites

    with pytest.raises(Exception):
        Limites(_env_file=None, viagen_proxies_confiaveis="127.0.0.1, nao-e-ip")


def test_corpo_do_413_tem_o_mesmo_formato_das_outras_respostas_de_erro(monkeypatch):
    from fastapi.responses import JSONResponse

    with _cliente(monkeypatch) as cliente:
        grande = cliente.post("/auth/login", content=b"x" * 70000, headers={"content-type": "application/json"})
        outra = _login(cliente)

    esperado = JSONResponse({"codigo": "corpo_grande", "mensagem": MENSAGEM_CORPO_GRANDE}).body
    assert grande.content == esperado  # sem espaços depois de `:` e `,`, como o JSONResponse do Starlette
    assert grande.headers["content-type"].startswith("application/json")
    assert b": " not in outra.content and b", " not in outra.content


def test_cabecalho_de_conexao_nao_confiavel_gera_um_aviso_sem_ip(caplog):
    import logging
    import app.ip_do_cliente as modulo
    from app.configuracao import Limites

    def pedido(host, cabecalho=None):
        return types.SimpleNamespace(
            client=types.SimpleNamespace(host=host), headers={"X-Viagen-IP-Cliente": cabecalho} if cabecalho else {}
        )

    modulo._avisou_cabecalho_ignorado = False
    padrao = Limites(_env_file=None)
    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        modulo.ip_do_cliente(pedido("127.0.0.1", "203.0.113.9"), padrao)  # confiável: sem aviso
        modulo.ip_do_cliente(pedido("198.51.100.5"), padrao)  # não confiável sem cabeçalho: sem aviso
        for _ in range(5):
            modulo.ip_do_cliente(pedido("198.51.100.5", "203.0.113.9"), padrao)
    avisos = [r.getMessage() for r in caplog.records if "ip_do_cliente_ignorado" in r.getMessage()]
    assert len(avisos) == 1
    assert "198.51.100.5" not in avisos[0] and "203.0.113.9" not in avisos[0]
    modulo._avisou_cabecalho_ignorado = False


@pytest.mark.anyio
async def test_post_que_devolve_a_geracao_aberta_nao_gasta_a_cota(monkeypatch):
    # O6: a rota liga o aviso do serviço ao Limitador; devolver a aberta devolve o uso.
    from app.limitador import CATEGORIA_GERACAO
    from app.rotas.assistente import gerar_roteiro

    async def sem_uso(*_args, **_kwargs):
        return UsoRecente(0, None)

    monkeypatch.setattr("app.rotas.cotas.contar_geracoes_recentes", sem_uso)
    limitador = Limitador(_configuracao(), _Relogio())
    pedido = _pedido_falso(limitador)
    usuario = _usuario()

    class _Servico:
        def __init__(self, devolve: bool) -> None:
            self.devolve = devolve

        async def gerar(self, _usuario, _viagem, *, ao_devolver_a_aberta):
            if self.devolve:
                ao_devolver_a_aberta()
            return "ok"

    for devolve, esperado in ((True, 0), (False, 1)):
        gerador = cota_da_geracao(pedido, usuario)
        await gerador.__anext__()
        await gerar_roteiro(uuid.uuid4(), pedido, usuario, _Servico(devolve))
        await gerador.aclose()
        assert limitador.usos(str(usuario.id), CATEGORIA_GERACAO) == esperado
        limitador.devolver(str(usuario.id), CATEGORIA_GERACAO)
