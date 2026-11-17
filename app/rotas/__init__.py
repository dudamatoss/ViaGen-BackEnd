"""Composição das rotas.

As operações publicadas são `GET /health`, o cadastro e o login da conta,
`GET /auth/me`, a consulta e a alteração da própria conta em
`/usuarios/{identificador}`, o planejamento em `/viagens` e o catálogo em
`/lugares` (só `GET /lugares/{id}`, pesquisa e seleção), a pesquisa de países,
cidades e pontos turísticos em `/paises/pesquisa`, `/cidades/pesquisa` e
`/pontos-turisticos/pesquisa`, e o assistente em `/viagens`. Preferências,
avisos, configuração, viagem, destino, proposta, dia, parada, trajeto,
conversa, mensagem, geração, chamada à IA e aviso de roteiro usam o id do
token. A geração de rascunho fica em `POST /viagens/{id_da_viagem}/geracoes/roteiro`.
O turno do assistente fica em `POST /viagens/{id_da_viagem}/assistente`. O
catálogo exige o token e não tem dono. Lugar, mensagem, geração, chamada à IA
e aviso não têm rota pública de escrita: só o servidor grava (AUD-01 e AUD-16).
Não há prefixo `/v1`.
"""

from fastapi import FastAPI

from app.rotas.assistente import roteador as roteador_do_assistente
from app.rotas.confirmacao import roteador as roteador_da_confirmacao
from app.rotas.conta import roteador as roteador_da_conta
from app.rotas.localidade import roteador as roteador_da_localidade
from app.rotas.lugar import roteador as roteador_do_lugar
from app.rotas.saude import roteador as roteador_de_saude
from app.rotas.saude import saude
from app.rotas.viagem import roteador as roteador_da_viagem

roteadores = (
    roteador_de_saude,
    roteador_da_conta,
    roteador_da_viagem,
    roteador_do_lugar,
    roteador_da_localidade,
    roteador_do_assistente,
    roteador_da_confirmacao,
)


def incluir_rotas(aplicacao: FastAPI) -> None:
    """Registra cada roteador na aplicação. A lógica de cada rota fica no módulo."""

    for roteador in roteadores:
        aplicacao.include_router(roteador)


__all__ = ["incluir_rotas", "roteadores", "saude"]
