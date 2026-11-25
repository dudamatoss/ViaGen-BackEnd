"""Propostas de roteiro da viagem e a proposta atual.

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import APIRouter, Depends

from app.autenticacao import obter_usuario_atual
from app.esquemas.proposta import AtualizacaoDeProposta, CadastroDeProposta, PropostaDetalhe, PropostaSaida
from app.esquemas.tipos import Identificador
from app.esquemas.usuario import UsuarioSaida
from app.rotas.dependencias import Pagina, paginacao
from app.servicos.proposta import PropostaServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import obter_servico_de_proposta
from app.rotas.planejamento.respostas import RESPOSTAS_DE_CONFLITO

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/viagens/{id_da_viagem}/propostas",
    status_code=201,
    response_model=PropostaSaida,
    summary="Cadastrar proposta da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def cadastrar_proposta(
    id_da_viagem: Identificador,
    dados: CadastroDeProposta,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Cria a versão sem marcá-la como atual."""

    return await servico.cadastrar(usuario.id, id_da_viagem, dados)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas",
    response_model=list[PropostaSaida],
    summary="Listar propostas da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_propostas(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    pagina: Pagina = Depends(paginacao),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> list[PropostaSaida]:
    """Devolve o histórico de versões da viagem do token."""

    return await servico.listar(
        usuario.id,
        id_da_viagem,
        limite=pagina.limite,
        deslocamento=pagina.deslocamento,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/atual",
    response_model=PropostaSaida | None,
    summary="Consultar a proposta atual da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_proposta_atual(
    id_da_viagem: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida | None:
    """Devolve a versão marcada. Viagem do token sem marca responde nulo."""

    return await servico.buscar_atual(usuario.id, id_da_viagem)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    response_model=PropostaSaida,
    summary="Consultar proposta da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Lê a versão quando a viagem é da conta do token."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/detalhe",
    response_model=PropostaDetalhe,
    summary="Detalhar proposta da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def detalhar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaDetalhe:
    """Devolve a versão e os dias já gravados."""

    return await servico.detalhar(usuario.id, id_da_viagem, id_da_proposta)


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    response_model=PropostaSaida,
    summary="Alterar proposta da própria viagem",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def atualizar_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    dados: AtualizacaoDeProposta,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Grava data, duração e status enviados. A marca de atual permanece."""

    return await servico.atualizar(usuario.id, id_da_viagem, id_da_proposta, dados)


@roteador.put(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/atual",
    response_model=PropostaSaida,
    summary="Definir a proposta atual da própria viagem",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def definir_proposta_atual(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> PropostaSaida:
    """Marca a versão visível e desmarca a anterior na mesma transação."""

    return await servico.definir_atual(usuario.id, id_da_viagem, id_da_proposta)


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}",
    status_code=204,
    summary="Excluir proposta da própria viagem",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PropostaServico = Depends(obter_servico_de_proposta),
) -> None:
    """Apaga a versão da viagem do token."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta)
