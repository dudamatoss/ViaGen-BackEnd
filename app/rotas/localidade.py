"""Pesquisas de país e de cidade para o autocomplete do planejamento.

País sai da lista local. Cidade chama o autocomplete do Google e não grava.
As duas exigem token para a cota da chave não ficar aberta.
"""

from fastapi import APIRouter, Depends, Request

from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.esquemas.localidade import (
    CidadeSaida,
    PaisSaida,
    PedidoDePesquisaDeCidade,
    PedidoDePesquisaDePais,
)
from app.esquemas.usuario import UsuarioSaida
from app.localidades.paises import pesquisar_paises
from app.mapas.cidades import pesquisar_cidades

roteador = APIRouter(tags=["Localidade"])

_RESPOSTAS_DO_TOKEN = {
    401: {
        "description": "Token ausente, inválido, expirado ou conta inexistente.",
        "headers": {
            "WWW-Authenticate": {
                "description": "Esquema exigido no cabeçalho Authorization.",
                "schema": {"type": "string", "example": "Bearer"},
            }
        },
        "content": {
            "application/json": {
                "example": {
                    "codigo": "nao_autenticado",
                    "mensagem": MENSAGEM_NAO_AUTENTICADO,
                }
            }
        },
    },
}


@roteador.post(
    "/paises/pesquisa",
    response_model=list[PaisSaida],
    summary="Pesquisar países",
    responses=_RESPOSTAS_DO_TOKEN,
)
async def pesquisar_paises_da_lista(
    dados: PedidoDePesquisaDePais,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> list[PaisSaida]:
    """Consulta a lista ISO local. Não chama o Google. Lista vazia é uma resposta válida."""

    del usuario

    return pesquisar_paises(dados.termo)


@roteador.post(
    "/cidades/pesquisa",
    response_model=list[CidadeSaida],
    summary="Pesquisar cidades",
    responses=_RESPOSTAS_DO_TOKEN,
)
async def pesquisar_cidades_do_pais(
    dados: PedidoDePesquisaDeCidade,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> list[CidadeSaida]:
    """Consulta cidades do país informado. Não grava lugar e não pesquisa estabelecimento."""

    del usuario

    return await pesquisar_cidades(pedido.app.state.configuracao, dados)
