"""Lote E (contas e sessão) ponta a ponta, no banco isolado `viagen_auditoria`.

Cobre: claims do token (ver/iss/aud/jti), `POST /auth/logout`, `POST /auth/senha`, troca de e-mail com
senha atual, `DELETE /usuarios/{id}` (com a contagem das 18 tabelas) e o aceite dos termos (hora do
servidor, versão vigente, compatibilidade com o corpo do FE antigo). OpenAI e Google não são chamados.
Cada teste só mexe nas contas com o prefixo `lote-e-`.
"""

import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.configuracao import Configuracao
from app.main import criar_aplicacao
from app.tokens import criar_token_de_acesso

BANCO = "viagen_auditoria"
PREFIXO = "lote-e-"
_SEGREDO = "e" * 32
SENHA = "uma-frase-segura-do-lote-e"
VERSAO = "2026-11-17.1"


def _configuracao(**extras) -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome=BANCO,
        viagen_banco_usuario=os.environ.get("USER", ""),
        viagen_banco_senha="",
        viagen_jwt_segredo=_SEGREDO,
        **extras,
    )


def _limpar() -> None:
    with psycopg.connect(dbname=BANCO, autocommit=True) as conexao:
        conexao.execute("DELETE FROM usuarios WHERE email ILIKE %s", (f"{PREFIXO}%",))
        conexao.execute("DELETE FROM lugares WHERE id_google LIKE %s", (f"{PREFIXO}%",))


@pytest.fixture
def cliente():
    assert BANCO != "viagen"
    from tests.test_auditoria_persistencia import _garantir_banco

    _garantir_banco()
    _limpar()
    configuracao = _configuracao()
    with TestClient(criar_aplicacao(configuracao)) as http:
        http.configuracao = configuracao
        yield http
    _limpar()


def _email() -> str:
    return f"{PREFIXO}{uuid.uuid4().hex[:12]}@exemplo.com"


def _corpo(email: str, **extras) -> dict:
    return {"nome_completo": "Pessoa do Lote E", "email": email, "senha": SENHA, "aceitou_termos": True, **extras}


def _abrir(cliente, email: str | None = None) -> dict:
    """Cadastra e entra. Devolve email, id, token e o cabeçalho."""

    email = email or _email()
    criada = cliente.post("/auth/registrar", json=_corpo(email))
    assert criada.status_code == 201, criada.text
    return {"email": email, "id": criada.json()["id"], **_entrar(cliente, email)}


def _entrar(cliente, email: str, senha: str = SENHA) -> dict:
    resposta = cliente.post("/auth/login", json={"email": email, "senha": senha})
    assert resposta.status_code == 200, resposta.text
    token = resposta.json()["token_de_acesso"]
    return {"token": token, "h": {"Authorization": f"Bearer {token}"}}


def _consulta(sql: str, *parametros):
    with psycopg.connect(dbname=BANCO) as conexao:
        return conexao.execute(sql, parametros).fetchall()


# -- termos (AUD-13, B1, R2, R3) ---------------------------------------------------------------


def test_cadastro_com_o_corpo_exato_do_fe_antigo_continua_funcionando(cliente):
    enviado = datetime.now(timezone.utc) - timedelta(hours=3)
    corpo = {
        "nome_completo": "Pessoa do Lote E",
        "email": _email(),
        "senha": SENHA,
        "data_aceite_termos": enviado.isoformat(),  # só isto, como o FE atual
    }

    resposta = cliente.post("/auth/registrar", json=corpo)

    assert resposta.status_code == 201, resposta.text
    gravado = _consulta("SELECT data_aceite_termos, versao_dos_termos FROM usuarios WHERE email = %s", corpo["email"])[0]
    assert gravado[0] > enviado + timedelta(hours=2)  # a hora é a do servidor; a enviada é ignorada
    assert gravado[1] == VERSAO
    assert resposta.json()["versao_dos_termos"] == VERSAO


