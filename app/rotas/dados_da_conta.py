"""Consulta e alteração da própria conta.

O id de quem pede sai de `obter_usuario_atual`. O UUID do caminho é só o
alvo. Se os dois diferem, o serviço responde como recurso inexistente e
não lê a outra conta.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError

from app.autenticacao import obter_usuario_atual
from app.erros import MENSAGEM_CONFLITO, MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO
from app.esquemas.configuracao import AtualizacaoDeConfiguracao, CadastroDeConfiguracao, ConfiguracaoSaida
from app.esquemas.notificacao import (
    AtualizacaoDeNotificacao,
    CadastroDeNotificacao,
    NotificacaoSaida,
)
from app.esquemas.preferencia import (
    AtualizacaoDePreferencia,
    CadastroDePreferencia,
    PreferenciaSaida,
)
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import AtualizacaoDeUsuario, ExclusaoDeConta, UsuarioSaida
from app.rotas.reautenticacao import conferindo_a_senha_atual
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.base import dependencia_do_servico
from app.servicos.configuracao import ConfiguracaoServico
from app.servicos.notificacao import NotificacaoServico
from app.servicos.preferencia import PreferenciaServico
from app.servicos.usuario import UsuarioServico, obter_servico_de_usuario

roteador = APIRouter(tags=["Conta"])
obter_servico_de_preferencia = dependencia_do_servico(PreferenciaServico)
obter_servico_de_notificacao = dependencia_do_servico(NotificacaoServico)
obter_servico_de_configuracao = dependencia_do_servico(ConfiguracaoServico)

_EXEMPLO_AUSENTE = {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
_EXEMPLO_CONFLITO = {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
_EXEMPLO_TOKEN = {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}

_RESPOSTAS_DO_TOKEN = {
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
}
_RESPOSTAS_DE_AUSENCIA = {
    **_RESPOSTAS_DO_TOKEN,
    404: {
        "description": "O alvo não é a conta do token, ou o registro não existe.",
        "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
    },
}
_RESPOSTAS_DE_GRAVACAO = {
    **_RESPOSTAS_DE_AUSENCIA,
    409: {
        "description": "A linha já existe ou a gravação viola uma regra já existente.",
        "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
    },
}


def _exigir_idioma_e_aparencia(dados: AtualizacaoDeConfiguracao) -> None:
    """A alteração da conta substitui os dois campos. Omissão responde 422."""

    faltando = [
        campo
        for campo in ("idioma", "aparencia_da_tela")
        if not dados.foi_informado(campo)
    ]
    if not faltando:
        return
    raise RequestValidationError(
        [
            {
                "type": "missing",
                "loc": ("body", campo),
                "msg": "Field required",
                "input": None,
            }
            for campo in faltando
        ]
    )


@roteador.get(
    "/usuarios/{identificador}",
    response_model=UsuarioSaida,
    summary="Consultar a própria conta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_usuario(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Devolve a conta quando o caminho é o id do token. Sem senha e sem hash."""

    return await servico.buscar(usuario.id, identificador)


