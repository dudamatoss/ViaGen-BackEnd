"""Link do Google Maps de um lugar (T18, M7): montado SÓ no servidor, a partir do Place ID que o Google devolveu.

`https://www.google.com/maps/search/?api=1&query=<Q>&query_place_id=<ID>` abre o lugar exato (formato "Maps URLs"). Nada
daqui vem do modelo nem do cliente. Sem campo novo da Places API (não muda a faixa de cobrança). O link vai em campo
estruturado (`lugares[].url_do_mapa` e `mensagens.fontes`), NUNCA no texto da fala: o histórico enviado à OpenAI carrega
só o texto, então o Place ID não vai ao modelo.
"""

import re
from urllib.parse import quote

BASE_DA_URL = "https://www.google.com/maps/search/?api=1&"
_PLACE_ID = re.compile(r"^[A-Za-z0-9_-]{10,512}$")
_CONSULTA_NO_MAXIMO = 300


def url_do_lugar(nome: str | None, endereco: str | None, place_id: str | None) -> str | None:
    """Devolve a URL ou `None` (Place ID fora do formato, ou lugar sem nome). `quote(..., safe="")` em tudo que entra."""

    if not place_id or not _PLACE_ID.fullmatch(place_id):
        return None
    nome_limpo = " ".join((nome or "").split())
    if not nome_limpo:
        return None
    consulta = nome_limpo[:_CONSULTA_NO_MAXIMO]
    endereco_limpo = " ".join((endereco or "").split())
    if endereco_limpo and len(nome_limpo) + 2 + len(endereco_limpo) <= _CONSULTA_NO_MAXIMO:
        consulta = f"{nome_limpo}, {endereco_limpo}"
    return f"{BASE_DA_URL}query={quote(consulta, safe='')}&query_place_id={quote(place_id, safe='')}"
