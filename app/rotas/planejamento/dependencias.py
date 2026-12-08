"""Dependências do FastAPI que montam cada serviço do planejamento com a sessão do pedido."""

from fastapi import Request

from app.servicos.base import dependencia_do_servico
from app.servicos.destino import DestinoServico
from app.servicos.dia_roteiro import DiaRoteiroServico
from app.servicos.parada import ParadaServico
from app.servicos.preencher_hospedagens import PreencherHospedagensServico
from app.servicos.proposta import PropostaServico
from app.servicos.roteiro_completo import RoteiroCompletoServico
from app.servicos.deslocamento import DeslocamentoServico
from app.servicos.trajeto import TrajetoServico
from app.servicos.viagem import ViagemServico

obter_servico_de_viagem = dependencia_do_servico(ViagemServico)
obter_servico_de_destino = dependencia_do_servico(DestinoServico)
obter_servico_de_proposta = dependencia_do_servico(PropostaServico)
obter_servico_de_dia = dependencia_do_servico(DiaRoteiroServico)
obter_servico_de_parada = dependencia_do_servico(ParadaServico)
obter_servico_de_trajeto = dependencia_do_servico(TrajetoServico)
obter_servico_de_deslocamento = dependencia_do_servico(DeslocamentoServico)
obter_servico_de_roteiro_completo = dependencia_do_servico(RoteiroCompletoServico)


def obter_servico_de_preenchimento(pedido: Request) -> PreencherHospedagensServico:
    """Usa a fábrica de sessões: nenhuma transação fica aberta durante o Google."""

    return PreencherHospedagensServico(pedido.app.state.fabrica_de_sessoes, pedido.app.state.configuracao)
