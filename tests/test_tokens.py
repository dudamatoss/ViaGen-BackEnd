"""Token de acesso, sem banco."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.autenticacao import obter_usuario_atual
from app.configuracao import Configuracao
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.main import criar_aplicacao
from app.tokens import TokenInvalido, criar_token_de_acesso, ler_id_do_usuario

_SEGREDO = "a" * 32
_OUTRO = "b" * 32


def _configuracao(segredo: str = _SEGREDO, **alteracoes) -> Configuracao:
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "",
        "viagen_jwt_segredo": segredo,
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def test_token_valido_devolve_o_id_assinado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(identificador, configuracao)

    assert ler_id_do_usuario(token, configuracao) == identificador
    assert _SEGREDO not in token


def test_token_adulterado_ou_com_outro_segredo_e_recusado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(identificador, configuracao)
    adulterado = token[:-1] + ("a" if token[-1] != "a" else "b")

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(adulterado, configuracao)
    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, _configuracao(_OUTRO))
    with pytest.raises(TokenInvalido):
        ler_id_do_usuario("", configuracao)


def test_token_expirado_e_recusado():
    identificador = uuid.uuid4()
    configuracao = _configuracao()
    token = criar_token_de_acesso(
        identificador,
        configuracao,
        agora=datetime.now(timezone.utc) - timedelta(minutes=31),
    )

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, configuracao)


def test_identificador_que_nao_e_uuid_e_recusado():
    configuracao = _configuracao()
    agora = datetime.now(timezone.utc)
    token = jwt.encode(
        {"sub": "conta", "iat": agora, "exp": agora + timedelta(minutes=30)},
        _SEGREDO,
        algorithm="HS256",
    )

    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(token, configuracao)


def test_segredo_ausente_nao_assina():
    with pytest.raises(TokenInvalido):
        criar_token_de_acesso(uuid.uuid4(), _configuracao(""))


def _aplicacao_com_conta(identificador: uuid.UUID, versao_da_conta: int = 0):
    """App com uma rota atrás de `obter_usuario_atual` e a conta simulada (sem banco)."""

    from unittest.mock import AsyncMock

    from app.esquemas.usuario import UsuarioSaida
    from app.servicos.usuario import obter_servico_de_usuario

    aplicacao = criar_aplicacao(_configuracao())
    instante = datetime(2026, 11, 3, 19, 0, tzinfo=timezone.utc)
    servico = AsyncMock()
    servico.buscar_autenticado.return_value = UsuarioSaida(
        id=identificador, nome_completo="P", email="p@exemplo.com", telefone=None, pais_onde_mora=None,
        caminho_da_foto=None, data_aceite_termos=instante, data_criacao=instante, data_atualizacao=instante,
        versao_do_token=versao_da_conta,
    )
    aplicacao.dependency_overrides[obter_servico_de_usuario] = lambda: servico

    @aplicacao.get("/quem-pede-teste")
    def ver(usuario=Depends(obter_usuario_atual)) -> dict[str, str]:
        return {"id": str(usuario.id)}

    return aplicacao


def test_dependencia_entrega_o_id_e_recusa_o_token_ruim():
    identificador = uuid.uuid4()
    aplicacao = _aplicacao_com_conta(identificador)

    token = criar_token_de_acesso(identificador, aplicacao.state.configuracao)
    with TestClient(aplicacao) as cliente:
        ausente = cliente.get("/quem-pede-teste")
        invalido = cliente.get("/quem-pede-teste", headers={"Authorization": "Bearer token-ruim"})
        valido = cliente.get("/quem-pede-teste", headers={"Authorization": f"Bearer {token}"})

    assert ausente.status_code == 401
    assert ausente.json()["codigo"] == "nao_autenticado"
    assert ausente.json()["mensagem"] == MENSAGEM_NAO_AUTENTICADO
    assert ausente.headers["www-authenticate"] == "Bearer"
    assert "token-ruim" not in invalido.text
    assert invalido.status_code == 401
    assert invalido.headers["www-authenticate"] == "Bearer"
    assert valido.status_code == 200
    assert valido.json() == {"id": str(identificador)}


def test_versao_do_token_diferente_da_da_conta_e_401_sem_banco():
    identificador = uuid.uuid4()
    aplicacao = _aplicacao_com_conta(identificador, versao_da_conta=2)

    def chamar(versao: int) -> int:
        token = criar_token_de_acesso(identificador, aplicacao.state.configuracao, versao=versao)
        with TestClient(aplicacao) as cliente:
            return cliente.get("/quem-pede-teste", headers={"Authorization": f"Bearer {token}"}).status_code

    assert chamar(2) == 200
    assert chamar(1) == 401  # revogado
    assert chamar(3) == 401


def test_nenhuma_rota_autentica_sem_conferir_a_versao():
    """R2: o token só chega à rota por `obter_usuario_atual`, que confere `ver`.

    Percorre as dependências de toda rota da aplicação: quem usa a leitura crua dos claims
    (`_obter_dados_do_token`) precisa ter `obter_usuario_atual` na mesma rota.
    """

    from app import autenticacao

    assert not hasattr(autenticacao, "obter_id_do_solicitante")
    aplicacao = criar_aplicacao(_configuracao())

    def chamadas(dependente) -> set:
        achadas = {dependente.call}
        for filha in dependente.dependencies:
            achadas |= chamadas(filha)
        return achadas

    def coletar(rotas) -> list:
        achadas = []
        for rota in rotas:
            if hasattr(rota, "original_router"):
                achadas += coletar(rota.original_router.routes)
            elif hasattr(rota, "dependant"):
                achadas.append(rota)
        return achadas

    protegidas = 0
    rotas = coletar(aplicacao.routes)
    assert len(rotas) > 20
    for rota in rotas:
        usadas = chamadas(rota.dependant)
        if autenticacao._obter_dados_do_token in usadas:
            protegidas += 1
            assert autenticacao.obter_usuario_atual in usadas, rota.path
    assert protegidas > 20  # o teste não é vazio: as rotas protegidas realmente passam por aqui


# Toda função que lê os claims sem conferir `ver` (O10 inclui `ler_id_do_usuario`).
_LEITORES_DE_CLAIMS = ("_obter_dados_do_token", "ler_token(", "ler_id_do_usuario(")


def test_codigo_da_aplicacao_so_le_claims_em_autenticacao():
    from pathlib import Path

    raiz = Path(__file__).resolve().parents[1] / "app"
    usos = [
        str(arquivo.relative_to(raiz))
        for arquivo in raiz.rglob("*.py")
        if any(nome in arquivo.read_text() for nome in _LEITORES_DE_CLAIMS)
    ]
    assert sorted(usos) == ["autenticacao.py", "tokens.py"]


# -- Lote E: ver, iss, aud, jti ---------------------------------------------------------------


def test_token_novo_carrega_versao_emissor_audiencia_e_jti_unico():
    from app.tokens import ler_token

    identificador = uuid.uuid4()
    configuracao = _configuracao(viagen_jwt_emissor="emissor-a", viagen_jwt_audiencia="publico-a")
    um = criar_token_de_acesso(identificador, configuracao, versao=3)
    dois = criar_token_de_acesso(identificador, configuracao, versao=3)

    dados = ler_token(um, configuracao)
    assert (dados.id_do_usuario, dados.versao) == (identificador, 3)
    assert dados.identificador != ler_token(dois, configuracao).identificador
    bruto = jwt.decode(um, _SEGREDO, algorithms=["HS256"], audience="publico-a")
    assert bruto["iss"] == "emissor-a" and bruto["ver"] == 3


@pytest.mark.parametrize("faltando", ["ver", "iss", "aud", "jti", "sub", "iat", "exp"])
def test_token_sem_algum_claim_obrigatorio_e_recusado(faltando):
    configuracao = _configuracao()
    agora = datetime.now(timezone.utc)
    conteudo = {
        "sub": str(uuid.uuid4()), "iat": agora, "exp": agora + timedelta(minutes=5),
        "ver": 0, "iss": "viagen-api", "aud": "viagen-bff", "jti": "x",
    }
    conteudo.pop(faltando)
    with pytest.raises(TokenInvalido):
        ler_id_do_usuario(jwt.encode(conteudo, _SEGREDO, algorithm="HS256"), configuracao)


def test_token_de_outro_emissor_ou_audiencia_e_recusado():
    identificador = uuid.uuid4()
    emitido = criar_token_de_acesso(identificador, _configuracao(viagen_jwt_emissor="outro"))
    emitido_aud = criar_token_de_acesso(identificador, _configuracao(viagen_jwt_audiencia="outra"))

    for token in (emitido, emitido_aud):
        with pytest.raises(TokenInvalido):
            ler_id_do_usuario(token, _configuracao())


def test_versao_negativa_nao_emite_e_versao_invalida_no_token_e_recusada():
    configuracao = _configuracao()
    with pytest.raises(TokenInvalido):
        criar_token_de_acesso(uuid.uuid4(), configuracao, versao=-1)
    agora = datetime.now(timezone.utc)
    for versao in (-1, "0", 1.5, True, None):
        conteudo = {
            "sub": str(uuid.uuid4()), "iat": agora, "exp": agora + timedelta(minutes=5),
            "ver": versao, "iss": "viagen-api", "aud": "viagen-bff", "jti": "x",
        }
        with pytest.raises(TokenInvalido):
            ler_id_do_usuario(jwt.encode(conteudo, _SEGREDO, algorithm="HS256"), configuracao)


def test_configuracao_valida_a_versao_dos_termos_e_os_identificadores():
    assert _configuracao().viagen_versao_dos_termos == "2026-11-17.1"
    for invalida in ("com espaço", "", "x" * 41, "a/b"):
        with pytest.raises(ValueError):
            _configuracao(viagen_versao_dos_termos=invalida)
    with pytest.raises(ValueError):
        _configuracao(viagen_jwt_emissor="  ")


def test_o_guarda_de_claims_pega_um_modulo_que_chama_ler_id_do_usuario(tmp_path):
    """O guarda não é vazio: um arquivo que chamasse a função seria listado."""

    intruso = tmp_path / "intruso.py"
    intruso.write_text("from app.tokens import ler_id_do_usuario\nler_id_do_usuario(token, config)\n")
    assert any(nome in intruso.read_text() for nome in _LEITORES_DE_CLAIMS)
