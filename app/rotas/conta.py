"""Rotas da conta.

Agrupa usuário, preferência, notificação e configuração. O prefixo de cada
recurso entra com a primeira rota autorizada. A conta publica o cadastro e o
login. Preferências, notificações, configurações, consulta, alteração e
exclusão continuam sem rota: o serviço exige o id de quem pede, e esse id
só pode vir da autenticação.
"""

from fastapi import APIRouter, Depends, Request

from app.esquemas.usuario import (
    AcessoSaida,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioSaida,
)
from app.servicos.base import dependencia_do_servico
from app.servicos.usuario import UsuarioServico

roteador = APIRouter(tags=["Conta"])
obter_servico_de_usuario = dependencia_do_servico(UsuarioServico)

_RESPOSTAS_DO_CADASTRO = {
    409: {
        "description": (
            "O e-mail já está cadastrado ou a gravação viola uma regra já existente."
        ),
        "content": {
            "application/json": {
                "example": {
                    "codigo": "conflito",
                    "mensagem": "Os dados conflitam com uma regra já gravada.",
                }
            }
        },
    },
}


@roteador.post(
    "/auth/registrar",
    status_code=201,
    response_model=UsuarioSaida,
    summary="Cadastrar usuário",
    responses=_RESPOSTAS_DO_CADASTRO,
)
@roteador.post(
    "/usuarios",
    status_code=201,
    response_model=UsuarioSaida,
    summary="Cadastrar usuário",
    responses=_RESPOSTAS_DO_CADASTRO,
)
async def cadastrar_usuario(
    dados: CadastroDeUsuario,
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Abre a conta. A resposta traz o cadastro criado, sem senha e sem hash."""

    return await servico.cadastrar(dados)


_RESPOSTAS_DO_LOGIN = {
    401: {
        "description": "E-mail ou senha não conferem. A mensagem não diz qual dos dois falhou.",
        "content": {
            "application/json": {
                "example": {
                    "codigo": "credenciais_invalidas",
                    "mensagem": "Credenciais inválidas.",
                }
            }
        },
    },
}


@roteador.post(
    "/auth/login",
    status_code=200,
    response_model=AcessoSaida,
    summary="Entrar na conta",
    responses=_RESPOSTAS_DO_LOGIN,
)
async def autenticar_usuario(
    dados: CredenciaisDeAcesso,
    pedido: Request,
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> AcessoSaida:
    """Confere as credenciais e devolve o token. Não grava o token."""

    return await servico.autenticar(dados, pedido.app.state.configuracao)
