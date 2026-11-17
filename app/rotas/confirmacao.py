"""Confirmação de uma alteração já interpretada. O corpo não escolhe a operação."""

from fastapi import APIRouter, Depends, Request

from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO
from app.esquemas.alteracao import PlanoDeAlteracao
from app.esquemas.confirmacao import ResultadoDaExecucao
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.cotas import cota_google
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.execucao_de_alteracao import ExecucaoDeAlteracao

roteador = APIRouter(tags=["Assistente"])

_EXEMPLO_AUSENTE = {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
_EXEMPLO_TOKEN = {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}
_EXEMPLO_RECUSA = {
    "codigo": "execucao_recusada",
    "mensagem": "Esta alteração já foi executada.",
}

_RESPOSTAS = {
    401: {
        "description": "Token ausente, inválido, expirado ou conta inexistente.",
        "headers": {
            "WWW-Authenticate": {
                "description": "Esquema exigido no cabeçalho Authorization.",
                "schema": {"type": "string", "example": "Bearer"},
            }
        },
        "content": {"application/json": {"example": _EXEMPLO_TOKEN}},
    },
    404: {
        "description": "A viagem ou a confirmação não pertence à conta do token.",
        "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
    },
    409: {
        "description": "A confirmação não pode ser aplicada de novo ou o roteiro mudou.",
        "content": {"application/json": {"example": _EXEMPLO_RECUSA}},
    },
}


def obter_execucao(pedido: Request) -> ExecucaoDeAlteracao:
    """Usa a fábrica da aplicação. A medição, quando ocorre, abre outra sessão."""

    return ExecucaoDeAlteracao(
        pedido.app.state.fabrica_de_sessoes,
        pedido.app.state.configuracao,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/confirmacoes",
    response_model=list[PlanoDeAlteracao],
    summary="Listar alterações pendentes da própria viagem",
    responses={401: _RESPOSTAS[401], 404: _RESPOSTAS[404]},
)
async def listar_confirmacoes(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ExecucaoDeAlteracao = Depends(obter_execucao),
) -> list[PlanoDeAlteracao]:
    """Devolve os planos que ainda podem ser confirmados. Não altera o roteiro.

    Aceita `limite` (1 a 100, padrão 20) e `deslocamento` (AUD-35).
    """

    return await servico.listar_pendentes(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.post(
    "/viagens/{id_da_viagem}/confirmacoes/{id_da_confirmacao}/execucao",
    dependencies=[Depends(cota_google)],
    response_model=ResultadoDaExecucao,
    summary="Confirmar e executar a alteração pendente",
    responses=_RESPOSTAS,
)
async def executar_confirmacao(
    id_da_viagem: Identificador,
    id_da_confirmacao: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ExecucaoDeAlteracao = Depends(obter_execucao),
) -> ResultadoDaExecucao:
    """Aplica a operação gravada na confirmação. O corpo não é lido."""

    return await servico.confirmar(usuario.id, id_da_viagem, id_da_confirmacao)


@roteador.post(
    "/viagens/{id_da_viagem}/confirmacoes/{id_da_confirmacao}/cancelamento",
    response_model=ResultadoDaExecucao,
    summary="Cancelar a alteração pendente",
    responses=_RESPOSTAS,
)
async def cancelar_confirmacao(
    id_da_viagem: Identificador,
    id_da_confirmacao: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ExecucaoDeAlteracao = Depends(obter_execucao),
) -> ResultadoDaExecucao:
    """Marca a confirmação como cancelada. O roteiro não muda."""

    return await servico.cancelar(usuario.id, id_da_viagem, id_da_confirmacao)
