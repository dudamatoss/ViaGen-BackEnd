"""Paradas de um dia.

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import Query, APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.parada import AtualizacaoDeParada, CadastroDeParada, ParadaSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.parada import ParadaServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import obter_servico_de_parada

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
    status_code=201,
    response_model=ParadaSaida,
    summary="Cadastrar parada do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: CadastroDeParada,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Grava a parada quando o dia pertence à viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas",
    response_model=list[ParadaSaida],
    summary="Listar paradas do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_paradas(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> list[ParadaSaida]:
    """Devolve a página de paradas do dia da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    response_model=ParadaSaida,
    summary="Consultar parada do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Lê a parada quando a cadeia até a viagem é da conta do token."""

    return await servico.buscar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_da_parada,
    )


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    response_model=ParadaSaida,
    summary="Alterar parada do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def atualizar_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    dados: AtualizacaoDeParada,
    confirmar_remocao_de_obrigatorio: bool = Query(
        default=False,
        description="T18: confirma trocar o tipo ou o lugar de um ponto escolhido pela pessoa (senão 409 `ponto_obrigatorio`).",
    ),
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> ParadaSaida:
    """Grava os campos enviados. O dia não muda."""

    return await servico.atualizar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_da_parada,
        dados,
        confirmar_remocao_de_obrigatorio=confirmar_remocao_de_obrigatorio,
    )


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_da_parada}",
    status_code=204,
    summary="Excluir parada do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_parada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_da_parada: Identificador,
    confirmar_remocao_de_obrigatorio: bool = Query(
        default=False,
        description="T18: confirma remover um ponto escolhido pela pessoa (senão 409 `ponto_obrigatorio`).",
    ),
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: ParadaServico = Depends(obter_servico_de_parada),
) -> None:
    """Apaga a parada. As outras mantêm a ordem."""

    await servico.excluir(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_da_parada,
        confirmar_remocao_de_obrigatorio=confirmar_remocao_de_obrigatorio,
    )
