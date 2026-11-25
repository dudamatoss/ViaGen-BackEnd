"""Planejamento do conjunto de operações e validação do plano inteiro.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import uuid
from typing import Callable
from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.alteracao import _IMPACTO, _plano, planejar_alteracao
from app.servicos.contexto_da_viagem import ContextoDaViagem, ParadaDoContexto
from app.ia.esclarecimento import _opcoes_de_atividades
from app.servicos.recomendacoes import Candidato
from app.servicos.resumo_da_alteracao import montar_resumo_estruturado, resumo_curto
from app.servicos.aplicar_alteracao import DiaAlvo, ParadaAlvo, _exigir_dia_coerente
from app.servicos.confirmacao_de_alteracao import MAXIMO_DE_OPERACOES, operacao_executavel
from app.ia.composto.contexto_em_memoria import aplicar_ao_contexto
from app.ia.composto.expansoes import (
    _expandir_chegada,
    _expandir_deslocar,
    _expandir_reordenacao,
    _expandir_ritmo,
    _primitiva_do_item,
)
from app.ia.composto.horarios import (
    _NOME_DO_PERIODO,
    _PERIODOS,
    _destacar_periodo,
    _folga_no_periodo,
    _folga_plausivel,
    _folgas_do_dia,
    _janela_da_operacao,
    _ocupados_sem,
    _periodo_do_item,
    aviso_de_refeicao,
)
from app.ia.composto.hospedagem import (
    _com_hora_da_chegada,
    _eh_registro,
    _expandir_nova,
    _expandir_saida,
    _planejar_nova,
)
from app.ia.composto.linguagem import _normal
from app.ia.composto.tipos import (
    Expansao,
    INSTRUCOES,
    ItemDeOperacao,
    OPERACOES_NOVAS,
    OPERACOES_SIMPLES,
    Primitiva,
    ResultadoDoPlano,
    _com_motivo,
    _dia_ou_pergunta,
    _hora,
    _ler_hora,
    _minutos,
    _pergunta,
    _recusa,
    _saida_horario,
    _texto_hora,
)


def _alvo_unico_no_original(contexto: ContextoDaViagem, item: ItemDeOperacao) -> ParadaDoContexto | None:
    """D19: a atividade citada pelo nome no dia do item, no estado ORIGINAL, quando só uma bate."""

    if contexto.proposta is None or not item.nome_da_parada:
        return None
    alvo = _normal(item.nome_da_parada)
    dias = [d for d in contexto.proposta.dias if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia]
    achadas = [p for d in dias for p in d.paradas if _normal(p.nome_da_parada) == alvo or alvo in _normal(p.nome_da_parada) or _normal(p.nome_da_parada) in alvo]
    return achadas[0] if len(achadas) == 1 else None


def _com_a_atividade_citada(
    plano: PlanoDeAlteracao, contexto: ContextoDaViagem, estado: ContextoDaViagem, item: ItemDeOperacao
) -> PlanoDeAlteracao:
    """D19: a pergunta de ambiguidade inclui a atividade que a pessoa citou (do estado original), nunca só as outras."""

    if not item.nome_da_parada or contexto.proposta is None:
        return plano
    alvo = _normal(item.nome_da_parada)
    if any(alvo in _normal(o) for o in plano.opcoes):
        return plano  # a citada já está entre as opções
    citadas = [
        (d, p)
        for d in contexto.proposta.dias
        if item.numero_do_dia is None or d.numero_do_dia == item.numero_do_dia
        for p in d.paradas
        if alvo in _normal(p.nome_da_parada) or _normal(p.nome_da_parada) in alvo
    ]
    if not citadas:
        return plano
    dia = citadas[0][0]
    opcoes = _opcoes_de_atividades(dia, [p for _d, p in citadas]) + [o for o in plano.opcoes if o not in {*_opcoes_de_atividades(dia, [p for _d, p in citadas])}]
    pergunta = f"Qual atividade você quer dizer? {'; '.join(f'{i}. {o}' for i, o in enumerate(opcoes, start=1))}."
    return plano.model_copy(update={"pergunta": pergunta, "opcoes": opcoes, "resumo": f"{pergunta} Nenhuma alteração foi executada."})


def _rotulo_do_item(item: ItemDeOperacao, resolver: Callable[[str | None], Candidato | None]) -> str:
    """Descrição curta, em português, do pedido (para a pergunta dizer DO QUE fala, sem "pedido 2 de 2")."""

    candidato = resolver(item.lugar_ref) if item.lugar_ref else None
    nome = (candidato.nome if candidato is not None else None) or item.nome_da_parada or item.nome_novo
    if item.operacao == "adicionar_parada":
        return f"incluir {nome}" if nome else "incluir o lugar"
    if item.operacao == "remover_atividade":
        return f"tirar {item.nome_da_parada}" if item.nome_da_parada else "tirar a atividade"
    if item.operacao == "substituir_lugar":
        return f"trocar {item.nome_da_parada} por {nome}" if item.nome_da_parada and nome else "trocar o lugar"
    if item.operacao == "alterar_horarios":
        return f"mudar o horário de {item.nome_da_parada}" if item.nome_da_parada else "mudar o horário"
    if item.operacao == "transferir_entre_dias":
        return f"passar {item.nome_da_parada or 'a atividade'} para o dia {item.numero_do_dia_destino}"
    if item.operacao == "reorganizar_sequencia":
        return f"reordenar o dia {item.numero_do_dia}" if item.numero_do_dia else "reordenar o dia"
    if item.operacao == "ajustar_chegada":
        return "a chegada"
    if item.operacao == "ajustar_saida":
        return "a saída"
    if item.operacao == "definir_hospedagem":
        return f"trocar a hospedagem para {nome}" if nome else "trocar a hospedagem"
    if item.operacao in ("definir_aeroporto_chegada", "definir_aeroporto_saida"):
        quando = "de chegada" if item.operacao == "definir_aeroporto_chegada" else "de saída"
        return f"definir o aeroporto {quando}"
    if item.operacao == "deslocar_a_partir_de":
        return "empurrar os horários"
    return "o ritmo do roteiro"


def _pergunta_de_sobreposicao(
    estado: ContextoDaViagem, primitiva: Primitiva, resolver: Callable[[str | None], Candidato | None]
) -> PlanoDeAlteracao | None:
    """R-5: "o horário cruza outra atividade" vira pergunta que diz o quê, com quem cruza e onde há folga."""

    parametros = primitiva.saida.parametros
    dia = _dia_ou_pergunta(estado, parametros.numero_do_dia)
    inicio, fim = _minutos(parametros.hora_de_inicio), _minutos(parametros.hora_de_fim)
    if isinstance(dia, PlanoDeAlteracao) or inicio is None or fim is None:
        return None
    alvo = primitiva.id_do_alvo
    cruzam = [
        p for p in dia.paradas
        if p.id != alvo and p.hora_de_inicio is not None and p.hora_de_fim is not None
        and inicio < _minutos(p.hora_de_fim) and _minutos(p.hora_de_inicio) < fim
    ]
    if not cruzam:
        return None
    do_alvo = next((p.nome_da_parada for p in dia.paradas if p.id == alvo), None) if alvo is not None else None
    nome = (primitiva.candidato.nome if primitiva.candidato is not None else None) or parametros.nome_da_parada or do_alvo or "essa atividade"
    com = "; ".join(f"“{p.nome_da_parada}” ({_texto_hora(_minutos(p.hora_de_inicio))}–{_texto_hora(_minutos(p.hora_de_fim))})" for p in cruzam[:2])
    folgas = _folgas_do_dia(dia)
    pergunta = f"Às {_texto_hora(inicio)}–{_texto_hora(fim)}, “{nome}” cruza {com} no dia {dia.numero_do_dia}."
    pergunta += f" Há folga em: {'; '.join(folgas)}. Qual horário você prefere?" if folgas else " Qual outro horário você prefere?"
    return _pergunta("horarios_sobrepostos", pergunta, folgas)


def planejar_operacoes(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    resolver: Callable[[str | None], Candidato | None],
) -> ResultadoDoPlano:
    """Valida o plano inteiro, operação a operação, cada uma sobre o estado da anterior. Não grava."""

    if contexto.proposta is None:
        return ResultadoDoPlano(_pergunta("proposta_ausente", "Não há roteiro vigente para alterar."))
    if not itens:
        return ResultadoDoPlano(_pergunta("informacao_insuficiente", "Qual alteração você quer fazer no roteiro?"))
    if len(itens) > MAXIMO_DE_OPERACOES:
        return ResultadoDoPlano(
            _pergunta("muitas_operacoes", f"São mais de {MAXIMO_DE_OPERACOES} mudanças de uma vez. Pode dividir em pedidos menores?")
        )
    estado = contexto
    operacoes: list[OperacaoPlanejada] = []
    candidatos: list[Candidato | None] = []
    avisos: list[str] = []
    impactos: list[str] = []
    cabecalhos: list[str] = []
    entendimentos: list[str] = []
    motivos: list[str] = []
    tipos: list[str] = []
    so_um_simples = len(itens) == 1 and itens[0].operacao in OPERACOES_SIMPLES
    unico_plano: PlanoDeAlteracao | None = None
    reordenou = False
    ampliou = False  # D20 acrescentou uma operação de horário: deixa de ser "uma operação simples"
    consumidas: set[uuid.UUID] = set()  # D19: atividades que uma operação anterior do plano já retirou/trocou
    inclusoes = sum(1 for i in itens if i.operacao in ("adicionar_parada", "substituir_lugar"))
    avisos_de_periodo: list[str] = []  # B16: o aviso de período também fica visível no resumo/fala do cartão
    ausentes: list[str] = []  # Tarefa 12: dado que a pessoa ainda não deu (ex.: hora do voo); o cartão sai mesmo assim

    for posicao, item in enumerate(itens, start=1):
        if item.operacao == "reorganizar_sequencia" and (reordenacao := _expandir_reordenacao(estado, item)) is not None:
            expansao = reordenacao
            reordenou = True
        elif item.operacao in OPERACOES_SIMPLES:
            primitiva = _primitiva_do_item(item, resolver)
            if isinstance(primitiva, PlanoDeAlteracao):
                return ResultadoDoPlano(_recusa(primitiva, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            expansao = Expansao([primitiva], "", item.operacao)
        elif item.operacao == "deslocar_a_partir_de":
            expansao = _expandir_deslocar(estado, item)
        elif item.operacao == "ajustar_chegada":
            expansao = _com_hora_da_chegada(estado, item, _expandir_chegada(estado, item))
        elif item.operacao == "ajustar_saida":
            expansao = _expandir_saida(estado, item, resolver)
        elif item.operacao in OPERACOES_NOVAS:
            expansao = _expandir_nova(estado, item, resolver, mensagem)
        else:
            expansao = _expandir_ritmo(estado, item, resolver)
        if isinstance(expansao, PlanoDeAlteracao):
            return ResultadoDoPlano(_recusa(expansao, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
        if expansao.cabecalho:
            cabecalhos.append(expansao.cabecalho)
        avisos.extend(aviso for aviso in expansao.avisos if aviso not in avisos)
        if expansao.entendi:
            entendimentos.append(expansao.entendi)
        if expansao.motivo:
            motivos.append(expansao.motivo)
        tipos.append(expansao.tipo)
        for primitiva in expansao.primitivas:
            if item.operacao in ("remover_atividade", "substituir_lugar", "alterar_horarios", "transferir_entre_dias") and primitiva.id_do_alvo is None:
                alvo_original = _alvo_unico_no_original(contexto, item)
                if alvo_original is not None:
                    if item.operacao == "remover_atividade" and alvo_original.id in consumidas:
                        # D19: "troca o Passeio pelo Museu e tira o Passeio": a troca já retirou o Passeio. Não é erro nem
                        # ambiguidade: o pedido está atendido, e remover agora tiraria o Museu que acabou de entrar.
                        continue
                    primitiva.id_do_alvo = alvo_original.id
            era_sem_horario = primitiva.saida.operacao == "adicionar_parada" and primitiva.saida.parametros.hora_de_inicio is None
            sem_horario = _inclusao_sem_horario(estado, primitiva)
            if sem_horario is not None:
                return ResultadoDoPlano(_recusa(sem_horario, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            if era_sem_horario and primitiva.saida.parametros.hora_de_inicio is not None:
                parametros = primitiva.saida.parametros
                aviso = (
                    f"Você não disse o horário: usei a única folga do dia ({parametros.hora_de_inicio.strftime('%H:%M')}–"
                    f"{parametros.hora_de_fim.strftime('%H:%M')}). Confira no cartão."
                )
                if aviso not in avisos:
                    avisos.append(aviso)
            resultado = _planejar_primitiva(estado, primitiva, mensagem if so_um_simples else None)
            if isinstance(resultado, PlanoDeAlteracao):
                if resultado.codigo in ("parada_inexistente", "referencia_ambigua"):
                    resultado = _com_a_atividade_citada(resultado, contexto, estado, item)
                if resultado.codigo == "horarios_sobrepostos" and not resultado.pergunta:
                    detalhada = _pergunta_de_sobreposicao(estado, primitiva, resolver)
                    resultado = detalhada or resultado
                if item.operacao == "ajustar_chegada" and item.se_nao_couber == "passar_para_dia" and not resultado.pergunta:
                    resultado = _pergunta(
                        "chegada_destino_ocupado",
                        f"Não consegui passar para o dia {item.numero_do_dia_destino or 'seguinte'}: o horário cruza outra atividade de lá. "
                        "Prefere retirar do roteiro ou escolher outro dia?",
                        ["Retirar do roteiro", "Escolher outro dia"],
                    )
                return ResultadoDoPlano(_recusa(resultado, posicao, len(itens), _rotulo_do_item(item, resolver)), posicao=posicao, total=len(itens))
            operacao, usada, plano_da_operacao, novo_estado = resultado
            if operacao.tipo in ("remover_atividade", "substituir_lugar") and operacao.id_da_parada is not None:
                consumidas.add(operacao.id_da_parada)
            unico_plano = plano_da_operacao
            ausentes.extend(a for a in plano_da_operacao.informacoes_ausentes if a not in ausentes)
            operacoes.append(_com_motivo(operacao, usada.motivo))
            candidatos.append(usada.candidato)
            avisos.extend(aviso for aviso in plano_da_operacao.avisos if aviso not in avisos)
            impactos.extend(i for i in plano_da_operacao.impactos if i != _IMPACTO and i not in impactos)
            estado_antes = estado
            estado = novo_estado
            # D20: período dito ("de manhã") é respeitado na inclusão/troca: ajusta para faixa livre do período ou avisa.
            # B15: o período vale só para o item da mesma oração (ou para o único item de inclusão/troca da mensagem).
            periodo = _periodo_do_item(mensagem, item, usada.candidato, inclusoes, itens, contexto, resolver) if item.operacao in ("adicionar_parada", "substituir_lugar") else None
            if periodo is not None:
                janela = _janela_da_operacao(operacao, estado)
                faixa = _PERIODOS[periodo]
                if janela is not None and not faixa[0] <= janela[0] < faixa[1]:
                    ocupados = _ocupados_sem(estado, operacao.numero_do_dia, operacao.id_da_nova_parada or operacao.id_da_parada)
                    novo_inicio = _folga_no_periodo(ocupados, janela[1] - janela[0], periodo)
                    nome_da_atividade = (usada.candidato.nome if usada.candidato is not None else None) or operacao.nome_novo or operacao.nome_da_parada or "A atividade"
                    if novo_inicio is None:
                        avisos.append(
                            f"{_NOME_DO_PERIODO[periodo].capitalize()} não há espaço livre para “{nome_da_atividade}”; "
                            f"ficou às {_texto_hora(janela[0])}."
                        )
                        avisos_de_periodo.append(avisos[-1])
                    elif operacao.tipo == "substituir_lugar" and operacao.id_da_parada is not None:
                        ajuste = Primitiva(
                            _saida_horario(operacao.numero_do_dia or 1, operacao.ordem_no_dia or 1, novo_inicio, novo_inicio + (janela[1] - janela[0])),
                            id_do_alvo=operacao.id_da_parada,
                            motivo=f"você pediu {_NOME_DO_PERIODO[periodo]}",
                        )
                        extra = _planejar_primitiva(estado, ajuste, None)
                        if isinstance(extra, PlanoDeAlteracao):
                            avisos.append(f"{_NOME_DO_PERIODO[periodo].capitalize()} não coube para “{nome_da_atividade}”; ficou às {_texto_hora(janela[0])}.")
                            avisos_de_periodo.append(avisos[-1])
                        else:
                            op_extra, usada_extra, _plano_extra, estado = extra
                            operacoes.append(_com_motivo(op_extra, usada_extra.motivo))
                            candidatos.append(None)
                            ampliou = True
                    elif operacao.tipo == "adicionar_parada":
                        # a inclusão é refeita no horário livre do período (o modelo tinha escolhido outro)
                        parametros_novos = primitiva.saida.parametros.model_copy(
                            update={"hora_de_inicio": _hora(novo_inicio), "hora_de_fim": _hora(novo_inicio + (janela[1] - janela[0]))}
                        )
                        nova = Primitiva(
                            primitiva.saida.model_copy(update={"parametros": parametros_novos}), primitiva.candidato,
                            f"você pediu {_NOME_DO_PERIODO[periodo]}", [], primitiva.id_do_alvo,
                        )
                        refeito = _planejar_primitiva(estado_antes, nova, None)
                        if isinstance(refeito, PlanoDeAlteracao):
                            avisos.append(f"{_NOME_DO_PERIODO[periodo].capitalize()} não coube para “{nome_da_atividade}”; ficou às {_texto_hora(janela[0])}.")
                            avisos_de_periodo.append(avisos[-1])
                        else:
                            operacoes[-1] = _com_motivo(refeito[0], refeito[1].motivo)
                            unico_plano = refeito[2]
                            estado = refeito[3]
            if sum(1 for o in operacoes if not _eh_registro(o)) > MAXIMO_DE_OPERACOES:
                return ResultadoDoPlano(
                    _pergunta(
                        "muitas_operacoes",
                        f"O pedido resultaria em mais de {MAXIMO_DE_OPERACOES} mudanças. Pode dividir em pedidos menores ou limitar a um dia?",
                    ),
                    posicao=posicao,
                    total=len(itens),
                )

    # Dois aeroportos sem hora: um aviso só (a pergunta do horário é da fala, uma vez).
    sem_hora = [a for a in avisos if a.startswith("Ainda não sei o horário do voo")]
    if len(sem_hora) > 1:
        avisos = [a for a in avisos if a not in sem_hora] + [
            "Ainda não sei o horário dos voos de chegada e de saída; o primeiro e o último dia não foram reorganizados."
        ]
    # N4: o registro da hora do voo não conta no teto de 8: se passar, a hora vai junto de outra operação do plano.
    while len(operacoes) > MAXIMO_DE_OPERACOES and any(_eh_registro(o) for o in operacoes):
        indice = next(i for i, o in enumerate(operacoes) if _eh_registro(o))
        registro = operacoes.pop(indice)
        guardado = candidatos.pop(indice) if indice < len(candidatos) else None
        destino = next((j for j, o in enumerate(operacoes) if not o.tipo.startswith("definir_") and o.registra_voo is None), None)
        if destino is None:
            operacoes.insert(indice, registro)
            candidatos.insert(indice, guardado)
            break
        operacoes[destino] = operacoes[destino].model_copy(
            update={
                "hora_do_voo": registro.hora_do_voo,
                "antecedencia_em_minutos": registro.antecedencia_em_minutos,
                "registra_voo": "chegada" if registro.tipo.endswith("chegada") else "saida",
            }
        )
    if len(operacoes) > MAXIMO_DE_OPERACOES:
        return ResultadoDoPlano(
            _pergunta("muitas_operacoes", f"O pedido resultaria em mais de {MAXIMO_DE_OPERACOES} mudanças. Pode dividir em pedidos menores ou limitar a um dia?"),
            posicao=len(itens),
            total=len(itens),
        )
    if reordenou or ampliou:
        so_um_simples = False  # a reordenação (ou o ajuste de período) virou várias operações: é plano composto
    # D21: refeição em horário incomum gera aviso curto no cartão (não bloqueia).
    if estado.proposta is not None:
        por_id = {p.id: p for d in estado.proposta.dias for p in d.paradas}
        for indice, operacao in enumerate(operacoes):
            alvo_id = operacao.id_da_nova_parada or operacao.id_da_parada
            parada = por_id.get(alvo_id) if alvo_id is not None else None
            if parada is None or operacao.tipo not in ("alterar_horarios", "adicionar_parada", "substituir_lugar"):
                continue
            candidato = candidatos[indice] if indice < len(candidatos) else None
            # D-G2: um restaurante do Places vale como restaurante mesmo que a parada nova já nasça com outro tipo preenchido.
            eh_restaurante = candidato is not None and (candidato.categoria or "").casefold() == "restaurante"
            tipo = "restaurante" if eh_restaurante else parada.tipo_da_parada
            # B15: na troca, vale a identidade da atividade trocada (o jantar trocado por "Taberna" segue sendo o jantar)
            nomes = tuple(n for n in (operacao.nome_da_parada, operacao.nome_novo, parada.nome_da_parada) if n)
            aviso = aviso_de_refeicao(
                nomes, (_minutos(parada.hora_de_inicio), 0) if parada.hora_de_inicio else None, tipo=tipo, mensagem=mensagem
            )
            if aviso and aviso not in avisos:
                avisos.append(aviso)
    vai_para_operacoes = not so_um_simples or any(item is not None for item in candidatos)
    if vai_para_operacoes:
        # Este plano será gravado em `operacoes` e executado por `aplicar_varias`, que exige os dias afetados
        # coerentes (ordem cronológica, janelas válidas, sem sobreposição). A mesma conferência roda aqui:
        # o cartão validado não pode dar 409 no botão por causa de um dia que já estava incoerente.
        incoerente = _dia_final_incoerente(estado, operacoes)
        if incoerente is not None:
            return ResultadoDoPlano(incoerente, posicao=len(itens), total=len(itens))
    if so_um_simples and not vai_para_operacoes:
        # Uma operação simples sem lugar de candidato: o plano é o de sempre (mesmo resumo, impactos e cartão);
        # só ganha o resumo estruturado (aditivo).
        estruturado = montar_resumo_estruturado(operacoes)
        return ResultadoDoPlano(
            _destacar_periodo(
                unico_plano.model_copy(
                    update={"resumo_estruturado": estruturado, "avisos": [*unico_plano.avisos, *[a for a in avisos if a not in unico_plano.avisos]]}
                ),
                avisos_de_periodo,
            ),
            candidatos,
        )

    tipo = itens[0].operacao if len(itens) == 1 and itens[0].operacao in INSTRUCOES else "plano_composto"
    if so_um_simples:
        # Uma operação simples com lugar de candidato: o texto é o do plano simples; só a forma de gravação muda.
        estruturado = montar_resumo_estruturado(operacoes)
        return ResultadoDoPlano(
            _destacar_periodo(
                unico_plano.model_copy(
                    update={
                        "tipo_do_plano": "plano_composto",
                        "resumo_estruturado": estruturado,
                        "avisos": [*unico_plano.avisos, *[a for a in avisos if a not in unico_plano.avisos]],
                    }
                ),
                avisos_de_periodo,
            ),
            candidatos,
        )
    retiradas = [o.nome_da_parada for o in operacoes if o.tipo == "remover_atividade"]
    # A4: a retirada aparece em `afetadas` (acao "removida") e o `motivo` a explica uma vez; não vai também para `impactos`.
    # D3: o texto do plano é curto e vem do resumo estruturado; a explicação técnica de cada operação continua
    # em `operacoes[].explicacao` (para "ver detalhes"), sem a lista numerada no resumo.
    precisa_de_motivo = bool(retiradas) or any(o.tipo in ("transferir_entre_dias", "reorganizar_sequencia") for o in operacoes) or any(
        t_ in ("ajustar_chegada", "ajustar_saida", "ajustar_ritmo", "reorganizar_sequencia") for t_ in tipos
    )
    estruturado = montar_resumo_estruturado(
        operacoes,
        entendi=" ".join(entendimentos) or None,
        motivo=" ".join(motivos) if motivos and precisa_de_motivo else None,
    )
    resumo = resumo_curto(estruturado)
    plano = _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=f"{tipo}:{len(operacoes)}",
        resumo=resumo,
        resumo_estruturado=estruturado,
        operacoes=operacoes,
        avisos=avisos,
        informacoes_ausentes=ausentes,
        impactos=[
            _IMPACTO,
            f"São {len(operacoes)} mudanças aplicadas juntas: se alguma não puder ser feita na confirmação, nenhuma é aplicada.",
            *impactos,
        ],
        tipo_do_plano=tipo,
    )
    return ResultadoDoPlano(_destacar_periodo(plano, avisos_de_periodo), candidatos)


def _inclusao_sem_horario(estado: ContextoDaViagem, primitiva: Primitiva) -> PlanoDeAlteracao | None:
    """Incluir sem horário (ex.: "à noite") nunca vira parada de horário nulo no fim do dia.

    O período do dia é virar um horário concreto: o modelo deve passá-lo; se não passou, a pergunta traz as folgas
    reais do dia como opções.
    """

    saida = primitiva.saida
    if saida.operacao != "adicionar_parada" or saida.parametros.hora_de_inicio is not None:
        return None
    dia = _dia_ou_pergunta(estado, saida.parametros.numero_do_dia)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    opcoes = _folgas_do_dia(dia)
    if len(opcoes) == 1 and _folga_plausivel(opcoes[0], primitiva.candidato):
        # P6: uma só folga no dia → ela é o horário (o cartão mostra e a pessoa confirma ou edita); sem pergunta.
        inicio, fim = opcoes[0].split("–")
        parametros = saida.parametros.model_copy(update={"hora_de_inicio": _ler_hora(inicio), "hora_de_fim": _ler_hora(fim)})
        primitiva.saida = saida.model_copy(update={"parametros": parametros})
        return None
    nome = saida.parametros.nome_da_parada or "o lugar"
    pergunta = f"Que horário você quer para “{nome}” no dia {dia.numero_do_dia}?"
    if opcoes:
        pergunta += f" Há folga em: {'; '.join(opcoes)}."
    return _pergunta("inclusao_sem_horario", pergunta, opcoes)


_FRASE_DA_INCOERENCIA = {
    "cronologia": "ficaria fora da ordem cronológica",
    "horario": "ficaria com atividades de horários sobrepostos",
    "horario_invalido": "teria uma atividade com o horário final antes do inicial",
}


def _dia_final_incoerente(estado: ContextoDaViagem, operacoes: list[OperacaoPlanejada]) -> PlanoDeAlteracao | None:
    """Pergunta se algum dia afetado terminaria incoerente (a mesma regra de `aplicar_varias`), ou `None`."""

    if estado.proposta is None:
        return None
    ids = {operacao.id_do_dia for operacao in operacoes if operacao.id_do_dia is not None}
    destinos = {operacao.numero_do_dia_destino for operacao in operacoes if operacao.numero_do_dia_destino}
    for dia in estado.proposta.dias:
        if dia.id not in ids and dia.numero_do_dia not in destinos:
            continue
        alvo = DiaAlvo(
            id=dia.id,
            numero_do_dia=dia.numero_do_dia,
            data_dia=dia.data_dia,
            paradas=[
                ParadaAlvo(
                    id=p.id, id_do_dia=dia.id, ordem_no_dia=p.ordem_no_dia, nome_da_parada=p.nome_da_parada,
                    cidade=p.cidade, pais=p.pais, id_lugar=None, hora_de_inicio=p.hora_de_inicio, hora_de_fim=p.hora_de_fim,
                )
                for p in dia.paradas
            ],
        )
        try:
            _exigir_dia_coerente(alvo)
        except ExecucaoRecusada as erro:
            frase = _FRASE_DA_INCOERENCIA.get(erro.motivo or "", "ficaria incoerente")
            return _pergunta(
                "dia_incoerente",
                f"Depois dessas mudanças o dia {dia.numero_do_dia} {frase}. "
                "Se os horários atuais do dia já estão assim, ajuste-os antes. Como você prefere resolver?",
            )
    return None


def _com_ordem_atual(estado: ContextoDaViagem, primitiva: Primitiva, id_do_alvo: uuid.UUID | None) -> Primitiva | None:
    """Refaz dia e ordem da atividade alvo no estado vigente (as retiradas anteriores renumeram o dia)."""

    if id_do_alvo is None or estado.proposta is None:
        return primitiva
    for dia in estado.proposta.dias:
        for atividade in dia.paradas:
            if atividade.id == id_do_alvo:
                atualizacao = {"numero_do_dia": dia.numero_do_dia, "ordem_no_dia": atividade.ordem_no_dia}
                if primitiva.saida.parametros.nome_da_parada:
                    # D19: o alvo é a MESMA atividade (mesmo id) mesmo que uma operação anterior do plano a tenha
                    # renomeado (troca de lugar): o nome passa a ser o vigente, senão `_achar_parada` acusaria ambiguidade.
                    atualizacao["nome_da_parada"] = atividade.nome_da_parada
                parametros = primitiva.saida.parametros.model_copy(update=atualizacao)
                saida = primitiva.saida.model_copy(update={"parametros": parametros})
                return Primitiva(saida, primitiva.candidato, primitiva.motivo, primitiva.alternativas, id_do_alvo)
    return None


def _planejar_primitiva(
    estado: ContextoDaViagem,
    primitiva: Primitiva,
    mensagem: str | None,
):
    """Planeja uma operação simples sobre o estado. Tenta as alternativas se a principal for recusada.

    Devolve `(operacao, primitiva_usada, plano, novo_estado)` ou o plano de recusa.
    """

    if primitiva.item_novo is not None:
        return _planejar_nova(estado, primitiva)
    ultima: PlanoDeAlteracao | None = None
    for candidata in [primitiva, *primitiva.alternativas]:
        candidata = _com_ordem_atual(estado, candidata, primitiva.id_do_alvo)
        if candidata is None:
            return _pergunta("operacao_recusada", "Uma atividade do pedido não está mais no dia depois das mudanças anteriores. Pode ajustar o pedido?")
        plano = planejar_alteracao(estado, candidata.saida, mensagem, (candidata.candidato,) if candidata.candidato else ())
        if plano.situacao != "validada" or operacao_executavel(plano) is None:
            ultima = ultima or plano
            continue
        operacao = plano.operacoes[0]
        if operacao.tipo == "adicionar_parada":
            operacao = operacao.model_copy(update={"id_da_nova_parada": uuid.uuid4()})
        try:
            novo = aplicar_ao_contexto(estado, operacao)
        except ExecucaoRecusada as erro:
            ultima = ultima or _pergunta("operacao_recusada", f"{erro} Pode ajustar o pedido?")
            continue
        return operacao, candidata, plano, novo
    return ultima or _pergunta("operacao_recusada", "Não consegui montar essa mudança. Pode ajustar o pedido?")
