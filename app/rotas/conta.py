"""Rotas da conta.

Agrupa usuário, preferência, notificação e configuração. O prefixo de cada
recurso entra com a primeira rota autorizada. A conta publica o cadastro,
o login, a leitura autenticada e os dados da própria conta: perfil,
preferências, avisos e configuração.
"""

from fastapi import APIRouter, Depends, Request

from app.autenticacao import obter_usuario_atual
from app.ip_do_cliente import ip_do_cliente
from app.erros import MENSAGEM_NAO_AUTENTICADO, CredenciaisInvalidas
from app.esquemas.usuario import (
    AcessoSaida,
    AlteracaoDeSenha,
    CadastroDeUsuario,
    CredenciaisDeAcesso,
    UsuarioSaida,
)
from app.rotas.dados_da_conta import roteador as roteador_dos_dados
from app.rotas.reautenticacao import conferindo_a_senha_atual
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario

roteador = APIRouter(tags=["Conta"])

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
    pedido: Request,
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Abre a conta. A resposta traz o cadastro criado, sem senha e sem hash.

    Limita as tentativas por e-mail, por IP do cliente e no total, por hora (429). O IP
    vem do cabeçalho `X-Viagen-IP-Cliente`, aceito só de um proxy confiável.
    """

    ip = ip_do_cliente(pedido, pedido.app.state.configuracao)
    pedido.app.state.limitador.registrar_cadastro(dados.email, ip)
    return await servico.cadastrar(dados, pedido.app.state.configuracao)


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
    """Confere as credenciais e devolve o token. Não grava o token.

    Depois de 5 falhas do mesmo e-mail **vindas do mesmo IP** em 15 minutos, as próximas
    tentativas desse par recebem 429 com `Retry-After` crescente; quem erra a senha de
    outra pessoa de um IP diferente não trava a dona da conta. Um teto por e-mail (20
    falhas em 15 minutos, de qualquer IP) contém o ataque distribuído. Não há bloqueio
    permanente e um login certo zera a contagem. Vale para e-mail existente ou não.
    """

    limitador = pedido.app.state.limitador
    ip = ip_do_cliente(pedido, pedido.app.state.configuracao)
    limitador.verificar_login(dados.email, ip)
    try:
        acesso = await servico.autenticar(dados, pedido.app.state.configuracao)
    except CredenciaisInvalidas:
        limitador.registrar_falha_de_login(dados.email, ip)
        raise
    limitador.registrar_sucesso_de_login(dados.email, ip)
    return acesso


_RESPOSTAS_DA_CONTA_AUTENTICADA = {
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
    "/auth/me",
    status_code=200,
    response_model=UsuarioSaida,
    summary="Consultar a conta autenticada",
    responses=_RESPOSTAS_DA_CONTA_AUTENTICADA,
)
async def consultar_conta_autenticada(
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
) -> UsuarioSaida:
    """Devolve a conta do token. O id não vem do cliente. Sem senha e sem hash."""

    return usuario


@roteador.post(
    "/auth/logout",
    status_code=204,
    summary="Sair da conta",
    responses=_RESPOSTAS_DA_CONTA_AUTENTICADA,
)
async def sair_da_conta(
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> None:
    """Encerra **todas** as sessões da conta (sobe `versao_do_token`). O token usado deixa de valer.

    Sem lista de tokens, não existe "sair só neste aparelho". Token já inválido: 401.
    """

    await servico.encerrar_sessoes(usuario.id)


_RESPOSTAS_DA_SENHA = {
    **_RESPOSTAS_DA_CONTA_AUTENTICADA,
    403: {
        "description": "A senha atual não confere. Não é sessão inválida.",
        "content": {
            "application/json": {
                "example": {"codigo": "senha_atual_incorreta", "mensagem": "A senha atual não confere."}
            }
        },
    },
    429: {"description": "Muitas tentativas. Veja `Retry-After`."},
}


@roteador.post(
    "/auth/senha",
    status_code=200,
    response_model=AcessoSaida,
    summary="Trocar a senha",
    responses=_RESPOSTAS_DA_SENHA,
)
async def trocar_a_senha(
    dados: AlteracaoDeSenha,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> AcessoSaida:
    """Exige a senha atual, aplica a política do cadastro e derruba as outras sessões.

    Devolve um token novo para a sessão atual continuar. Senha atual errada: 403
    `senha_atual_incorreta` e conta como falha de login (429 com `Retry-After`).
    """

    async with conferindo_a_senha_atual(pedido, usuario.email):
        return await servico.alterar_senha(usuario.id, dados, pedido.app.state.configuracao)


roteador.include_router(roteador_dos_dados)
