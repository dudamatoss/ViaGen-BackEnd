"""Trajetos, deslocamento do dia e leitura agregada do roteiro (a ordem dos blocos é a ordem de registro das rotas, fixada por teste).

A posse percorre a cadeia no serviço: conta, viagem, proposta, dia, parada e trajeto.
"""

from fastapi import APIRouter, Depends, Request

from app.rotas.cotas import cota_google, cota_google_so_medindo
from app.autenticacao import obter_usuario_atual
from app.esquemas.tipos import Identificador
from app.esquemas.deslocamento import (
    CalculoDoDia,
    DisponibilidadeDaProposta,
    DisponibilidadeDoDia,
    PedidoDoDia,
)
from app.esquemas.preencher_hospedagens import PreenchimentoDeHospedagens
from app.esquemas.roteiro_completo import RoteiroCompleto
from app.esquemas.trajeto import AtualizacaoDeTrajeto, CadastroDeTrajeto, TrajetoSaida
from app.esquemas.usuario import UsuarioSaida
from app.servicos.roteiro_completo import RoteiroCompletoServico
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.preencher_hospedagens import PreencherHospedagensServico
from app.servicos.trajeto import TrajetoServico
from app.rotas.respostas import RESPOSTAS_DE_AUSENCIA
from app.rotas.planejamento.dependencias import (
    obter_servico_de_deslocamento,
    obter_servico_de_preenchimento,
    obter_servico_de_roteiro_completo,
    obter_servico_de_trajeto,
)
from app.rotas.planejamento.respostas import RESPOSTAS_DE_CONFLITO

roteador = APIRouter(tags=["Viagem"])


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos",
    status_code=201,
    response_model=TrajetoSaida,
    summary="Cadastrar trajeto do próprio dia",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def cadastrar_trajeto(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: CadastroDeTrajeto,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> TrajetoSaida:
    """Liga duas paradas seguidas do dia da viagem do token."""

    return await servico.cadastrar(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, dados)


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/hospedagens/faltantes",
    dependencies=[Depends(cota_google_so_medindo)],
    response_model=PreenchimentoDeHospedagens,
    summary="Sugerir hospedagem nos destinos que estão sem (desligado por padrão)",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def preencher_hospedagens_faltantes(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: PreencherHospedagensServico = Depends(obter_servico_de_preenchimento),
) -> PreenchimentoDeHospedagens:
    """Idempotente. Sem `VIAGEN_PREENCHER_HOSPEDAGEM_ATIVA` responde os destinos como `desligado`, sem Google e sem gravar."""

    return await servico.preencher(usuario.id, id_da_viagem, id_da_proposta)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/roteiro-completo",
    response_model=RoteiroCompleto,
    summary="Ler a proposta completa (dias, paradas, lugares e trajetos) numa resposta",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_roteiro_completo(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: RoteiroCompletoServico = Depends(obter_servico_de_roteiro_completo),
) -> RoteiroCompleto:
    """Leitura agregada para o PDF. Só lê o banco: sem Google e sem cota. Posse como nas demais rotas (404 se alheio)."""

    return await servico.buscar(usuario.id, id_da_viagem, id_da_proposta)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/acoes-de-deslocamento",
    response_model=DisponibilidadeDaProposta,
    summary="Disponibilidade das ações de deslocamento de todos os dias",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def disponibilidade_da_proposta(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DeslocamentoServico = Depends(obter_servico_de_deslocamento),
) -> DisponibilidadeDaProposta:
    """Diz, por dia, se "Calcular deslocamentos" é possível. Sem chamada ao Google."""

    return await servico.disponibilidade_da_proposta(usuario.id, id_da_viagem, id_da_proposta)


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/acoes-de-deslocamento",
    response_model=DisponibilidadeDoDia,
    summary="Disponibilidade das ações de deslocamento do dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def disponibilidade_do_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DeslocamentoServico = Depends(obter_servico_de_deslocamento),
) -> DisponibilidadeDoDia:
    """Só lê o que já está gravado (parada e lugar). A mesma regra valida os POSTs de cálculo."""

    return await servico.disponibilidade_do_dia(usuario.id, id_da_viagem, id_da_proposta, id_do_dia)


@roteador.post(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/calculo",
    dependencies=[Depends(cota_google)],
    response_model=CalculoDoDia,
    summary="Calcular os deslocamentos consecutivos do dia",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def calcular_dia(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    dados: PedidoDoDia,
    pedido: Request,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: DeslocamentoServico = Depends(obter_servico_de_deslocamento),
) -> CalculoDoDia:
    """Mede a ordem atual do dia numa chamada e substitui os trajetos desse dia."""

    return await servico.calcular_dia(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        dados,
        pedido.app.state.configuracao,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
    response_model=TrajetoSaida,
    summary="Consultar trajeto do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def consultar_trajeto(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_do_trajeto: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> TrajetoSaida:
    """Lê o trajeto quando as duas pontas estão no dia da viagem do token."""

    return await servico.buscar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_do_trajeto,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_saida}/trajeto-de-saida",
    response_model=list[TrajetoSaida],
    summary="Consultar o trajeto de saída da própria parada",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_trajeto_de_saida(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_saida: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> list[TrajetoSaida]:
    """Devolve o trajeto que sai da parada, ou uma lista vazia."""

    return await servico.listar_por_saida(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_saida,
    )


@roteador.get(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas/{id_chegada}/trajeto-de-chegada",
    response_model=list[TrajetoSaida],
    summary="Consultar o trajeto de chegada da própria parada",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def listar_trajeto_de_chegada(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_chegada: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> list[TrajetoSaida]:
    """Devolve o trajeto que chega na parada, ou uma lista vazia."""

    return await servico.listar_por_chegada(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_chegada,
    )


@roteador.patch(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
    response_model=TrajetoSaida,
    summary="Alterar trajeto do próprio dia",
    responses=RESPOSTAS_DE_CONFLITO,
)
async def atualizar_trajeto(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_do_trajeto: Identificador,
    dados: AtualizacaoDeTrajeto,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> TrajetoSaida:
    """Grava os campos enviados. As pontas precisam continuar no mesmo dia."""

    return await servico.atualizar(
        usuario.id,
        id_da_viagem,
        id_da_proposta,
        id_do_dia,
        id_do_trajeto,
        dados,
    )


@roteador.delete(
    "/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos/{id_do_trajeto}",
    status_code=204,
    summary="Excluir trajeto do próprio dia",
    responses=RESPOSTAS_DE_AUSENCIA,
)
async def excluir_trajeto(
    id_da_viagem: Identificador,
    id_da_proposta: Identificador,
    id_do_dia: Identificador,
    id_do_trajeto: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: TrajetoServico = Depends(obter_servico_de_trajeto),
) -> None:
    """Apaga o trajeto do dia da viagem do token."""

    await servico.excluir(usuario.id, id_da_viagem, id_da_proposta, id_do_dia, id_do_trajeto)
