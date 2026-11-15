"""Resumo curto do roteiro, para recusar um plano que ficou velho."""

import hashlib
import uuid
from datetime import time


def estado_do_roteiro(id_da_proposta: uuid.UUID, dias: list) -> str:
    """Devolve o resumo estável da proposta. Não grava e não chama mapa."""

    linhas = [f"proposta:{id_da_proposta}"]
    ordenados = sorted(dias, key=lambda dia: (dia.numero_do_dia, str(dia.id)))
    for dia in ordenados:
        linhas.append(f"dia:{dia.id}:{dia.numero_do_dia}:{dia.data_dia.isoformat()}")
        paradas = sorted(dia.paradas, key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
        for parada in paradas:
            linhas.append(
                "parada:{id}:{ordem}:{nome}:{cidade}:{pais}:{lugar}:{inicio}:{fim}:{comentario}".format(
                    id=parada.id,
                    ordem=parada.ordem_no_dia,
                    nome=parada.nome_da_parada,
                    cidade=parada.cidade,
                    pais=parada.pais,
                    lugar=_lugar(parada),
                    inicio=_hora(parada.hora_de_inicio),
                    fim=_hora(parada.hora_de_fim),
                    comentario=parada.comentario or "",
                )
            )
    return hashlib.sha256("\n".join(linhas).encode()).hexdigest()


def _lugar(parada) -> str:
    identificador = getattr(parada, "id_lugar", None)
    if identificador is not None:
        return str(identificador)
    lugar = getattr(parada, "lugar", None)
    if lugar is not None:
        return str(lugar.id)
    return ""


def _hora(valor: time | None) -> str:
    if valor is None:
        return ""
    return valor.isoformat()
