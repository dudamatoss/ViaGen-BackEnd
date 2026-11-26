"""Rotas do catálogo de lugares.

O catálogo não tem dono: qualquer conta autenticada lê e reutiliza o lugar.
Ele é só de leitura nesta API. Cadastro, alteração, exclusão, listagem
global, pesquisa e seleção não têm rota (AUD-01; a pesquisa e a seleção foram
aposentadas na pós-entrega da Tarefa 14): só o servidor grava, e sempre a
partir da resposta do Google (a identificação de parada). A
associação a viagem, destino ou parada fica na rota desse recurso.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.lugar import LugarSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.servicos.base import dependencia_do_servico
from app.servicos.lugar import LugarServico
from app.rotas.respostas import EXEMPLO_AUSENTE, RESPOSTAS_DO_TOKEN

roteador = APIRouter(tags=["Lugar"])
obter_servico_de_lugar = dependencia_do_servico(LugarServico)

@roteador.get(
    "/lugares/{identificador}",
    response_model=LugarSaida,
    summary="Consultar lugar",
    responses={
        **RESPOSTAS_DO_TOKEN,
        404: {
            "description": "O lugar não está no catálogo.",
            "content": {"application/json": {"example": EXEMPLO_AUSENTE}},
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
