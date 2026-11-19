"""Fluxos HTTP no banco isolado `viagen_auditoria`.

Google e OpenAI ficam substituídos. Nenhuma chamada sai da máquina.
O banco de desenvolvimento `viagen` não é aberto. As linhas criadas
são apagadas ao fim de cada teste.
"""

import os
import uuid
from datetime import date, timedelta

import psycopg
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.configuracao import Configuracao
from app.esquemas.pesquisa_lugar import ResultadoDePesquisa
from app.ia.assistente import AssistenteServico
from app.ia.cliente import UsoDoAssistente
from app.ia.prompts.saida import ConsultaGeografica, SaidaDoAssistente
from app.main import criar_aplicacao
from app.mapas.erros import PrazoDoGoogleMapsEsgotado, RespostaDoGoogleMapsInesperada
from app.mapas.matriz import Matriz
from app.persistencia import Base, registrar_modelos
from app.rotas.assistente import obter_assistente

BANCO = "viagen_auditoria"
PREFIXO = "fluxo119-"
_INICIO = date.today() + timedelta(days=30)  # a criação exige de hoje até hoje + 2 anos
_SEGREDO = "e" * 32
_CHAVE_MAPAS = "chave-de-teste-que-nao-sai"
_CHAVE_OPENAI = "sk-teste-que-nao-sai"


def _garantir_banco() -> None:
    from tests.test_auditoria_persistencia import _garantir_banco as garantir

    garantir()


def _limpar() -> None:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "DELETE FROM usuarios WHERE email LIKE %s",
                (f"{PREFIXO}%",),
            )
            cursor.execute(
                "DELETE FROM lugares WHERE id_google LIKE %s",
                (f"{PREFIXO}%",),
            )


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
        viagen_jwt_segredo=_SEGREDO,
        viagen_jwt_minutos=30,
        openai_api_key=_CHAVE_OPENAI,
        openai_model="modelo-de-teste",
        google_maps_api_key=_CHAVE_MAPAS,
    )


def _semear_lugar(nome: str, latitude: str, longitude: str) -> dict:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        linha = conexao.execute(
            """
            INSERT INTO lugares (id_google, nome_do_lugar, cidade, pais, sigla_do_pais,
                                 latitude, longitude, tipo_busca)
            VALUES (%s, %s, 'Salvador', 'Brasil', 'BR', %s, %s, 'geocodificacao')
            RETURNING id
            """,
            (f"{PREFIXO}{uuid.uuid4().hex}", nome, latitude, longitude),
        ).fetchone()
    return {"id": str(linha[0]), "nome_do_lugar": nome}


