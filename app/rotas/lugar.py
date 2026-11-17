"""Rotas do catálogo de lugares.

O catálogo não tem dono: qualquer conta autenticada lê e reutiliza o lugar.
Ele é só de leitura nesta API. Cadastro, alteração, exclusão e listagem
global não têm rota (AUD-01): só o servidor grava, e sempre a partir da
resposta do Google (`/lugares/selecao` e a identificação de parada). A
associação a viagem, destino ou parada fica na rota desse recurso.
"""

from fastapi import APIRouter, Depends, Request

from app.rotas.cotas import cota_google
from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.esquemas.lugar import LugarSaida
from app.esquemas.pesquisa_lugar import (
    PedidoDePesquisa,
    PedidoDeSelecao,
    ResultadoDePesquisa,
    SelecaoDeLugar,
)
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.servicos.base import dependencia_do_servico
from app.servicos.lugar import LugarServico
from app.servicos.pesquisa_lugar import PesquisaLugarServico

roteador = APIRouter(tags=["Lugar"])
obter_servico_de_lugar = dependencia_do_servico(LugarServico)
obter_servico_de_pesquisa = dependencia_do_servico(PesquisaLugarServico)

_EXEMPLO_AUSENTE = {
    "codigo": "nao_encontrado",
    "mensagem": "Recurso não encontrado.",
}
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
    "/lugares/pesquisa",
    dependencies=[Depends(cota_google)],
    response_model=list[ResultadoDePesquisa],
    summary="Pesquisar lugares",
    responses=_RESPOSTAS_DO_TOKEN,
)
async def pesquisar_lugares(
    dados: PedidoDePesquisa,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PesquisaLugarServico = Depends(obter_servico_de_pesquisa),
) -> list[ResultadoDePesquisa]:
    """Consulta o Google e não grava o catálogo. Lista vazia é uma resposta válida."""

    del usuario

    return await servico.pesquisar(pedido.app.state.configuracao, dados)


@roteador.post(
    "/lugares/selecao",
    dependencies=[Depends(cota_google)],
    response_model=SelecaoDeLugar,
    summary="Selecionar lugar pesquisado",
    responses={
        **_RESPOSTAS_DO_TOKEN,
        404: {
            "description": "O Google não reconhece o código informado.",
            "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
        },
    },
)
async def selecionar_lugar(
    dados: PedidoDeSelecao,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PesquisaLugarServico = Depends(obter_servico_de_pesquisa),
) -> SelecaoDeLugar:
    """Grava o lugar escolhido. Se o código já existe, devolve a linha atual sem nova consulta."""

    del usuario

    return await servico.selecionar(dados.id_google, pedido.app.state.configuracao)


@roteador.get(
    "/lugares/{identificador}",
    response_model=LugarSaida,
    summary="Consultar lugar",
    responses={
        **_RESPOSTAS_DO_TOKEN,
        404: {
            "description": "O lugar não está no catálogo.",
            "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
        },
    },
)
async def buscar_lugar(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> LugarSaida:
    """Devolve o lugar do catálogo. O vínculo com uma viagem não o torna privado."""

    del usuario

    return await servico.buscar(identificador)