def test_aceite_exige_aceitou_termos_ou_data_e_recusa_false(cliente):
    sem = {"nome_completo": "Pessoa", "email": _email(), "senha": SENHA}
    falso = {**sem, "aceitou_termos": False}

    ausente = cliente.post("/auth/registrar", json=sem)
    recusado = cliente.post("/auth/registrar", json=falso)
    assert ausente.status_code == 422 and recusado.status_code == 422
    assert [c["campo"] for c in ausente.json()["campos"]] == ["aceitou_termos"]  # O1: o campo certo
    assert [c["campo"] for c in recusado.json()["campos"]] == ["aceitou_termos"]
    assert cliente.post("/auth/registrar", json={**sem, "aceitou_termos": True}).status_code == 201


def test_versao_dos_termos_desatualizada_e_422_e_a_vigente_passa(cliente):
    velha = cliente.post("/auth/registrar", json=_corpo(_email(), versao_dos_termos="2020-01-01"))
    boa = cliente.post("/auth/registrar", json=_corpo(_email(), versao_dos_termos=VERSAO))
    invalida = cliente.post("/auth/registrar", json=_corpo(_email(), versao_dos_termos="com espaço"))

    assert velha.status_code == 422
    assert velha.json()["codigo"] == "dados_invalidos"
    assert [c["campo"] for c in velha.json()["campos"]] == ["versao_dos_termos"]
    assert boa.status_code == 201
    assert invalida.status_code == 422


def test_cadastro_novo_nunca_grava_legado(cliente):
    """R3: o padrão 'legado' do banco é só para contas antigas e para o código antigo."""

    por_aceite = cliente.post("/auth/registrar", json=_corpo(_email()))
    por_data = cliente.post(
        "/auth/registrar",
        json={"nome_completo": "P", "email": _email(), "senha": SENHA, "data_aceite_termos": "2026-11-17T10:00:00Z"},
    )
    explicita = cliente.post("/auth/registrar", json=_corpo(_email(), versao_dos_termos=VERSAO))
    por_usuarios = cliente.post("/usuarios", json=_corpo(_email()))

    assert [r.status_code for r in (por_aceite, por_data, explicita, por_usuarios)] == [201] * 4
    versoes = _consulta("SELECT versao_dos_termos FROM usuarios WHERE email LIKE %s", f"{PREFIXO}%")
    assert versoes and {v[0] for v in versoes} == {VERSAO}


# -- token (AUD-06) --------------------------------------------------------------------------


def test_token_traz_ver_iss_aud_jti_e_jti_muda_a_cada_login(cliente):
    conta = _abrir(cliente)
    outro = _entrar(cliente, conta["email"])
    claims = jwt.decode(
        conta["token"], _SEGREDO, algorithms=["HS256"], audience="viagen-bff", issuer="viagen-api"
    )

    assert set(claims) == {"sub", "iat", "exp", "ver", "iss", "aud", "jti"}
    assert claims["ver"] == 0 and claims["sub"] == conta["id"]
    assert jwt.decode(outro["token"], _SEGREDO, algorithms=["HS256"], audience="viagen-bff")["jti"] != claims["jti"]


def test_token_sem_os_claims_novos_ou_com_emissor_errado_e_401(cliente):
    conta = _abrir(cliente)
    agora = datetime.now(timezone.utc)
    base = {"sub": conta["id"], "iat": agora, "exp": agora + timedelta(minutes=5)}
    completo = {**base, "ver": 0, "iss": "viagen-api", "aud": "viagen-bff", "jti": "x"}

    def codigo(conteudo: dict) -> int:
        token = jwt.encode(conteudo, _SEGREDO, algorithm="HS256")
        return cliente.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code

    assert codigo(completo) == 200
    assert codigo(base) == 401  # token da versão anterior à do lote
    for faltando in ("ver", "iss", "aud", "jti"):
        assert codigo({k: v for k, v in completo.items() if k != faltando}) == 401, faltando
    assert codigo({**completo, "iss": "outro"}) == 401
    assert codigo({**completo, "aud": "outro"}) == 401
    assert codigo({**completo, "ver": 1}) == 401  # versão que não é a da conta
    assert codigo({**completo, "ver": "0"}) == 401
    assert codigo({**completo, "ver": True}) == 401


