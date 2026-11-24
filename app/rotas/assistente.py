"""Rotas do assistente da viagem autenticada.

Conversa, mensagem, geração, chamada à IA e aviso de roteiro exigem o
token. Mensagem, geração, chamada à IA e aviso são só de leitura nesta API:
quem grava é o servidor (assistente e geração de roteiro). Não há rota
pública de escrita para eles (AUD-16). O id de quem pede sai de
`obter_usuario_atual`. Os UUIDs do caminho são alvos. A posse percorre a viagem no serviço. A geração de roteiro abre
sessões curtas na fábrica da aplicação para a espera do modelo ficar fora
do banco.
"""

from fastapi import APIRouter, Depends, Request

from app.rotas.cotas import cota_da_geracao
from app.rotas.cotas import cota_do_assistente
from app.autenticacao import obter_usuario_atual
from app.configuracao import janela_de_geracao_em_curso
from app.limitador import CATEGORIA_GERACAO
from app.erros import MENSAGEM_CONFLITO, MENSAGEM_NAO_AUTENTICADO, MENSAGEM_NAO_ENCONTRADO
from app.esquemas.assistente import PedidoDoAssistente, TurnoDoAssistenteSaida
from app.esquemas.aviso_roteiro import AvisoRoteiroSaida
from app.esquemas.chamada_ia import ChamadaIASaida
from app.esquemas.conversa import ConversaSaida
from app.esquemas.geracao import GeracaoSaida
from app.esquemas.geracao_roteiro import GeracaoDeRoteiroSaida
from app.esquemas.mensagem import MensagemSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.ia.assistente import AssistenteServico
from app.ia.orquestrador import GeracaoDeRoteiroServico
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.aviso_roteiro import AvisoRoteiroServico
from app.servicos.base import dependencia_do_servico
from app.servicos.chamada_ia import ChamadaIAServico
from app.servicos.conversa import ConversaServico
from app.servicos.geracao import GeracaoServico
from app.servicos.mensagem import MensagemServico

roteador = APIRouter(tags=["Assistente"])
obter_servico_de_conversa = dependencia_do_servico(ConversaServico)
obter_servico_de_mensagem = dependencia_do_servico(MensagemServico)
obter_servico_de_geracao = dependencia_do_servico(GeracaoServico)
obter_servico_de_chamada = dependencia_do_servico(ChamadaIAServico)
obter_servico_de_aviso = dependencia_do_servico(AvisoRoteiroServico)


def obter_geracao_de_roteiro(pedido: Request) -> GeracaoDeRoteiroServico:
    """Usa a fábrica da aplicação. A rota não segura uma sessão durante o modelo."""

    return GeracaoDeRoteiroServico(
        pedido.app.state.fabrica_de_sessoes,
        pedido.app.state.configuracao,
    )


def obter_assistente(pedido: Request) -> AssistenteServico:
    """Usa a fábrica da aplicação. A espera do modelo fica fora da sessão."""

    return AssistenteServico(
        pedido.app.state.fabrica_de_sessoes,
        pedido.app.state.configuracao,
    )

_EXEMPLO_AUSENTE = {"codigo": "nao_encontrado", "mensagem": MENSAGEM_NAO_ENCONTRADO}
_EXEMPLO_CONFLITO = {"codigo": "conflito", "mensagem": MENSAGEM_CONFLITO}
_EXEMPLO_TOKEN = {"codigo": "nao_autenticado", "mensagem": MENSAGEM_NAO_AUTENTICADO}

_RESPOSTAS_DE_AUSENCIA = {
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
        "description": "O alvo não pertence à conta do token, ou o registro não existe.",
        "content": {"application/json": {"example": _EXEMPLO_AUSENTE}},
    },
}
_RESPOSTAS_DE_CONFLITO = {
    **_RESPOSTAS_DE_AUSENCIA,
    409: {
        "description": "A gravação viola uma regra já existente do assistente.",
        "content": {"application/json": {"example": _EXEMPLO_CONFLITO}},
    },
}


@roteador.post(
    "/viagens/{id_da_viagem}/conversa",
    status_code=201,
    response_model=ConversaSaida,
    summary="Abrir a conversa da própria viagem",
    responses=_RESPOSTAS_DE_CONFLITO,
)
async def cadastrar_conversa(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConversaServico = Depends(obter_servico_de_conversa),
) -> ConversaSaida:
    """Abre a única conversa da viagem do token. Não cria mensagem."""

    return await servico.cadastrar(usuario.id, id_da_viagem)


@roteador.get(
    "/viagens/{id_da_viagem}/conversa",
    response_model=ConversaSaida | None,
    summary="Consultar a conversa da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_conversa_da_viagem(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConversaServico = Depends(obter_servico_de_conversa),
) -> ConversaSaida | None:
    """Devolve a conversa da viagem do token. Sem conversa, responde nulo."""

    return await servico.buscar_da_viagem(usuario.id, id_da_viagem)


