"""Hash e conferência de senha. Não registra senha nem hash."""

import hashlib
import hmac

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

_ARGON2 = PasswordHash.recommended()
_CUSTO_SCRYPT = 2**14
_SAL_SCRYPT = 16
_TAMANHO_SCRYPT = 32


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