def test_token_antigo_sem_claims_so_cai_pela_versao_em_qualquer_rota(cliente):
    conta = _abrir(cliente)
    assert cliente.get(f"/usuarios/{conta['id']}", headers=conta["h"]).status_code == 200
    assert cliente.post("/auth/logout", headers=conta["h"]).status_code == 204

    for rota in ("/auth/me", f"/usuarios/{conta['id']}", f"/usuarios/{conta['id']}/viagens", f"/usuarios/{conta['id']}/preferencias"):
        assert cliente.get(rota, headers=conta["h"]).status_code == 401, rota


# -- logout (AUD-06) -------------------------------------------------------------------------


def test_logout_derruba_todas_as_sessoes_da_conta_e_um_novo_login_funciona(cliente):
    conta = _abrir(cliente)
    outra_sessao = _entrar(cliente, conta["email"])

    saida = cliente.post("/auth/logout", headers=conta["h"])

    assert saida.status_code == 204 and saida.content == b""
    assert cliente.get("/auth/me", headers=conta["h"]).status_code == 401
    assert cliente.get("/auth/me", headers=outra_sessao["h"]).status_code == 401
    assert cliente.post("/auth/logout", headers=conta["h"]).status_code == 401  # já inválido
    assert _consulta("SELECT versao_do_token FROM usuarios WHERE id = %s", conta["id"]) == [(1,)]
    novo = _entrar(cliente, conta["email"])
    assert cliente.get("/auth/me", headers=novo["h"]).status_code == 200
    assert jwt.decode(novo["token"], _SEGREDO, algorithms=["HS256"], audience="viagen-bff")["ver"] == 1


def test_logout_nao_afeta_outra_conta(cliente):
    a, b = _abrir(cliente), _abrir(cliente)

    cliente.post("/auth/logout", headers=a["h"])

    assert cliente.get("/auth/me", headers=b["h"]).status_code == 200


def test_logout_sem_token_e_401(cliente):
    assert cliente.post("/auth/logout").status_code == 401


# -- troca de senha (AUD-04) -----------------------------------------------------------------


def test_troca_de_senha_derruba_as_outras_sessoes_e_devolve_token_novo(cliente, caplog):
    conta = _abrir(cliente)
    outra = _entrar(cliente, conta["email"])
    nova = "outra-frase-segura-do-lote-e"

    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        resposta = cliente.post("/auth/senha", headers=conta["h"], json={"senha_atual": SENHA, "senha_nova": nova})

    assert resposta.status_code == 200, resposta.text
    corpo = resposta.json()
    assert corpo["tipo_do_token"] == "Bearer" and corpo["expira_em"] == 1800 and corpo["usuario"]["id"] == conta["id"]
    assert "senha" not in str(corpo)
    token_novo = {"Authorization": f"Bearer {corpo['token_de_acesso']}"}
    assert jwt.decode(corpo["token_de_acesso"], _SEGREDO, algorithms=["HS256"], audience="viagen-bff")["ver"] == 1
    assert cliente.get("/auth/me", headers=token_novo).status_code == 200  # a sessão atual continua
    assert cliente.get("/auth/me", headers=conta["h"]).status_code == 401
    assert cliente.get("/auth/me", headers=outra["h"]).status_code == 401
    assert _consulta("SELECT versao_do_token FROM usuarios WHERE id = %s", conta["id"]) == [(1,)]
    assert cliente.post("/auth/login", json={"email": conta["email"], "senha": SENHA}).status_code == 401
    assert cliente.post("/auth/login", json={"email": conta["email"], "senha": nova}).status_code == 200
    textos = " ".join(r.getMessage() for r in caplog.records)
    assert "senha_alterada" in textos and nova not in textos and SENHA not in textos and conta["email"] not in textos


