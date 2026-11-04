"""Hash e conferência de senha, sem banco e sem log."""

import hashlib
import logging

from app.senhas import conferir_senha, proteger_senha

_SENHA = "uma-frase-de-teste"


def test_hash_nao_guarda_a_senha_e_muda_a_cada_chamada():
    primeiro = proteger_senha(_SENHA)
    segundo = proteger_senha(_SENHA)

    assert primeiro != _SENHA
    assert _SENHA not in primeiro
    assert primeiro.startswith("$argon2")
    assert primeiro != segundo


def test_senha_correta_confere_e_a_incorreta_nao():
    gravado = proteger_senha(_SENHA)

    assert conferir_senha(_SENHA, gravado) is True
    assert conferir_senha("outra-frase", gravado) is False


def test_hash_scrypt_antigo_ainda_confere():
    sal = bytes.fromhex("00112233445566778899aabbccddeeff")
    derivado = hashlib.scrypt(_SENHA.encode(), salt=sal, n=2**14, r=8, p=1, dklen=32)
    gravado = f"scrypt${sal.hex()}${derivado.hex()}"

    assert conferir_senha(_SENHA, gravado) is True
    assert conferir_senha("outra-frase", gravado) is False


def test_hash_ilegivel_nao_confere(caplog):
    with caplog.at_level(logging.DEBUG):
        assert conferir_senha(_SENHA, "nao-e-hash") is False
        assert conferir_senha(_SENHA, "") is False

    assert _SENHA not in caplog.text
    assert "nao-e-hash" not in caplog.text
