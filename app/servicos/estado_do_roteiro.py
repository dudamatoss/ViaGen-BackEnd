"""Resumo curto do roteiro, para recusar um plano que ficou velho."""

import hashlib
import json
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
                "parada:{id}:{ordem}:{nome}:{cidade}:{pais}:{lugar}:{inicio}:{fim}:{comentario}{conteudo}".format(
                    id=parada.id,
                    ordem=parada.ordem_no_dia,
                    nome=parada.nome_da_parada,
                    cidade=parada.cidade,
                    pais=parada.pais,
                    lugar=_lugar(parada),
                    inicio=_hora(parada.hora_de_inicio),
                    fim=_hora(parada.hora_de_fim),
                    comentario=parada.comentario or "",
                    conteudo=_conteudo(parada),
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


def _conteudo(parada) -> str:
    """Tipo e conteúdo da atividade (Tarefa 9). Parada sem nenhum deles não muda o resumo, então as
    confirmações pendentes anteriores à migration continuam válidas."""

    campos = [
        getattr(parada, nome, None)
        for nome in ("tipo_da_parada", "atividade_principal", "descricao", "destaques", "dicas")
    ]
    if all(campo is None for campo in campos):
        return ""
    return ":" + json.dumps(campos, ensure_ascii=False, sort_keys=True)
