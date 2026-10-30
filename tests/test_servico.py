import asyncio
from unittest.mock import AsyncMock

from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.configuracao import Configuracao
from app.erros import RecursoNaoEncontrado
from app.main import criar_aplicacao
from app.repositorios.usuario import UsuarioRepository
from app.repositorios.viagem import ViagemRepository
from app.servicos.base import Servico, dependencia_do_servico


def _configuracao() -> Configuracao:
    return Configuracao(
        _env_file=None,
        viagen_ambiente="local",
        viagen_banco_host="localhost",
        viagen_banco_porta=5432,
        viagen_banco_nome="viagen",
        viagen_banco_usuario="usuario_de_teste",
        viagen_banco_senha="",
    )


def _sessao() -> AsyncMock:
    return AsyncMock(spec=AsyncSession)


class _ServicoDaBorda(Servico):
    async def gravar(self) -> None:
        self.na_sessao(UsuarioRepository)
        await self.concluir()

    async def falhar(self) -> None:
        raise RecursoNaoEncontrado()


def test_na_sessao_reparte_a_mesma_sessao():
    sessao = _sessao()
    servico = Servico(sessao)

    usuarios = servico.na_sessao(UsuarioRepository)
    viagens = servico.na_sessao(ViagemRepository)

    assert usuarios._sessao is sessao
    assert viagens._sessao is sessao


def test_concluir_grava_uma_vez_e_nao_desfaz():
    async def executar() -> None:
        sessao = _sessao()
        await _ServicoDaBorda(sessao).gravar()
        sessao.commit.assert_awaited_once()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_falha_antes_de_concluir_nao_grava():
    async def executar() -> None:
        sessao = _sessao()
        servico = _ServicoDaBorda(sessao)
        try:
            await servico.falhar()
        except RecursoNaoEncontrado:
            pass
        else:
            raise AssertionError("a ausência do recurso deveria subir")
        sessao.commit.assert_not_called()
        sessao.rollback.assert_not_called()

    asyncio.run(executar())


def test_dependencias_do_mesmo_pedido_compartilham_a_sessao():
    aplicacao = criar_aplicacao(_configuracao())
    vistos: list[bool] = []

    class _Outro(Servico):
        pass

    @aplicacao.get("/servicos-de-teste")
    async def ver(
        borda: Servico = Depends(dependencia_do_servico(Servico)),
        outro: _Outro = Depends(dependencia_do_servico(_Outro)),
    ) -> dict[str, bool]:
        vistos.append(borda._sessao is outro._sessao)
        return {"ok": True}

    with TestClient(aplicacao) as cliente:
        resposta = cliente.get("/servicos-de-teste")

    assert resposta.status_code == 200
    assert vistos == [True]
