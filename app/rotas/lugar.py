"""Rotas do catálogo de lugares.

O catálogo não tem dono. Trajeto entre paradas fica no módulo da viagem.
A alteração continua sem rota: o serviço copia todos os atributos, e o
campo ausente chega como nulo.
"""

from fastapi import APIRouter, Depends

from app.esquemas.lugar import CadastroDeLugar, LugarSaida
from app.esquemas.tipos import Identificador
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


@roteador.get(
    "/lugares",
    response_model=list[LugarSaida],
    summary="Listar lugares",
)
async def listar_lugares(
    pagina: Pagina = Depends(paginacao),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> list[LugarSaida]:
    """Devolve uma página do catálogo, por data de consulta. Não filtra nome, cidade nem país."""

    return await servico.listar(limite=pagina.limite, deslocamento=pagina.deslocamento)


@roteador.post(
    "/lugares",
    status_code=201,
    response_model=LugarSaida,
    summary="Cadastrar lugar",
    responses={
        409: {
            "description": "O código do Google já está no catálogo ou a gravação viola uma regra já existente.",
            "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
        },
    },
)
async def cadastrar_lugar(
    dados: CadastroDeLugar,
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> LugarSaida:
    """Grava um lugar já reconhecido. Não consulta mapa e não liga o lugar a uma viagem."""

    return await servico.cadastrar(dados)


@roteador.get(
    "/lugares/{identificador}",
    response_model=LugarSaida,
    summary="Consultar lugar",
    responses={
        404: {
            "description": "O lugar não está no catálogo.",
            "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
        },
    },
)
async def buscar_lugar(
    identificador: Identificador,
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> LugarSaida:
    """Devolve o lugar pelo identificador do catálogo."""

    return await servico.buscar(identificador)


@roteador.delete(
    "/lugares/{identificador}",
    status_code=204,
    summary="Excluir lugar",
    responses={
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
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> None:
    """Apaga o lugar. A referência ainda usada fica com o RESTRICT do banco."""

    await servico.excluir(identificador)
