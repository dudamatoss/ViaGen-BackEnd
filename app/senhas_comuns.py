"""Política de senha do cadastro e da futura troca de senha (AUD-17).

Fonte da lista: **lista própria**, escrita para este projeto a partir de padrões
de senha fraca amplamente conhecidos (sequências numéricas e de teclado,
palavras como "password" e "senha", nomes de times e termos comuns no
Brasil, anos). Nenhum arquivo de terceiros foi copiado e nada foi baixado,
então não há licença a respeitar. A lista é curta de propósito (apenas o
que tem 8 caracteres ou mais importa, porque o contrato já exige 8): ela
barra o óbvio, não substitui um medidor de força. As regras abaixo cobrem
também variações: maiúsculas, sufixo numérico, repetição e sequência.

NÃO use `senha_fraca` no login: uma conta antiga com senha fraca precisa
continuar entrando. Só o cadastro e a troca de senha aplicam esta política.
"""

import re

_BASES = frozenset(
    """
    password passw0rd p4ssword p@ssword p@ssw0rd senha senha123 senhasenha mudar123 mudar123456 trocar123
    admin admin123 administrador administrator root root1234 qwerty qwerty123 qwertyui qwertyuiop qwerty12
    asdfghjk asdfghjkl asdf1234 zxcvbnm zxcvbnm123 abc12345 abcd1234 abcdefgh abcdefg1 abcabcabc
    iloveyou iloveyou1 eusouumsenha teamo teamo123 teamodemais amorzinho meuamor meuamor123 minhasenha minhasenha1
    brasil brasil123 brasil2024 brasil2025 brasil2026 brasileiro brasileira saopaulo rio123 rio12345 bahia123
    corinthians flamengo palmeiras santos123 gremio123 vasco123 cruzeiro atletico botafogo fluminense saopaulo1
    flamengo123 corinthians1 palmeiras1 vitoria123 internacional bragantino
    viagem viagem123 viagens123 viagen123 viagen2026 viagen2025 ferias123 turismo123 passaporte
    welcome welcome1 welcome123 bemvindo bemvindo1 letmein letmein1 monkey123 dragon123 sunshine football football1 baseball
    master123 master1234 shadow123 superman batman123 princess princess1 michael1 jessica1 charlie1 123qwe123 qwe12345
    q1w2e3r4 q1w2e3r4t5 1q2w3e4r 1q2w3e4r5t 1qaz2wsx 1qaz2wsx3edc zaq12wsx qazwsxedc 123456789 1234567890 12345678 123123123
    111111111 000000000 0123456789 987654321 9876543210 12341234 11111111 22222222 33333333 55555555 66666666 77777777
    88888888 99999999 00000000 12121212 12345678a a12345678 aa123456 aaaaaaaa abcdefghi login123 senha1234 senha12345
    gabriel123 maria123 joao1234 pedro123 lucas123 felipe123 rafael123 bruno123 carlos123 ana12345 julia123 amor1234
    """.split()
)

_LINHAS_DE_TECLADO = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890", "0987654321", "qazwsxedc")
_SUFIXO = re.compile(r"^(?P<base>[a-z]+?)[0-9!@#$%^&*._-]{1,6}$")
_SUBSTITUICOES = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})


def _sequencia(texto: str) -> bool:
    """Verdadeiro para 12345678, abcdefgh, 87654321 e trechos de linha de teclado."""

    if len(texto) < 8:
        return False
    passos = {ord(b) - ord(a) for a, b in zip(texto, texto[1:])}
    if passos <= {1} or passos <= {-1}:
        return True
    return any(texto in linha or texto in linha[::-1] for linha in _LINHAS_DE_TECLADO)


def _repetida(texto: str) -> bool:
    if len(set(texto)) <= 2:
        return True
    for tamanho in range(1, len(texto) // 2 + 1):
        if len(texto) % tamanho == 0 and texto[:tamanho] * (len(texto) // tamanho) == texto:
            return True
    return False


def senha_comum(senha: str) -> bool:
    """Verdadeiro se a senha é óbvia: lista, sequência, repetição ou base conhecida com sufixo."""

    texto = senha.strip().lower()
    if texto in _BASES or _sequencia(texto) or _repetida(texto):
        return True
    if texto.translate(_SUBSTITUICOES) in _BASES:
        return True
    achado = _SUFIXO.match(texto)
    return bool(achado and achado.group("base") in _BASES)


def _letras_e_numeros(texto: str) -> str:
    return "".join(c for c in texto.lower() if c.isalnum())


def senha_igual_ao_cadastro(senha: str, email: str | None, nome: str | None) -> bool:
    """Verdadeiro se a senha repete o e-mail, a parte local do e-mail ou o nome."""

    candidatos = {_letras_e_numeros(senha)}
    alvos: set[str] = set()
    if email:
        alvos.add(_letras_e_numeros(email))
        alvos.add(_letras_e_numeros(email.split("@", 1)[0]))
    if nome:
        alvos.add(_letras_e_numeros(nome))
        primeiro = nome.split()[0] if nome.split() else ""
        if len(primeiro) >= 8:
            alvos.add(_letras_e_numeros(primeiro))
    alvos.discard("")
    return bool(candidatos & alvos)


def senha_aceita_no_cadastro(senha: str, email: str | None = None, nome: str | None = None) -> bool:
    """Regra única do cadastro e da futura troca de senha. O login não chama esta função."""

    return not senha_comum(senha) and not senha_igual_ao_cadastro(senha, email, nome)
