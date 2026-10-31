"""Contratos dos interruptores de aviso. O banco guarda sim ou não."""

import uuid
from datetime import datetime

from app.validacao import ModeloApi


class CadastroDeNotificacao(ModeloApi):
    """Primeira linha da conta. Campo omitido fica com o padrão do banco."""

    avisa_roteiro: bool = True
    avisa_viagem: bool = True
    avisa_novidades: bool = False


class AtualizacaoDeNotificacao(ModeloApi):
    """Substitui os três interruptores. Cada um precisa ser enviado."""

    avisa_roteiro: bool
    avisa_viagem: bool
    avisa_novidades: bool


class NotificacaoSaida(ModeloApi):
    """Interruptores devolvidos. A chave é a da conta."""

    id_do_usuario: uuid.UUID
    avisa_roteiro: bool
    avisa_viagem: bool
    avisa_novidades: bool
    data_atualizacao: datetime