def test_troca_de_senha_recusa_atual_errada_fraca_e_igual(cliente):
    conta = _abrir(cliente)

    errada = cliente.post("/auth/senha", headers=conta["h"], json={"senha_atual": "nao-e-esta-senha", "senha_nova": "outra-frase-segura-123"})
    fraca = cliente.post("/auth/senha", headers=conta["h"], json={"senha_atual": SENHA, "senha_nova": "12345678"})
    igual = cliente.post("/auth/senha", headers=conta["h"], json={"senha_atual": SENHA, "senha_nova": SENHA})
    curta = cliente.post("/auth/senha", headers=conta["h"], json={"senha_atual": SENHA, "senha_nova": "curta"})
    sem_campo = cliente.post("/auth/senha", headers=conta["h"], json={"senha_nova": "outra-frase-segura-123"})

    assert errada.status_code == 403 and errada.json()["codigo"] == "senha_atual_incorreta"
    assert [r.status_code for r in (fraca, igual, curta, sem_campo)] == [422] * 4
    assert fraca.json()["campos"][0]["campo"] == "senha_nova"
    assert igual.json()["campos"][0]["campo"] == "senha_nova"
    assert cliente.get("/auth/me", headers=conta["h"]).status_code == 200  # nada mudou
    assert _consulta("SELECT versao_do_token FROM usuarios WHERE id = %s", conta["id"]) == [(0,)]
    assert cliente.post("/auth/senha", json={"senha_atual": SENHA, "senha_nova": "outra-frase-segura-123"}).status_code == 401


def test_senha_atual_errada_repetida_vira_429_com_retry_after_e_nao_e_401(cliente):
    conta = _abrir(cliente)
    corpo = {"senha_atual": "nao-e-esta-senha", "senha_nova": "outra-frase-segura-123"}

    codigos = [cliente.post("/auth/senha", headers=conta["h"], json=corpo).status_code for _ in range(5)]
    bloqueada = cliente.post("/auth/senha", headers=conta["h"], json=corpo)

    assert codigos == [403] * 5  # nunca 401: o BFF não apaga a sessão por isso
    assert bloqueada.status_code == 429
    assert int(bloqueada.headers["Retry-After"]) >= 1
    assert cliente.get("/auth/me", headers=conta["h"]).status_code == 200


# -- troca de e-mail (R5) --------------------------------------------------------------------


def test_troca_de_email_exige_a_senha_atual(cliente, caplog):
    conta = _abrir(cliente)
    novo = _email()

    sem = cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json={"email": novo})
    errada = cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json={"email": novo, "senha_atual": "nao-e-esta"})
    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        certa = cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json={"email": novo, "senha_atual": SENHA})

    assert sem.status_code == 422 and [c["campo"] for c in sem.json()["campos"]] == ["senha_atual"]
    assert errada.status_code == 403 and errada.json()["codigo"] == "senha_atual_incorreta"
    assert certa.status_code == 200 and certa.json()["email"] == novo
    assert "senha_atual" not in certa.json() and "senha" not in str(certa.json())
    # T14-38 (Etapa 5): trocar o e-mail derruba as outras sessões, como a troca de senha. O token antigo cai
    # (versão subiu) e a resposta traz o token da sessão atual, que continua válido.
    assert cliente.get("/auth/me", headers=conta["h"]).status_code == 401
    novo_cabecalho = {"Authorization": f"Bearer {certa.json()['token_de_acesso']}"}
    assert certa.json()["tipo_do_token"] == "Bearer" and certa.json()["expira_em"] > 0
    assert cliente.get("/auth/me", headers=novo_cabecalho).status_code == 200
    assert cliente.post("/auth/login", json={"email": novo, "senha": SENHA}).status_code == 200
    assert _consulta("SELECT versao_do_token FROM usuarios WHERE id = %s", conta["id"]) == [(1,)]
    textos = " ".join(r.getMessage() for r in caplog.records)
    assert "email_alterado" in textos and novo not in textos and conta["email"] not in textos