def _contar_trajetos(id_do_dia: str) -> int:
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(*)
                FROM trajetos t
                JOIN paradas p ON p.id = t.id_saida
                WHERE p.id_do_dia = %s
                """,
                (id_do_dia,),
            )
            return cursor.fetchone()[0]


def _matriz_mais_curta() -> Matriz:
    matriz = Matriz(3)
    for origem in range(3):
        for destino in range(3):
            if origem != destino:
                matriz.preencher(origem, destino, 5000, 500)
    matriz.preencher(0, 2, 100, 10)
    matriz.preencher(2, 1, 100, 10)
    return matriz


@pytest.fixture
def cliente():
    assert BANCO != "viagen"
    _garantir_banco()
    aplicacao = criar_aplicacao(_configuracao())
    with TestClient(aplicacao) as http:
        yield http
    _limpar()


def _conta(cliente: TestClient, nome: str) -> dict:
    email = f"{PREFIXO}{uuid.uuid4().hex}@exemplo.com"
    cadastro = cliente.post(
        "/auth/registrar",
        json={
            "nome_completo": nome,
            "email": email,
            "senha": "uma-frase-de-exemplo",
            "data_aceite_termos": "2026-11-06T12:00:00Z",
        },
    )
    assert cadastro.status_code == 201, cadastro.text
    corpo = cadastro.json()
    assert "senha" not in corpo
    assert "senha_protegida" not in corpo
    assert _CHAVE_MAPAS not in cadastro.text
    assert _CHAVE_OPENAI not in cadastro.text
    acesso = cliente.post("/auth/login", json={"email": email, "senha": "uma-frase-de-exemplo"})
    assert acesso.status_code == 200, acesso.text
    token = acesso.json()
    assert token["tipo_do_token"] == "Bearer"
    assert "senha_protegida" not in acesso.text
    return {"email": email, "id": corpo["id"], "token": token["token_de_acesso"]}


def _cabecalho(conta: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {conta['token']}"}


def _texto_do_assistente(resposta) -> str:
    return resposta.json()["mensagem_do_assistente"]["texto_da_mensagem"]


def test_colunas_do_orm_coincidem_com_o_esquema():
    _garantir_banco()
    registrar_modelos()
    with psycopg.connect(dbname=BANCO) as conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                """
            )
            banco: dict[str, set[str]] = {}
            for tabela, coluna in cursor.fetchall():
                banco.setdefault(tabela, set()).add(coluna)
    modelo = {
        tabela.name: {coluna.name for coluna in inspect(tabela).columns}
        for tabela in Base.metadata.tables.values()
    }
    assert set(modelo) == set(banco)
    divergencias = {
        nome: {"so_no_modelo": sorted(modelo[nome] - banco[nome]), "so_no_banco": sorted(banco[nome] - modelo[nome])}
        for nome in modelo
        if modelo[nome] != banco[nome]
    }
    assert divergencias == {}


def test_cadastro_login_e_rotas_privadas(cliente: TestClient):
    sem_token = cliente.get("/auth/me")
    assert sem_token.status_code == 401
    assert sem_token.json()["codigo"] == "nao_autenticado"

    conta = _conta(cliente, "Pessoa do fluxo")
    eu = cliente.get("/auth/me", headers=_cabecalho(conta))
    assert eu.status_code == 200
    assert eu.json()["id"] == conta["id"]
    assert eu.json()["email"] == conta["email"]
    assert "senha" not in eu.json()

    repetido = cliente.post(
        "/auth/registrar",
        json={
            "nome_completo": "Outra pessoa",
            "email": conta["email"].upper(),
            "senha": "outra-frase-de-exemplo",
            "data_aceite_termos": "2026-11-06T12:00:00Z",
        },
    )
    assert repetido.status_code == 409
    assert repetido.json()["codigo"] == "conflito"

    senha_errada = cliente.post(
        "/auth/login",
        json={"email": conta["email"], "senha": "senha-incorreta"},
    )
    assert senha_errada.status_code == 401
    assert senha_errada.json()["codigo"] == "credenciais_invalidas"

    invalido = cliente.post(
        f"/usuarios/{conta['id']}/viagens",
        headers=_cabecalho(conta),
        json={
            "local_de_partida": "São Paulo",
            "quantidade_de_dias": 0,
            "quantidade_de_viajantes": 1,
            "data_de_inicio": _INICIO.isoformat(),
            "faixa_de_orcamento": "nao_definido",
        },
    )
    assert invalido.status_code == 422

    ausente = cliente.get(f"/viagens/{uuid.uuid4()}", headers=_cabecalho(conta))
    assert ausente.status_code == 404
    assert ausente.json()["codigo"] == "nao_encontrado"