@roteador.get(
    "/viagens/{id_da_viagem}/conversa/{id_da_conversa}",
    response_model=ConversaSaida,
    summary="Consultar a conversa pelo identificador",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_conversa(
    id_da_viagem: Identificador,
    id_da_conversa: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConversaServico = Depends(obter_servico_de_conversa),
) -> ConversaSaida:
    """Lê a conversa quando ela é a da viagem do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_conversa)


@roteador.delete(
    "/viagens/{id_da_viagem}/conversa/{id_da_conversa}",
    status_code=204,
    summary="Excluir a conversa da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def excluir_conversa(
    id_da_viagem: Identificador,
    id_da_conversa: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ConversaServico = Depends(obter_servico_de_conversa),
) -> None:
    """Apaga a conversa da viagem do token. As mensagens saem pelo banco."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_conversa)


@roteador.get(
    "/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens",
    response_model=list[MensagemSaida],
    summary="Listar mensagens da própria conversa",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_mensagens(
    id_da_viagem: Identificador,
    id_da_conversa: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: MensagemServico = Depends(obter_servico_de_mensagem),
) -> list[MensagemSaida]:
    """Devolve a página de falas da conversa da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_conversa,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens/{id_da_mensagem}",
    response_model=MensagemSaida,
    summary="Consultar mensagem da própria conversa",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_mensagem(
    id_da_viagem: Identificador,
    id_da_conversa: Identificador,
    id_da_mensagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: MensagemServico = Depends(obter_servico_de_mensagem),
) -> MensagemSaida:
    """Lê a fala quando a conversa é da viagem do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_conversa, id_da_mensagem)


@roteador.post(
    "/viagens/{id_da_viagem}/assistente",
    dependencies=[Depends(cota_do_assistente)],
    status_code=201,
    response_model=TurnoDoAssistenteSaida,
    summary="Enviar mensagem ao assistente da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def conversar_com_assistente(
    id_da_viagem: Identificador,
    dados: PedidoDoAssistente,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: AssistenteServico = Depends(obter_assistente),
) -> TurnoDoAssistenteSaida:
    """Responde o turno da viagem do token.

    Uma alteração validada volta com a confirmação pendente. O roteiro não
    muda neste pedido. Se o modelo pedir pesquisa, deslocamento ou ordem, o
    texto publicado é o da leitura verificada. Essa leitura não grava lugar,
    parada nem trajeto. O histórico já publicado continua em `GET` da
    conversa e das mensagens.
    """

    return await servico.conversar(usuario.id, id_da_viagem, dados.texto, dados.acao)


@roteador.post(
    "/viagens/{id_da_viagem}/geracoes/roteiro",
    dependencies=[Depends(cota_da_geracao)],
    status_code=201,
    response_model=GeracaoDeRoteiroSaida,
    summary="Gerar rascunho de roteiro da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def gerar_roteiro(
    id_da_viagem: Identificador,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: GeracaoDeRoteiroServico = Depends(obter_geracao_de_roteiro),
) -> GeracaoDeRoteiroSaida:
    """Pede um candidato à IA e grava rascunho só depois da validação.

    Não recebe corpo e não consulta o Google. O dono é o token.
    A proposta vigente não é substituída.
    """

    return await servico.gerar(
        usuario.id,
        id_da_viagem,
        ao_devolver_a_aberta=lambda: pedido.app.state.limitador.devolver(
            str(usuario.id), CATEGORIA_GERACAO
        ),
    )


@roteador.get(
    "/viagens/{id_da_viagem}/geracoes",
    response_model=list[GeracaoSaida],
    summary="Listar gerações da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_geracoes(
    id_da_viagem: Identificador,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: GeracaoServico = Depends(obter_servico_de_geracao),
) -> list[GeracaoSaida]:
    """Devolve a página de tentativas da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
        janela_em_curso=janela_de_geracao_em_curso(pedido.app.state.configuracao),
    )


@roteador.get(
    "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}",
    response_model=GeracaoSaida,
    summary="Consultar geração da própria viagem",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_geracao(
    id_da_viagem: Identificador,
    id_da_geracao: Identificador,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: GeracaoServico = Depends(obter_servico_de_geracao),
) -> GeracaoSaida:
    """Lê a tentativa quando ela pertence à viagem do token."""

    return await servico.buscar(
        usuario.id,
        id_da_viagem,
        id_da_geracao,
        janela_em_curso=janela_de_geracao_em_curso(pedido.app.state.configuracao),
    )


@roteador.get(
    "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia",
    response_model=list[ChamadaIASaida],
    summary="Listar chamadas da própria geração",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_chamadas(
    id_da_viagem: Identificador,
    id_da_geracao: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ChamadaIAServico = Depends(obter_servico_de_chamada),
) -> list[ChamadaIASaida]:
    """Devolve a página de chamadas da geração da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_geracao,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia/{id_da_chamada}",
    response_model=ChamadaIASaida,
    summary="Consultar chamada da própria geração",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_chamada(
    id_da_viagem: Identificador,
    id_da_geracao: Identificador,
    id_da_chamada: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ChamadaIAServico = Depends(obter_servico_de_chamada),
) -> ChamadaIASaida:
    """Lê a chamada quando a geração é da viagem do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_geracao, id_da_chamada)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos",
    response_model=list[AvisoRoteiroSaida],
    summary="Listar avisos da própria proposta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def listar_avisos(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: AvisoRoteiroServico = Depends(obter_servico_de_aviso),
) -> list[AvisoRoteiroSaida]:
    """Devolve a página de avisos da proposta da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos/{id_do_aviso}",
    response_model=AvisoRoteiroSaida,
    summary="Consultar aviso da própria proposta",
    responses=_RESPOSTAS_DE_AUSENCIA,
)
async def consultar_aviso(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_aviso: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: AvisoRoteiroServico = Depends(obter_servico_de_aviso),
) -> AvisoRoteiroSaida:
    """Lê o aviso quando a proposta é da viagem do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta, id_do_aviso)
