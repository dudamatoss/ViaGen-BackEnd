"""Dias de uma proposta.

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.dia_roteiro import AtualizacaoDeDiaRoteiro, CadastroDeDiaRoteiro, DiaRoteiroSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import obter_servico_de_dia
from app.rotas.planejamento.respostas import RESPOSTAS_DE_CONFLITO

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
    status_code=201,
    response_model=DiaRoteiroSaida,
    summary="Cadastrar dia da própria proposta",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def cadastrar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    dados: CadastroDeDiaRoteiro,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Grava o dia quando a proposta é da viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, id_da_proposta, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias",
    response_model=list[DiaRoteiroSaida],
    summary="Listar dias da própria proposta",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_dias(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> list[DiaRoteiroSaida]:
    """Devolve a página de dias da proposta da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    response_model=DiaRoteiroSaida,
    summary="Consultar dia da própria proposta",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Lê o dia quando a cadeia viagem e proposta é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia)


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    response_model=DiaRoteiroSaida,
    summary="Alterar dia da própria proposta",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def atualizar_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: AtualizacaoDeDiaRoteiro,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> DiaRoteiroSaida:
    """Grava os campos enviados e confere a data com o início da proposta."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, dados)


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}",
    status_code=204,
    summary="Excluir dia da própria proposta",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DiaRoteiroServico = Depends(obter_servico_de_dia),
) -> None:
    """Apaga o dia. Os outros mantêm o número."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta, id_do_dia)
