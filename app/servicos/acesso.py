"""Verificações de propriedade da conta repetidas pelos serviços. Só leitura; recusam como recurso inexistente."""

import uuid

from app.erros import RecursoNaoEncontrado
from app.repositorios.confirmacao import ConfirmacaoRepository
from app.repositorios.dia_roteiro import DiaRoteiroRepository
from app.modelos.proposta import Proposta
from app.repositorios.proposta import PropostaRepository
from app.repositorios.usuario import UsuarioRepository
from app.repositorios.viagem import ViagemRepository


def recusar_outra_conta(id_do_solicitante: uuid.UUID, id_do_usuario: uuid.UUID) -> None:
    if id_do_solicitante != id_do_usuario:
        raise RecursoNaoEncontrado()


async def exigir_a_propria_conta(
    usuarios: UsuarioRepository,
    id_do_solicitante: uuid.UUID,
    id_do_usuario: uuid.UUID,
) -> None:
    recusar_outra_conta(id_do_solicitante, id_do_usuario)
    if not await usuarios.existe(id_do_usuario):
        raise RecursoNaoEncontrado()


async def bloquear_proposta(
    propostas: PropostaRepository,
    id_da_proposta: uuid.UUID,
    *,
    confirmacoes: "ConfirmacaoRepository | None" = None,
) -> Proposta:
    """Trava a proposta (`FOR UPDATE`) antes de decidir e gravar no roteiro (T14-71). Chamar **depois** da checagem
    de posse e de qualquer chamada ao Google, e antes de ler o que vai ser alterado.

    Ordem de locks do projeto: conversas, confirmações, propostas. Quem apaga a proposta passa `confirmacoes`: o
    `DELETE` cascateia para elas, então elas são travadas antes (T14-86), como faz a execução de uma confirmação."""

    if confirmacoes is not None:
        await confirmacoes.bloquear_da_proposta(id_da_proposta)
    proposta = await propostas.bloquear(id_da_proposta)
    if proposta is None:
        raise RecursoNaoEncontrado()
    return proposta


async def exigir_viagem_da_conta(
    viagens: ViagemRepository,
    id_do_solicitante: uuid.UUID,
    id_da_viagem: uuid.UUID,
) -> None:
    if not await viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
        raise RecursoNaoEncontrado()


async def exigir_dia_da_conta(
    viagens: ViagemRepository,
    propostas: PropostaRepository,
    dias: DiaRoteiroRepository,
    id_do_solicitante: uuid.UUID,
    id_da_viagem: uuid.UUID,
    id_da_proposta: uuid.UUID,
    id_do_dia: uuid.UUID,
) -> None:
    if not await viagens.pertence_ao_usuario(id_da_viagem, id_do_solicitante):
        raise RecursoNaoEncontrado()
    if not await propostas.pertence_a_viagem(id_da_proposta, id_da_viagem):
        raise RecursoNaoEncontrado()
    if await dias.buscar_da_proposta(id_do_dia, id_da_proposta) is None:
        raise RecursoNaoEncontrado()
