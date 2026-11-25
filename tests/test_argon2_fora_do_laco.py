"""Tarefa 14 / E3 (P3): o Argon2 é CPU e não pode rodar no laço de eventos. Sem banco."""

import asyncio
import threading
import time
import uuid
from unittest.mock import AsyncMock

import pytest

from app.erros import CredenciaisInvalidas, SenhaAtualIncorreta
from app.esquemas.usuario import CredenciaisDeAcesso
from app.persistencia import registrar_modelos
from app.senhas import proteger_senha
from app import senhas
from app.servicos import usuario as modulo
from app.servicos.usuario import UsuarioServico
from tests.test_usuario_servico import _HASH_ARGON2, _SENHA, _configuracao_jwt, _usuario

registrar_modelos()


@pytest.fixture
def threads(monkeypatch):
    """Registra em que thread cada conferência e cada hash rodaram (e ainda chama o Argon2 de verdade)."""

    vistas: list[tuple[str, int]] = []
    conferir, proteger = modulo.conferir_senha, modulo.proteger_senha
    monkeypatch.setattr(modulo, "conferir_senha", lambda *a: (vistas.append(("conferir", threading.get_ident())), conferir(*a))[1])
    monkeypatch.setattr(modulo, "proteger_senha", lambda *a: (vistas.append(("proteger", threading.get_ident())), proteger(*a))[1])
    monkeypatch.setattr(modulo, "_hash_de_ausencia", None)
    return vistas


def _servico():
    servico = UsuarioServico(AsyncMock())
    servico._usuarios = AsyncMock()
    return servico


def test_login_confere_a_senha_fora_do_laco_inclusive_o_hash_isca(threads):
    async def executar() -> int:
        servico, principal = _servico(), threading.get_ident()
        servico._usuarios.buscar_por_email.return_value = _usuario(senha_protegida=_HASH_ARGON2)
        await servico.autenticar(CredenciaisDeAcesso(email="pessoa@exemplo.com", senha=_SENHA), _configuracao_jwt())
        servico._usuarios.buscar_por_email.return_value = None
        with pytest.raises(CredenciaisInvalidas):
            await servico.autenticar(CredenciaisDeAcesso(email="ninguem@exemplo.com", senha=_SENHA), _configuracao_jwt())
        return principal

    principal = asyncio.run(executar())
    assert [nome for nome, _ in threads] == ["conferir", "proteger", "conferir"]  # existente; isca (hash + conferência)
    assert all(thread != principal for _, thread in threads)


def test_excluir_conta_continua_exigindo_a_senha_atual_e_confere_fora_do_laco(threads):
    async def executar() -> int:
        servico, principal = _servico(), threading.get_ident()
        pessoa = _usuario(senha_protegida=proteger_senha("segredo-de-teste"))
        servico._usuarios.buscar_por_id.return_value = pessoa
        with pytest.raises(SenhaAtualIncorreta):
            await servico.excluir(pessoa.id, pessoa.id, "outra-senha")
        servico._usuarios.excluir.assert_not_called()
        await servico.excluir(pessoa.id, pessoa.id, "segredo-de-teste")
        servico._usuarios.excluir.assert_awaited_once_with(pessoa.id)
        return principal

    principal = asyncio.run(executar())
    assert [nome for nome, _ in threads] == ["conferir", "conferir"]
    assert all(thread != principal for _, thread in threads)


def test_o_laco_segue_livre_enquanto_o_argon2_roda():
    """Parada do laço RELATIVA ao custo serial medido na própria máquina (E3-R2): não depende de relógio absoluto."""

    hash_de_prova, conferencias = _HASH_ARGON2, 4

    async def executar() -> tuple[float, float]:
        servico = _servico()
        servico._usuarios.buscar_por_email.return_value = _usuario(senha_protegida=hash_de_prova)
        inicio = time.perf_counter()
        modulo.conferir_senha(_SENHA, hash_de_prova)  # custo de UMA conferência, aqui, bloqueando
        serial = (time.perf_counter() - inicio) * conferencias
        maior = 0.0

        async def batimento() -> None:
            nonlocal maior
            loop = asyncio.get_running_loop()
            while True:
                antes = loop.time()
                await asyncio.sleep(0.005)
                maior = max(maior, loop.time() - antes - 0.005)

        tarefa = asyncio.create_task(batimento())
        await asyncio.gather(*[
            servico.autenticar(CredenciaisDeAcesso(email="pessoa@exemplo.com", senha=_SENHA), _configuracao_jwt())
            for _ in range(conferencias)
        ])
        tarefa.cancel()
        return maior, serial

    maior, serial = asyncio.run(executar())
    # No laço, as conferências em fila param o laço pelo tempo serial inteiro; fora dele, a parada é uma fração disso.
    # Folga: metade do serial, no mínimo 150 ms (máquina carregada, 2 núcleos de CI).
    assert maior < max(0.15, serial * 0.5), f"laço parou {maior * 1000:.0f} ms (serial {serial * 1000:.0f} ms)"


def test_o_pool_de_senhas_e_proprio_pequeno_nomeado_e_desligavel():
    async def executar() -> set[str]:
        return set(await asyncio.gather(*[senhas.em_executor_de_senhas(lambda: threading.current_thread().name) for _ in range(12)]))

    senhas.encerrar_executor_de_senhas()
    nomes = asyncio.run(executar())
    assert nomes and all(n.startswith("argon2") for n in nomes)  # nunca o executor padrão do laço (ThreadPoolExecutor-0_n)
    assert len(nomes) <= senhas.THREADS_DE_SENHA and 2 <= senhas.THREADS_DE_SENHA <= 4
    senhas.encerrar_executor_de_senhas()
    assert senhas._executor is None
    assert asyncio.run(executar())  # volta a nascer sob demanda
    senhas.encerrar_executor_de_senhas()