def test_senha_e_conferida_antes_do_conflito_de_email(cliente):
    dona = _abrir(cliente)
    outra = _abrir(cliente)

    errada = cliente.patch(f"/usuarios/{dona['id']}", headers=dona["h"], json={"email": outra["email"], "senha_atual": "nao-e-esta"})
    sem = cliente.patch(f"/usuarios/{dona['id']}", headers=dona["h"], json={"email": outra["email"]})
    certa = cliente.patch(f"/usuarios/{dona['id']}", headers=dona["h"], json={"email": outra["email"], "senha_atual": SENHA})

    assert errada.status_code == 403  # nunca 409: não revela que o e-mail está em uso
    assert sem.status_code == 422
    assert certa.status_code == 409 and certa.json()["codigo"] == "conflito"


def test_senha_errada_na_troca_de_email_conta_no_limitador(cliente):
    conta = _abrir(cliente)
    corpo = {"email": _email(), "senha_atual": "nao-e-esta"}

    codigos = [cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json=corpo).status_code for _ in range(5)]

    assert codigos == [403] * 5
    assert cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json=corpo).status_code == 429


def test_perfil_sem_trocar_o_email_nao_pede_senha(cliente):
    conta = _abrir(cliente)

    nome = cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json={"nome_completo": "Outro Nome"})
    mesmo = cliente.patch(f"/usuarios/{conta['id']}", headers=conta["h"], json={"email": conta["email"].upper()})

    assert nome.status_code == 200 and nome.json()["nome_completo"] == "Outro Nome"
    assert mesmo.status_code == 200  # e-mail igual ao atual: sem senha e sem 409


# -- exclusão (AUD-33) -----------------------------------------------------------------------

_TABELAS = [
    "usuarios", "preferencias", "notificacoes", "configuracoes", "lugares", "viagens", "destinos",
    "pontos_destino", "propostas", "dias_roteiro", "paradas", "trajetos", "conversas", "mensagens",
    "geracoes", "chamadas_ia", "avisos_roteiro", "confirmacoes",
    "trechos_da_hospedagem",
]


def _contagens() -> dict[str, int]:
    from app.persistencia import Base, registrar_modelos

    registrar_modelos()
    assert set(Base.metadata.tables) == set(_TABELAS), "o ORM e a lista das 19 tabelas divergem; atualize o teste"
    with psycopg.connect(dbname=BANCO) as conexao:
        atuais = {
            linha[0]
            for linha in conexao.execute(
                "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
            )
        }
        assert atuais == set(_TABELAS), "a lista das 19 tabelas mudou; atualize o teste"
        return {t: conexao.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in _TABELAS}


