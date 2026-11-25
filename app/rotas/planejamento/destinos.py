"""Destinos da viagem, inclusive a reordenação.

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.destino import AtualizacaoDeDestino, CadastroDeDestino, DestinoSaida, ReordenacaoDeDestinos
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.destino import DestinoServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import obter_servico_de_destino
from app.rotas.planejamento.respostas import RESPOSTAS_DE_CONFLITO

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/viagens/{id_da_viagem}/destinos",
    status_code=201,
    response_model=DestinoSaida,
    summary="Cadastrar destino da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_destino(
    id_da_viagem: Identificador,
    dados: CadastroDeDestino,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Acrescenta o destino no fim da viagem do token.

    O corpo antigo, só com o nome, continua válido. País, sigla, cidade,
    Place ID e dias entram no mesmo cadastro quando o cliente os envia.
    """

    return await servico.cadastrar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/destinos",
    response_model=list[DestinoSaida],
    summary="Listar destinos da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_destinos(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> list[DestinoSaida]:
    """Devolve a página de destinos da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.put(
    "/viagens/{id_da_viagem}/destinos/ordem",
    response_model=list[DestinoSaida],
    summary="Reordenar destinos da própria viagem",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def reordenar_destinos(
    id_da_viagem: Identificador,
    dados: ReordenacaoDeDestinos,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> list[DestinoSaida]:
    """Reescreve a ordem dos destinos da viagem do token."""

    return await servico.reordenar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    response_model=DestinoSaida,
    summary="Consultar destino da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Lê o destino quando a viagem é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_do_destino)


@roteador.patch(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    response_model=DestinoSaida,
    summary="Alterar destino da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    dados: AtualizacaoDeDestino,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> DestinoSaida:
    """Grava só os campos enviados. A posição e a viagem permanecem."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_do_destino, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}/destinos/{id_do_destino}",
    status_code=204,
    summary="Excluir destino da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_destino(
    id_da_viagem: Identificador,
    id_do_destino: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DestinoServico = Depends(obter_servico_de_destino),
) -> None:
    """Apaga o destino e renumera os restantes da viagem do token."""

    await servico.excluir(usuario.id, id_da_viagem, id_do_destino)
