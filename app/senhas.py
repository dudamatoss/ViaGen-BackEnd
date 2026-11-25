"""Hash e conferência de senha. Não registra senha nem hash."""

import asyncio
import hashlib
import hmac
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

_ARGON2 = PasswordHash.recommended()
_CUSTO_SCRYPT = 2**14
_SAL_SCRYPT = 16
_TAMANHO_SCRYPT = 32

# E3-R1: o Argon2 (CPU e ~64 MiB por execução) roda num pool PRÓPRIO e pequeno. Assim ele não disputa o executor
# padrão do laço (que resolve o DNS das conexões ao banco) e a memória de pico fica em N_THREADS x 64 MiB.
THREADS_DE_SENHA = 3
_T = TypeVar("_T")
_executor: ThreadPoolExecutor | None = None
_trava = threading.Lock()


def _executor_de_senhas() -> ThreadPoolExecutor:
    global _executor
    with _trava:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=THREADS_DE_SENHA, thread_name_prefix="argon2")
        return _executor


async def em_executor_de_senhas(funcao: Callable[..., _T], *argumentos: object) -> _T:
    """Roda `funcao` (hash ou conferência) no pool dedicado, sem parar o laço de eventos."""

    return await asyncio.get_running_loop().run_in_executor(_executor_de_senhas(), funcao, *argumentos)


def encerrar_executor_de_senhas() -> None:
    """Desliga o pool no fim do ciclo de vida. Uma chamada seguinte cria outro, sob demanda."""

    global _executor
    with _trava:
        executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=True)


def proteger_senha(senha: str) -> str:
    """Devolve o hash Argon2. A senha digitada não entra no retorno ao cliente."""

    return _ARGON2.hash(senha)


def conferir_senha(senha: str, hash_gravado: str) -> bool:
    """Confere a senha com o hash gravado. Hash desconhecido responde falso."""

    if hash_gravado.startswith("$argon2"):
        try:
            return _ARGON2.verify(senha, hash_gravado)
        except UnknownHashError:
            return False
    if hash_gravado.startswith("scrypt$"):
        return _conferir_scrypt(senha, hash_gravado)
    return False


def _conferir_scrypt(senha: str, hash_gravado: str) -> bool:
    partes = hash_gravado.split("$")
    if len(partes) != 3:
        return False
    try:
        sal = bytes.fromhex(partes[1])
        esperado = bytes.fromhex(partes[2])
    except ValueError:
        return False
    if len(sal) != _SAL_SCRYPT or len(esperado) != _TAMANHO_SCRYPT:
        return False
    derivado = hashlib.scrypt(
        senha.encode(),
        salt=sal,
        n=_CUSTO_SCRYPT,
        r=8,
        p=1,
        dklen=_TAMANHO_SCRYPT,
    )
    return hmac.compare_digest(derivado, esperado)