def _semear_a_conta(id_do_usuario: str) -> None:
    """Uma linha em cada uma das 17 tabelas que dependem da conta, mais um lugar do catálogo."""

    with psycopg.connect(dbname=BANCO, autocommit=True) as c:
        def um(sql: str, *p):
            return c.execute(sql, p).fetchone()[0]

        c.execute("INSERT INTO preferencias (id_do_usuario) VALUES (%s)", (id_do_usuario,))
        c.execute("INSERT INTO notificacoes (id_do_usuario) VALUES (%s)", (id_do_usuario,))
        c.execute("INSERT INTO configuracoes (id_do_usuario) VALUES (%s)", (id_do_usuario,))
        lugar = um(
            "INSERT INTO lugares (id_google, nome_do_lugar, tipo_busca) VALUES (%s, 'Lugar', 'geocodificacao') RETURNING id",
            f"{PREFIXO}{uuid.uuid4().hex}",
        )
        viagem = um(
            "INSERT INTO viagens (id_do_usuario, local_de_partida, quantidade_de_dias, quantidade_de_viajantes, "
            "data_de_inicio, faixa_de_orcamento) VALUES (%s, 'Casa', 2, 1, current_date + 30, 'nao_definido') RETURNING id",
            id_do_usuario,
        )
        destino = um(
            "INSERT INTO destinos (id_da_viagem, ordem_do_destino, nome_destino, id_lugar) VALUES (%s, 1, 'Paris', %s) RETURNING id",
            viagem, lugar,
        )
        c.execute("INSERT INTO pontos_destino (id_do_destino, ordem, nome, id_google) VALUES (%s, 1, 'Ponto', 'g')", (destino,))
        proposta = um(
            "INSERT INTO propostas (id_da_viagem, numero_da_proposta, data_inicio, quantidade_de_dias) "
            "VALUES (%s, 1, current_date + 30, 2) RETURNING id",
            viagem,
        )
        dia = um(
            "INSERT INTO dias_roteiro (id_proposta, numero_do_dia, data_dia) VALUES (%s, 1, current_date + 30) RETURNING id",
            proposta,
        )
        paradas = [
            um(
                "INSERT INTO paradas (id_do_dia, ordem_no_dia, nome_da_parada, cidade, pais, id_lugar) "
                "VALUES (%s, %s, 'Parada', 'Paris', 'França', %s) RETURNING id",
                dia, ordem, lugar,
            )
            for ordem in (1, 2)
        ]
        c.execute("INSERT INTO trajetos (id_saida, id_chegada) VALUES (%s, %s)", (paradas[0], paradas[1]))
        c.execute(
            "INSERT INTO trechos_da_hospedagem (id_do_dia, papel, id_parada, id_lugar, tipo_do_ponto) "
            "VALUES (%s, 'ida', %s, %s, 'hospedagem')",
            (dia, paradas[0], lugar),
        )
        conversa = um("INSERT INTO conversas (id_da_viagem) VALUES (%s) RETURNING id", viagem)
        mensagem = um(
            "INSERT INTO mensagens (id_da_conversa, ordem_da_mensagem, quem_escreveu, texto_da_mensagem) "
            "VALUES (%s, 1, 'usuario', 'oi') RETURNING id",
            conversa,
        )
        geracao = um(
            "INSERT INTO geracoes (id_da_viagem, origem, id_mensagem) VALUES (%s, 'ajuste_do_assistente', %s) RETURNING id",
            viagem, mensagem,
        )
        chamada = um(
            "INSERT INTO chamadas_ia (id_geracao, ordem_da_chamada, fornecedor, modelo, motivo, resultado, data_inicio) "
            "VALUES (%s, 1, 'teste', 'modelo', 'gerar_roteiro', 'concluida', now()) RETURNING id",
            geracao,
        )
        c.execute(
            "INSERT INTO avisos_roteiro (id_proposta, id_chamada, conferencia, decisao, problema, mensagem) "
            "VALUES (%s, %s, 'formato', 'nao_mostrar', 'p', 'm')",
            (proposta, chamada),
        )
        c.execute(
            "INSERT INTO confirmacoes (id_do_usuario, id_da_viagem, id_proposta, id_geracao, tipo, entidade, referencia, "
            "explicacao, estado) VALUES (%s, %s, %s, %s, 'adicionar_parada', 'parada', 'r', 'e', 'x')",
            (id_do_usuario, viagem, proposta, geracao),
        )


