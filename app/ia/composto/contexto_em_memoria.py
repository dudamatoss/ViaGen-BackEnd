"""Aplicação de operações ao contexto em memória (cada operação parte do estado resultante da anterior).

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.servicos.contexto_da_viagem import ContextoDaViagem, ParadaDoContexto
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, aplicar
from app.ia.composto.tipos import _duracao


# ---------- estado em memória ----------


def aplicar_ao_contexto(contexto: ContextoDaViagem, operacao: OperacaoPlanejada) -> ContextoDaViagem:
    """Contexto depois da operação, calculado pela mesma `aplicar` da execução. Levanta `ExecucaoRecusada`.

    Serve ao plano composto: a operação seguinte é planejada sobre este estado. Parada afetada perde o
    deslocamento (a execução retira os trajetos do dia) e a parada trocada perde o lugar.
    """

    proposta = contexto.proposta
    if proposta is None:
        raise ExecucaoRecusada("Não há proposta para alterar.", "invalida")
    originais = {parada.id: parada for dia in proposta.dias for parada in dia.paradas}
    dias = [
        DiaAlvo(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            paradas=[
                ParadaAlvo(
                    id=parada.id,
                    id_do_dia=dia.id,
                    ordem_no_dia=parada.ordem_no_dia,
                    nome_da_parada=parada.nome_da_parada,
                    cidade=parada.cidade,
                    pais=parada.pais,
                    id_lugar=None if parada.lugar is None else parada.lugar.id,
                    hora_de_inicio=parada.hora_de_inicio,
                    hora_de_fim=parada.hora_de_fim,
                    horario_visita=parada.horario_visita,
                    comentario=parada.comentario,
                    tipo_da_parada=parada.tipo_da_parada,
                    atividade_principal=parada.atividade_principal,
                    descricao=parada.descricao,
                    destaques=parada.destaques,
                    dicas=parada.dicas,
                )
                for parada in dia.paradas
            ],
        )
        for dia in proposta.dias
    ]
    efeito = aplicar(operacao, dias)
    por_id = {alvo.id: alvo for alvo in efeito.dias}
    novos_dias = []
    for dia in proposta.dias:
        alvo = por_id[dia.id]
        paradas = []
        for atual in sorted(alvo.paradas, key=lambda item: item.ordem_no_dia):
            base = originais.get(atual.id)
            duracao = _duracao(atual.hora_de_inicio, atual.hora_de_fim)
            campos = dict(
                ordem_no_dia=atual.ordem_no_dia,
                nome_da_parada=atual.nome_da_parada,
                cidade=atual.cidade,
                pais=atual.pais,
                hora_de_inicio=atual.hora_de_inicio,
                hora_de_fim=atual.hora_de_fim,
                duracao_em_minutos=duracao,
                comentario=atual.comentario,
                tipo_da_parada=atual.tipo_da_parada,
                atividade_principal=atual.atividade_principal,
                descricao=atual.descricao,
                destaques=atual.destaques,
                dicas=atual.dicas,
            )
            if base is not None:
                mantem_lugar = base.lugar is not None and base.lugar.id == atual.id_lugar
                campos["lugar"] = base.lugar if mantem_lugar else None
                campos["deslocamento"] = None if dia.id in efeito.afetados else base.deslocamento
                paradas.append(base.model_copy(update=campos))
            else:
                paradas.append(
                    ParadaDoContexto(
                        id=atual.id,
                        horario_visita=atual.horario_visita,
                        lugar=None,
                        deslocamento=None,
                        **campos,
                    )
                )
        novos_dias.append(dia.model_copy(update={"paradas": paradas}))
    return contexto.model_copy(update={"proposta": proposta.model_copy(update={"dias": novos_dias})})
