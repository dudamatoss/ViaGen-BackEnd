"""Rotas do catálogo de lugares.

O catálogo não tem dono: qualquer conta autenticada lê e reutiliza o lugar.
A associação a viagem, destino ou parada fica na rota desse recurso. A
alteração continua sem rota, para uma conta não reescrever o lugar usado
por outra. A exclusão de lugar referenciado fica com o RESTRICT do banco.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_NAO_AUTENTICADO
from app.esquemas.lugar import CadastroDeLugar, LugarSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.base import dependencia_do_servico
from app.servicos.lugar import LugarServico

roteador = APIRouter(tags=["Lugar"])
obter_servico_de_lugar = dependencia_do_servico(LugarServico)

_EXEMPLO_CONFLITO = {
    "codigo": "conflito",
    "mensagem": "Os dados conflitam com uma regra já gravada.",
}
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


@roteador.get(
    "/lugares",
    response_model=list[LugarSaida],
    summary="Listar lugares",
    responses=_RESPOSTAS_DO_TOKEN,
)
async def listar_lugares(
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> list[LugarSaida]:
    """Devolve uma página do catálogo compartilhado. Não filtra pela conta."""

    del usuario

    return await servico.listar(limite=pagina.limite, deslocamento=pagina.deslocamento)


@roteador.post(
    "/lugares",
    status_code=201,
    response_model=LugarSaida,
    summary="Cadastrar lugar",
    responses={
        **_RESPOSTAS_DO_TOKEN,
        409: {
            "description": "O código do Google já está no catálogo ou a gravação viola uma regra já existente.",
            "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
        },
    },
)
async def cadastrar_lugar(
    dados: CadastroDeLugar,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> LugarSaida:
    """Grava um lugar já reconhecido. Não consulta mapa e não liga o lugar a uma viagem."""

    del usuario

    return await servico.cadastrar(dados)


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


@roteador.delete(
    "/lugares/{identificador}",
    status_code=204,
    summary="Excluir lugar",
    responses={
        **_RESPOSTAS_DO_TOKEN,
        404: {
            "description": "O lugar não está no catálogo.",
            "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
        },
        409: {
            "description": "O lugar ainda é referenciado por viagem, destino ou parada.",
            "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
        },
    },
)
async def excluir_lugar(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> None:
    """Apaga o lugar livre. A referência de qualquer conta fica com o RESTRICT."""

    del usuario

    await servico.excluir(identificador)
