"""Pesquisas de país, cidade e ponto turístico para o autocomplete do planejamento.

País sai da lista local. Cidade e ponto turístico chamam o autocomplete do
Google e não gravam. As três exigem token para a cota da chave não ficar aberta.
"""

from fastapi import APIRouter, Depends, Request

from app.rotas.cotas import cota_google
from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.esquemas.localidade import (
    CidadeSaida,
    PaisSaida,
    PedidoDePesquisaDeCidade,
    PedidoDePesquisaDePais,
    PedidoDePesquisaDePontoTuristico,
    PontoTuristicoSaida,
)
from app.esquemas.usuario import UsuarioSaida
from app.localidades.paises import pesquisar_paises
from app.mapas.cidades import pesquisar_cidades
from app.mapas.pontos import pesquisar_pontos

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
    dependencies=[Depends(cota_google)],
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


@roteador.post(
    "/pontos-turisticos/pesquisa",
    dependencies=[Depends(cota_google)],
    response_model=list[PontoTuristicoSaida],
    summary="Pesquisar pontos turísticos",
    responses=_RESPOSTAS_DO_TOKEN,
)
async def pesquisar_pontos_turisticos(
    dados: PedidoDePesquisaDePontoTuristico,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> list[PontoTuristicoSaida]:
    """Consulta sugestões do termo dentro do país e da cidade já escolhidos.

    Campo vazio não chama o Google. `id_google` da sugestão é o Place ID do
    ponto. A escolha não cria linha em `lugares`.
    """

    del usuario

    return await pesquisar_pontos(pedido.app.state.configuracao, dados)
