"""Padrão de validação dos dados recebidos pela API.

Cada contrato herda `ModeloApi`. Os papéis de cadastro, atualização e saída
estão em `app.esquemas.base`. Tipo, limite e valores permitidos ficam nos
campos de cada contrato.
"""

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic_core import PydanticCustomError


LIMITE_DA_URL_EXTERNA = 500
_IPV4_ABREVIADO = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*$", re.IGNORECASE)


def url_sem_rastreio(url: str) -> str:
    """Tira os parâmetros de rastreamento `utm_*` (e `fbclid`/`gclid`) da URL; o resto da URL fica igual."""

    try:
        partes = urlsplit(url)
    except ValueError:
        return url
    if not partes.query:
        return url
    mantidos = [par for par in partes.query.split("&") if par and par.split("=", 1)[0].lower() not in _RASTREIO and not par.lower().startswith("utm_")]
    return urlunsplit(partes._replace(query="&".join(mantidos)))


_RASTREIO = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})


def url_https_valida(url: object) -> str | None:
    """A URL se for `https` com domínio, sem credencial nem espaço e até 500 caracteres; senão None.

    Para link vindo de terceiro (site do Google, fonte da pesquisa web): `javascript:`, `data:` e `http:` nunca passam.
    """

    if not isinstance(url, str) or len(url) > LIMITE_DA_URL_EXTERNA or any(c.isspace() for c in url):
        return None
    try:
        partes = urlsplit(url)
        host = partes.hostname
    except ValueError:
        return None
    if partes.scheme != "https" or not host or "." not in host or partes.username or partes.password:
        return None
    if host.endswith(".") or _IPV4_ABREVIADO.match(host):
        return None  # "x.local." (ponto final), "127.1", "0x7f.0.0.1": formas que o navegador resolve como IP/host local
    if host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa")) or host == "localhost":
        return None
    try:
        ipaddress.ip_address(host.strip("[]"))
        return None  # IP literal não é fonte pública de informação
    except ValueError:
        pass
    return url


def _tem_caractere_nulo(valor: Any) -> bool:
    if isinstance(valor, str):
        return "\x00" in valor
    if isinstance(valor, dict):
        return any(_tem_caractere_nulo(chave) or _tem_caractere_nulo(item) for chave, item in valor.items())
    if isinstance(valor, (list, tuple)):
        return any(_tem_caractere_nulo(item) for item in valor)
    return False


class ModeloApi(BaseModel):
    """Rejeita campo desconhecido, remove espaços nas pontas e recusa NUL (AUD-15).

    O PostgreSQL não aceita o caractere `\\x00` em texto. Sem esta checagem ele
    chegaria ao banco e viraria erro 500.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def _recusar_caractere_nulo(cls, dados: Any) -> Any:
        if _tem_caractere_nulo(dados):
            raise PydanticCustomError("caractere_nulo", "caractere inválido")
        return dados