def test_planejamento_assistente_otimizacao_e_isolamento(cliente: TestClient, monkeypatch):
    conta = _conta(cliente, "Dona da viagem")
    cabecalho = _cabecalho(conta)
    lugares = []
    for nome, latitude, longitude in (
        ("Farol", "-12.970000", "-38.510000"),
        ("Igreja", "-12.980000", "-38.520000"),
        ("Mercado", "-12.960000", "-38.500000"),
    ):
        # AUD-01: não há rota pública de cadastro. Só o servidor grava o catálogo,
        # então o teste semeia a linha direto no banco isolado.
        lugares.append(_semear_lugar(nome, latitude, longitude))

    viagem = cliente.post(
        f"/usuarios/{conta['id']}/viagens",
        headers=cabecalho,
        json={
            "local_de_partida": "São Paulo",
            "quantidade_de_dias": 2,
            "quantidade_de_viajantes": 1,
            "data_de_inicio": _INICIO.isoformat(),
            "faixa_de_orcamento": "nao_definido",
            "meio_de_locomocao": "a_pe",
        },
    )
    assert viagem.status_code == 201, viagem.text
    # Tarefa 9: o cliente antigo ainda envia meio_de_locomocao. O backend aceita e não devolve.
    assert "meio_de_locomocao" not in viagem.json()
    assert "evitar_pedagios" not in viagem.json()
    id_da_viagem = viagem.json()["id"]

    destino = cliente.post(
        f"/viagens/{id_da_viagem}/destinos",
        headers=cabecalho,
        json={"nome_destino": "Salvador", "id_lugar": lugares[0]["id"]},
    )
    assert destino.status_code == 201, destino.text

    proposta = cliente.post(
        f"/viagens/{id_da_viagem}/propostas",
        headers=cabecalho,
        json={"data_inicio": _INICIO.isoformat(), "quantidade_de_dias": 2, "status_exibicao": "rascunho"},
    )
    assert proposta.status_code == 201, proposta.text
    id_da_proposta = proposta.json()["id"]
    assert proposta.json()["atual"] is False

    aprovada = cliente.patch(
        f"/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
        headers=cabecalho,
        json={"status_exibicao": "aprovado"},
    )
    assert aprovada.status_code == 200, aprovada.text
    atual = cliente.put(
        f"/viagens/{id_da_viagem}/propostas/{id_da_proposta}/atual",
        headers=cabecalho,
    )
    assert atual.status_code == 200, atual.text
    assert atual.json()["atual"] is True

    dia = cliente.post(
        f"/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
        headers=cabecalho,
        json={"numero_do_dia": 1, "data_dia": _INICIO.isoformat(), "titulo_do_dia": "Chegada"},
    )
    assert dia.status_code == 201, dia.text
    id_do_dia = dia.json()["id"]

    paradas = []
    for ordem, lugar in enumerate(lugares, start=1):
        parada = cliente.post(
            f"/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
            headers=cabecalho,
            json={
                "ordem_no_dia": ordem,
                "nome_da_parada": lugar["nome_do_lugar"],
                "cidade": "Salvador",
                "pais": "Brasil",
                "id_lugar": lugar["id"],
            },
        )
        assert parada.status_code == 201, parada.text
        paradas.append(parada.json())
    ordens_gravadas = [item["ordem_no_dia"] for item in paradas]

    base = f"/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}"
    cliente.app.state.configuracao.google_maps_api_key = ""
    sem_chave = cliente.post(f"{base}/trajetos/calculo", headers=cabecalho, json={"transporte": "caminhada"})
    assert sem_chave.status_code == 503
    assert sem_chave.json()["codigo"] == "mapas_nao_configurado"
    assert _CHAVE_MAPAS not in sem_chave.text
    assert _contar_trajetos(id_do_dia) == 0
    cliente.app.state.configuracao.google_maps_api_key = _CHAVE_MAPAS

    async def prazo_esgotado(*_args, **_kwargs):
        raise PrazoDoGoogleMapsEsgotado()

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", prazo_esgotado)
    expirado = cliente.post(f"{base}/trajetos/calculo", headers=cabecalho, json={"transporte": "caminhada"})
    assert expirado.status_code == 504
    assert _contar_trajetos(id_do_dia) == 0

    async def resposta_invalida(*_args, **_kwargs):
        raise RespostaDoGoogleMapsInesperada()

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", resposta_invalida)
    invalida = cliente.post(f"{base}/trajetos/calculo", headers=cabecalho, json={"transporte": "caminhada"})
    assert invalida.status_code == 502
    assert _contar_trajetos(id_do_dia) == 0

    chamadas_de_rota = {"total": 0}

    async def medir(*_args, **_kwargs):
        chamadas_de_rota["total"] += 1
        from app.mapas.deslocamento import TrechoMedido

        return [TrechoMedido(400, 300, None), TrechoMedido(400, 300, None)]

    monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)
    calculo = cliente.post(f"{base}/trajetos/calculo", headers=cabecalho, json={"transporte": "caminhada"})
    assert calculo.status_code == 200, calculo.text
    assert len(calculo.json()["trechos"]) == 2
    assert calculo.json()["trechos"][0]["polilinha"] is None
    repetido = cliente.post(f"{base}/trajetos/calculo", headers=cabecalho, json={"transporte": "caminhada"})
    assert repetido.status_code == 200, repetido.text
    assert chamadas_de_rota["total"] == 2
    assert _contar_trajetos(id_do_dia) == 2

    pesquisas = {"total": 0}
    medicoes = {"total": 0}
    vistos: list[str] = []

    async def pesquisar(_configuracao, _pedido):
        pesquisas["total"] += 1
        return [
            ResultadoDePesquisa(
                id_google="places/secreto",
                nome_do_lugar="Casa Real",
                endereco_completo="Pelourinho",
            )
        ]

    async def medir_de_novo(*_args, **_kwargs):
        medicoes["total"] += 1
        raise AssertionError("o deslocamento já gravado não deve chamar o Google")

    async def pedir(_configuracao, *, instrucoes, entrada):
        texto = instrucoes + "\n" + "\n".join(item["content"] for item in entrada)
        vistos.append(texto)
        if len(vistos) == 1:
            consulta = ConsultaGeografica(operacao="nenhuma")
            resposta = "O dia 1 passa por Farol, Igreja e Mercado."
        elif len(vistos) == 2:
            consulta = ConsultaGeografica(
                operacao="pesquisar_lugares",
                categoria="restaurante",
                numero_do_dia=1,
                texto="restaurante",
            )
            resposta = "Restaurante Inventado"
        else:
            consulta = ConsultaGeografica(
                operacao="medir_deslocamento",
                numero_do_dia=1,
            )
            resposta = "O caminho leva 0 segundos."
        return UsoDoAssistente(
            "modelo-de-teste",
            SaidaDoAssistente(texto=resposta, consulta=consulta),
            12,
            0,
            4,
        )

    def fornecer(pedido: Request) -> AssistenteServico:
        return AssistenteServico(
            pedido.app.state.fabrica_de_sessoes,
            pedido.app.state.configuracao,
            solicitar=pedir, modo="legado")

    cliente.app.dependency_overrides[obter_assistente] = fornecer
    monkeypatch.setattr("app.ia.consulta.pesquisar_no_google", pesquisar)
    monkeypatch.setattr("app.ia.consulta.calcular_no_google", medir_de_novo)

    contexto = cliente.post(
        f"/viagens/{id_da_viagem}/assistente",
        headers=cabecalho,
        json={"texto": "O que já está no dia 1?"},
    )
    assert contexto.status_code == 201, contexto.text
    assert "Farol" in _texto_do_assistente(contexto)
    assert contexto.json()["geracao"]["id_proposta_gerada"] is None
    assert contexto.json()["plano"]["executada"] is False
    # AUD-16: a fala do assistente foi gravada pelo servidor e não há rota pública para forjá-la.
    id_da_conversa = contexto.json()["conversa"]["id"]
    caminho_das_mensagens = f"/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens"
    gravadas = cliente.get(caminho_das_mensagens, headers=cabecalho)
    assert gravadas.status_code == 200, gravadas.text
    assert "assistente" in {mensagem["quem_escreveu"] for mensagem in gravadas.json()}
    forjada = cliente.post(
        caminho_das_mensagens,
        headers=cabecalho,
        json={"quem_escreveu": "assistente", "texto_da_mensagem": "forjada"},
    )
    assert forjada.status_code == 405
    assert "Salvador" in vistos[0]
    assert "Farol" in vistos[0]
    assert pesquisas["total"] == 0
    assert medicoes["total"] == 0

    lugares_lidos = cliente.post(
        f"/viagens/{id_da_viagem}/assistente",
        headers=cabecalho,
        json={"texto": "Indique um restaurante perto do Farol."},
    )
    assert lugares_lidos.status_code == 201, lugares_lidos.text
    texto_dos_lugares = _texto_do_assistente(lugares_lidos)
    assert "Casa Real" in texto_dos_lugares
    assert "Restaurante Inventado" not in texto_dos_lugares
    assert "places/secreto" not in lugares_lidos.text
    assert "não foram gravados" in texto_dos_lugares
    assert "não foi gravada" in " ".join(lugares_lidos.json()["avisos"])
    assert lugares_lidos.json()["geracao"]["id_proposta_gerada"] is None
    assert pesquisas["total"] == 1

    deslocamento = cliente.post(
        f"/viagens/{id_da_viagem}/assistente",
        headers=cabecalho,
        json={"texto": "Quanto tempo de caminhada o dia já tem?"},
    )
    assert deslocamento.status_code == 201, deslocamento.text
    texto_do_deslocamento = _texto_do_assistente(deslocamento)
    assert "800 metros" in texto_do_deslocamento
    assert "600 segundos" in texto_do_deslocamento
    assert "já gravado" in texto_do_deslocamento
    assert "O caminho leva 0 segundos." not in texto_do_deslocamento
    assert medicoes["total"] == 0

    async def matriz(*_args, **_kwargs):
        return _matriz_mais_curta()

    monkeypatch.setattr("app.servicos.otimizacao.calcular_matriz_no_google", matriz)
    ordem = cliente.post(f"{base}/otimizacao", headers=cabecalho, json={"transporte": "caminhada"})
    assert ordem.status_code == 200, ordem.text
    corpo = ordem.json()
    assert corpo["adequada"] is False
    assert [item["nome_da_parada"] for item in corpo["ordem_atual"]] == ["Farol", "Igreja", "Mercado"]
    assert [item["nome_da_parada"] for item in corpo["ordem_sugerida"]] == ["Farol", "Mercado", "Igreja"]
    assert corpo["diferenca_tempo_em_segundos"] == 980
    assert corpo["diferenca_distancia_em_metros"] == 9800
    assert _CHAVE_MAPAS not in ordem.text

    persistidas = cliente.get(f"{base}/paradas", headers=cabecalho)
    assert persistidas.status_code == 200
    assert [item["ordem_no_dia"] for item in persistidas.json()] == ordens_gravadas
    assert [item["id"] for item in persistidas.json()] == [item["id"] for item in paradas]
    assert _contar_trajetos(id_do_dia) == 2

    outra = _conta(cliente, "Outra conta")
    bloqueio = cliente.get(f"/viagens/{id_da_viagem}", headers=_cabecalho(outra))
    assert bloqueio.status_code == 404
    assert bloqueio.json()["codigo"] == "nao_encontrado"
    parada_alheia = cliente.post(
        f"{base}/paradas",
        headers=_cabecalho(outra),
        json={
            "ordem_no_dia": 4,
            "nome_da_parada": "Invasão",
            "cidade": "Salvador",
            "pais": "Brasil",
        },
    )
    assert parada_alheia.status_code == 404
    otimizacao_alheia = cliente.post(
        f"{base}/otimizacao",
        headers=_cabecalho(outra),
        json={"transporte": "caminhada"},
    )
    assert otimizacao_alheia.status_code == 404
    ainda = cliente.get(f"{base}/paradas", headers=cabecalho)
    assert [item["nome_da_parada"] for item in ainda.json()] == ["Farol", "Igreja", "Mercado"]