def test_exclusao_remove_tudo_da_conta_e_deixa_o_resto_intacto(cliente, caplog):
    dona = _abrir(cliente)
    outra = _abrir(cliente)
    _semear_a_conta(outra["id"])  # outra conta, completa: tem que sobreviver
    antes = _contagens()
    _semear_a_conta(dona["id"])
    com_a_dona = _contagens()
    sessao_extra = _entrar(cliente, dona["email"])

    # a semeadura pôs 1 linha em cada tabela dependente (2 paradas) e 1 lugar no catálogo
    assert {t: com_a_dona[t] - antes[t] for t in _TABELAS if t != "usuarios"} == {
        **{t: 1 for t in _TABELAS if t != "usuarios"},
        "paradas": 2,
    }
    assert com_a_dona["usuarios"] == antes["usuarios"]

    with caplog.at_level(logging.WARNING, logger="viagen.seguranca"):
        resposta = cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json={"senha_atual": SENHA})

    assert resposta.status_code == 204 and resposta.content == b""
    depois = _contagens()
    assert depois["lugares"] == com_a_dona["lugares"], "o catálogo de lugares não pode perder linha"
    for tabela in _TABELAS:
        if tabela not in ("usuarios", "lugares"):
            assert depois[tabela] == antes[tabela], tabela  # tudo o que era da dona sumiu, o resto ficou
    assert depois["usuarios"] == antes["usuarios"] - 1
    # a dona: sem conta, sem sessão (token ou login)
    assert _consulta("SELECT count(*) FROM usuarios WHERE id = %s", dona["id"]) == [(0,)]
    assert cliente.get("/auth/me", headers=dona["h"]).status_code == 401
    assert cliente.get("/auth/me", headers=sessao_extra["h"]).status_code == 401
    assert cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json={"senha_atual": SENHA}).status_code == 401
    assert cliente.post("/auth/login", json={"email": dona["email"], "senha": SENHA}).status_code == 401
    # a outra conta continua completa e funcionando
    assert cliente.get("/auth/me", headers=outra["h"]).status_code == 200
    assert _consulta("SELECT count(*) FROM viagens WHERE id_do_usuario = %s", outra["id"]) == [(1,)]
    textos = " ".join(r.getMessage() for r in caplog.records)
    assert "conta_excluida" in textos and dona["email"] not in textos and SENHA not in textos


def test_exclusao_recusa_sem_corpo_senha_errada_e_conta_alheia(cliente):
    dona = _abrir(cliente)
    outra = _abrir(cliente)
    _semear_a_conta(dona["id"])
    antes = _contagens()

    sem_corpo = cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"])
    corpo_vazio = cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json={})
    errada = cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json={"senha_atual": "nao-e-esta"})
    alheia = cliente.request("DELETE", f"/usuarios/{outra['id']}", headers=dona["h"], json={"senha_atual": SENHA})
    sem_token = cliente.request("DELETE", f"/usuarios/{dona['id']}", json={"senha_atual": SENHA})

    assert sem_corpo.status_code == 422 and corpo_vazio.status_code == 422
    assert errada.status_code == 403 and errada.json()["codigo"] == "senha_atual_incorreta"
    assert alheia.status_code == 404  # R4: como as outras rotas; o 403 é só da senha
    assert sem_token.status_code == 401
    assert _contagens() == antes
    assert cliente.get("/auth/me", headers=outra["h"]).status_code == 200


def test_exclusao_com_senha_errada_repetida_vira_429(cliente):
    dona = _abrir(cliente)
    corpo = {"senha_atual": "nao-e-esta"}

    codigos = [cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json=corpo).status_code for _ in range(5)]

    assert codigos == [403] * 5
    assert cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json=corpo).status_code == 429
    assert _consulta("SELECT count(*) FROM usuarios WHERE id = %s", dona["id"]) == [(1,)]


def test_conta_de_outra_pessoa_nao_vira_senha_errada_para_o_limitador(cliente):
    """Alvo alheio responde 404 sem conferir a senha e sem contar falha."""

    dona = _abrir(cliente)
    outra = _abrir(cliente)

    codigos = [
        cliente.request("DELETE", f"/usuarios/{outra['id']}", headers=dona["h"], json={"senha_atual": "x"}).status_code
        for _ in range(8)
    ]

    assert codigos == [404] * 8
    assert cliente.request("DELETE", f"/usuarios/{dona['id']}", headers=dona["h"], json={"senha_atual": "errada"}).status_code == 403
