"""Verificações de propriedade da conta repetidas pelos serviços. Só leitura; recusam como recurso inexistente."""

import uuid

from app.erros import RecursoNaoEncontrado
from app.repositorios.dia_roteiro import DiaRoteiroRepository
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
