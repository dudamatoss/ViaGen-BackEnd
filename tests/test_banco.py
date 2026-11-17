import asyncio

import psycopg
import pytest

from app.banco import (
    CONSULTA_DE_VERIFICACAO,
    ConexaoIndisponivel,
    VerificacaoInesperada,
    abrir_conexao,
    verificar_conexao,
)
from app.configuracao import Configuracao
from app.verificar_banco import MENSAGEM_CONFIGURACAO_INVALIDA, main


class CursorFalso:
    def __init__(self, linha=(1,), falha=None):
        self.linha = linha
        self.falha = falha
        self.consulta = None
        self.fechado = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.fechado = True
        return False

    async def execute(self, consulta):
        self.consulta = consulta
        if self.falha is not None:
            raise self.falha

    async def fetchone(self):
        return self.linha


class ConexaoFalsa:
    def __init__(self, cursor):
        self._cursor = cursor
        self.fechada = False

    def cursor(self):
        return self._cursor

    async def close(self):
        self.fechada = True


def _configuracao(**alteracoes):
    dados = {
        "viagen_ambiente": "local",
        "viagen_banco_host": "localhost",
        "viagen_banco_porta": 5432,
        "viagen_banco_nome": "viagen",
        "viagen_banco_usuario": "usuario_de_teste",
        "viagen_banco_senha": "segredo-de-teste",
    }
    dados.update(alteracoes)
    return Configuracao(_env_file=None, **dados)


def _patch_conexao(monkeypatch, conexao=None, falha=None, chamadas=None):
    async def conectar(**parametros):
        if chamadas is not None:
            chamadas.append(parametros)
        if falha is not None:
            raise falha
        return conexao

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", conectar)


def test_abrir_conexao_envia_os_parametros_e_fecha(monkeypatch):
    cursor = CursorFalso()
    conexao = ConexaoFalsa(cursor)
    chamadas = []
    _patch_conexao(monkeypatch, conexao=conexao, chamadas=chamadas)

    async def uso():
        async with abrir_conexao(_configuracao()) as aberta:
            assert aberta is conexao

    asyncio.run(uso())

    assert chamadas == [
        {
            "host": "localhost",
            "port": 5432,
            "dbname": "viagen",
            "user": "usuario_de_teste",
            "password": "segredo-de-teste",
            "connect_timeout": 5,
        }
    ]
    assert conexao.fechada


def test_senha_vazia_nao_e_enviada(monkeypatch):
    conexao = ConexaoFalsa(CursorFalso())
    chamadas = []
    _patch_conexao(monkeypatch, conexao=conexao, chamadas=chamadas)

    async def uso():
        async with abrir_conexao(_configuracao(viagen_banco_senha="")):
            pass

    asyncio.run(uso())
    assert "password" not in chamadas[0]


def test_falha_de_conexao_nao_revela_a_senha(monkeypatch):
    _patch_conexao(
        monkeypatch,
        falha=psycopg.OperationalError("password=segredo-de-teste"),
    )

    async def uso():
        async with abrir_conexao(_configuracao()):
            pass

    with pytest.raises(ConexaoIndisponivel) as erro:
        asyncio.run(uso())

    mensagem = str(erro.value)
    assert "segredo-de-teste" not in mensagem
    assert "usuario_de_teste" not in mensagem
    assert "viagen" in mensagem
    assert erro.value.__cause__ is None


def test_verificacao_executa_select_1(monkeypatch):
    cursor = CursorFalso()
    conexao = ConexaoFalsa(cursor)
    _patch_conexao(monkeypatch, conexao=conexao)

    asyncio.run(verificar_conexao(_configuracao()))

    assert cursor.consulta == CONSULTA_DE_VERIFICACAO
    assert cursor.fechado
    assert conexao.fechada


def test_verificacao_recusa_resultado_diferente_de_1(monkeypatch):
    conexao = ConexaoFalsa(CursorFalso(linha=(0,)))
    _patch_conexao(monkeypatch, conexao=conexao)

    with pytest.raises(VerificacaoInesperada):
        asyncio.run(verificar_conexao(_configuracao()))
    assert conexao.fechada


def test_verificacao_fecha_a_conexao_quando_a_consulta_falha(monkeypatch):
    conexao = ConexaoFalsa(CursorFalso(falha=RuntimeError("consulta interrompida")))
    _patch_conexao(monkeypatch, conexao=conexao)

    with pytest.raises(RuntimeError):
        asyncio.run(verificar_conexao(_configuracao()))
    assert conexao.fechada


def test_comando_informa_configuracao_invalida_sem_a_senha(monkeypatch, capsys):
    def falhar():
        Configuracao(_env_file=None, viagen_banco_senha="segredo-de-teste")

    monkeypatch.setattr("app.verificar_banco.carregar_configuracao", falhar)
    codigo = main()
    saida = capsys.readouterr()

    assert codigo == 1
    assert saida.err.strip() == MENSAGEM_CONFIGURACAO_INVALIDA
    assert "segredo-de-teste" not in saida.err
    assert "segredo-de-teste" not in saida.out


def test_comando_informa_banco_indisponivel(monkeypatch, capsys):
    monkeypatch.setattr(
        "app.verificar_banco.carregar_configuracao",
        lambda: _configuracao(),
    )

    async def falhar(_configuracao):
        raise ConexaoIndisponivel("viagen")

    monkeypatch.setattr("app.verificar_banco.verificar_conexao", falhar)
    codigo = main()
    saida = capsys.readouterr()

    assert codigo == 1
    assert "Não foi possível conectar ao banco viagen" in saida.err
    assert "segredo-de-teste" not in saida.err


def _sem_segredo_no_padrao_producao():
    # Banco válido, sem VIAGEN_AMBIENTE e sem segredo: o padrão `producao` exige o segredo.
    Configuracao(
        _env_file=None,
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="segredo-de-teste",
    )


def test_comando_aponta_o_segredo_jwt_e_nao_o_banco_quando_ele_falta(monkeypatch, capsys):
    monkeypatch.delenv("VIAGEN_AMBIENTE", raising=False)
    monkeypatch.delenv("VIAGEN_JWT_SEGREDO", raising=False)
    monkeypatch.setattr("app.verificar_banco.carregar_configuracao", _sem_segredo_no_padrao_producao)

    codigo = main()
    saida = capsys.readouterr()

    assert codigo == 1
    assert "VIAGEN_JWT_SEGREDO" in saida.err
    assert "VIAGEN_AMBIENTE=local" in saida.err
    assert "VIAGEN_BANCO_" not in saida.err
    assert "segredo-de-teste" not in saida.err + saida.out


def test_comando_ia_aponta_o_segredo_jwt_quando_ele_falta(monkeypatch, capsys):
    monkeypatch.delenv("VIAGEN_AMBIENTE", raising=False)
    monkeypatch.delenv("VIAGEN_JWT_SEGREDO", raising=False)
    monkeypatch.setattr("app.ia.verificar.carregar_configuracao", _sem_segredo_no_padrao_producao)
    from app.ia.verificar import main as verificar_ia

    assert verificar_ia() == 1
    saida = capsys.readouterr()
    assert "VIAGEN_JWT_SEGREDO" in saida.err
    assert "VIAGEN_BANCO_" not in saida.err
    assert "segredo-de-teste" not in saida.err + saida.out