@roteador.patch(
    "/usuarios/{identificador}",
    response_model=UsuarioSaida,
    summary="Alterar a própria conta",
    responses=_RESPOSTAS_DE_GRAVACAO,
)
async def atualizar_usuario(
    identificador: Identificador,
    dados: AtualizacaoDeUsuario,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> UsuarioSaida:
    """Grava só os campos enviados. Campo interno e senha ficam fora do contrato.

    Trocar o `email` exige `senha_atual` (422 se falta, 403 `senha_atual_incorreta` se errada, e a
    falha conta no limitador do login). A senha é conferida antes da unicidade (409).
    """

    troca_o_email = (
        identificador == usuario.id
        and dados.foi_informado("email")
        and dados.email.lower() != usuario.email.lower()
    )
    if not troca_o_email:
        return await servico.atualizar(usuario.id, identificador, dados)
    async with conferindo_a_senha_atual(pedido, usuario.email):
        return await servico.atualizar(usuario.id, identificador, dados)


_RESPOSTAS_DA_EXCLUSAO = {
    **_RESPOSTAS_DE_AUSENCIA,
    403: {
        "description": "A senha atual não confere.",
        "content": {
            "application/json": {
                "example": {"codigo": "senha_atual_incorreta", "mensagem": "A senha atual não confere."}
            }
        },
    },
    429: {"description": "Muitas tentativas. Veja `Retry-After`."},
}


@roteador.delete(
    "/usuarios/{identificador}",
    status_code=204,
    summary="Excluir a própria conta",
    responses=_RESPOSTAS_DA_EXCLUSAO,
)
async def excluir_usuario(
    identificador: Identificador,
    dados: ExclusaoDeConta,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: UsuarioServico = Depends(obter_servico_de_usuario),
) -> None:
    """Exclui a conta e, em cascata, tudo que é dela (viagens, roteiros, conversas, avisos...).

    Exige a senha atual no corpo. O catálogo de lugares fica intacto. Conta alheia: 404. A
    exclusão é física e não alcança cópias de segurança já feitas.
    """

    if identificador != usuario.id:
        await servico.excluir(usuario.id, identificador, dados.senha_atual)  # 404, sem ler a outra conta
        return
    async with conferindo_a_senha_atual(pedido, usuario.email):
        await servico.excluir(usuario.id, identificador, dados.senha_atual)


@roteador.post(
    "/usuarios/{identificador}/preferencias",
    status_code=201,
    response_model=PreferenciaSaida,
    summary="Cadastrar as próprias preferências",
    responses=_RESPOSTAS_DE_GRAVACAO,
)
async def cadastrar_preferencias(
    identificador: Identificador,
    dados: CadastroDePreferencia,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PreferenciaServico = Depends(obter_servico_de_preferencia),
) -> PreferenciaSaida:
    """Cria a única linha da conta do token."""

    return await servico.cadastrar(usuario.id, identificador, dados)


@roteador.get(
    "/usuarios/{identificador}/preferencias",
    response_model=PreferenciaSaida | None,
    summary="Consultar as próprias preferências",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_preferencias(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PreferenciaServico = Depends(obter_servico_de_preferencia),
) -> PreferenciaSaida | None:
    """Devolve a linha da conta. Conta do token sem linha responde nulo."""

    return await servico.buscar(usuario.id, identificador)


@roteador.patch(
    "/usuarios/{identificador}/preferencias",
    response_model=PreferenciaSaida,
    summary="Alterar as próprias preferências",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_preferencias(
    identificador: Identificador,
    dados: AtualizacaoDePreferencia,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PreferenciaServico = Depends(obter_servico_de_preferencia),
) -> PreferenciaSaida:
    """Grava só os campos enviados da conta do token."""

    return await servico.atualizar(usuario.id, identificador, dados)


@roteador.delete(
    "/usuarios/{identificador}/preferencias",
    status_code=204,
    summary="Excluir as próprias preferências",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_preferencias(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PreferenciaServico = Depends(obter_servico_de_preferencia),
) -> None:
    """Apaga a linha da conta do token. A conta permanece."""

    await servico.excluir(usuario.id, identificador)


@roteador.post(
    "/usuarios/{identificador}/notificacoes",
    status_code=201,
    response_model=NotificacaoSaida,
    summary="Cadastrar os próprios avisos",
    responses=_RESPOSTAS_DE_GRAVACAO,
)
async def cadastrar_notificacoes(
    identificador: Identificador,
    dados: CadastroDeNotificacao,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: NotificacaoServico = Depends(obter_servico_de_notificacao),
) -> NotificacaoSaida:
    """Cria a única linha de interruptores da conta do token."""

    return await servico.cadastrar(usuario.id, identificador, dados)


@roteador.get(
    "/usuarios/{identificador}/notificacoes",
    response_model=list[NotificacaoSaida],
    summary="Listar os próprios avisos",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_notificacoes(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: NotificacaoServico = Depends(obter_servico_de_notificacao),
) -> list[NotificacaoSaida]:
    """Devolve a linha da conta, ou uma lista vazia. Não há caixa de mensagens.

    Aceita `limite` e `deslocamento` como as outras listas (AUD-35). A conta
    tem no máximo uma linha, então `deslocamento` maior que 0 devolve lista vazia.
    """

    linhas = await servico.listar(usuario.id, identificador)
    return linhas[pagina.deslocamento : pagina.deslocamento + pagina.limite]


@roteador.patch(
    "/usuarios/{identificador}/notificacoes",
    response_model=NotificacaoSaida,
    summary="Alterar os próprios avisos",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_notificacoes(
    identificador: Identificador,
    dados: AtualizacaoDeNotificacao,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: NotificacaoServico = Depends(obter_servico_de_notificacao),
) -> NotificacaoSaida:
    """Grava só os interruptores enviados. Não há marcação de leitura."""

    return await servico.atualizar(usuario.id, identificador, dados)


@roteador.delete(
    "/usuarios/{identificador}/notificacoes",
    status_code=204,
    summary="Excluir os próprios avisos",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_notificacoes(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: NotificacaoServico = Depends(obter_servico_de_notificacao),
) -> None:
    """Apaga a linha de interruptores. A conta permanece."""

    await servico.excluir(usuario.id, identificador)


@roteador.post(
    "/usuarios/{identificador}/configuracao",
    status_code=201,
    response_model=ConfiguracaoSaida,
    summary="Cadastrar a própria configuração",
    responses=_RESPOSTAS_DE_GRAVACAO,
)
async def cadastrar_configuracao(
    identificador: Identificador,
    dados: CadastroDeConfiguracao,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConfiguracaoServico = Depends(obter_servico_de_configuracao),
) -> ConfiguracaoSaida:
    """Cria a linha de idioma e aparência da conta do token."""

    return await servico.cadastrar(
        usuario.id,
        identificador,
        idioma=dados.idioma,
        aparencia_da_tela=dados.aparencia_da_tela,
        tamanho_da_fonte=dados.tamanho_da_fonte,
    )


@roteador.get(
    "/usuarios/{identificador}/configuracao",
    response_model=ConfiguracaoSaida | None,
    summary="Consultar a própria configuração",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_configuracao(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConfiguracaoServico = Depends(obter_servico_de_configuracao),
) -> ConfiguracaoSaida | None:
    """Devolve idioma e aparência. Conta do token sem linha responde nulo."""

    return await servico.buscar(usuario.id, identificador)


@roteador.patch(
    "/usuarios/{identificador}/configuracao",
    response_model=ConfiguracaoSaida,
    summary="Alterar a própria configuração",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_configuracao(
    identificador: Identificador,
    dados: AtualizacaoDeConfiguracao,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConfiguracaoServico = Depends(obter_servico_de_configuracao),
) -> ConfiguracaoSaida:
    """Substitui idioma e aparência (os dois entram no corpo). `tamanho_da_fonte` é opcional: ausente conserva."""

    _exigir_idioma_e_aparencia(dados)
    idioma = dados.idioma
    aparencia = dados.aparencia_da_tela
    if not isinstance(idioma, str) or not isinstance(aparencia, str):
        raise RequestValidationError(
            [
                {
                    "type": "missing",
                    "loc": ("body", campo),
                    "msg": "Field required",
                    "input": None,
                }
                for campo, valor in (
                    ("idioma", idioma),
                    ("aparencia_da_tela", aparencia),
                )
                if not isinstance(valor, str)
            ]
        )
    return await servico.atualizar(
        usuario.id,
        identificador,
        idioma=idioma,
        aparencia_da_tela=aparencia,
        tamanho_da_fonte=dados.tamanho_da_fonte if dados.foi_informado("tamanho_da_fonte") else None,
    )


@roteador.delete(
    "/usuarios/{identificador}/configuracao",
    status_code=204,
    summary="Excluir a própria configuração",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_configuracao(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConfiguracaoServico = Depends(obter_servico_de_configuracao),
) -> None:
    """Apaga a linha de idioma e aparência. A conta permanece."""

    await servico.excluir(usuario.id, identificador)
