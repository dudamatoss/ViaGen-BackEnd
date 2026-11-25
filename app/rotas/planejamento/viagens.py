"""Viagem do usuário: cadastro, listagem, consulta, alteração e exclusão.

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.esquemas.viagem import AtualizacaoDeViagem, CadastroDeViagem, ViagemSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.viagem import ViagemServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import obter_servico_de_viagem

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/usuarios/{identificador}/viagens",
    status_code=201,
    response_model=ViagemSaida,
    summary="Cadastrar a própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_viagem(
    identificador: Identificador,
    dados: CadastroDeViagem,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Abre a viagem na conta do token. O corpo não escolhe o dono."""

    return await servico.cadastrar(usuario.id, identificador, dados)


@roteador.get(
    "/usuarios/{identificador}/viagens",
    response_model=list[ViagemSaida],
    summary="Listar as próprias viagens",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_viagens(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> list[ViagemSaida]:
    """Devolve a página da conta do token. Outra conta responde como ausente."""

    return await servico.listar(
        usuario.id,
        identificador,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}",
    response_model=ViagemSaida,
    summary="Consultar a própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_viagem(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Lê a viagem quando ela é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem)


@roteador.patch(
    "/viagens/{id_da_viagem}",
    response_model=ViagemSaida,
    summary="Alterar a própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_viagem(
    id_da_viagem: Identificador,
    dados: AtualizacaoDeViagem,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> ViagemSaida:
    """Grava só os campos enviados. O dono não muda."""

    return await servico.atualizar(usuario.id, id_da_viagem, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}",
    status_code=204,
    summary="Excluir a própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_viagem(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ViagemServico = Depends(obter_servico_de_viagem),
) -> None:
    """Apaga a viagem da conta do token. Os filhos saem pelo banco."""

    await servico.excluir(usuario.id, id_da_viagem)
