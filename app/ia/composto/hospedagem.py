"""Hospedagem e aeroportos: planejamento, escolha de hotel pela lista e ajustes da saída.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import re
import uuid
from typing import Callable
from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada, PlanoDeAlteracao
from app.ia.alteracao import _IMPACTO, _plano
from app.servicos.blocos_de_destino import calcular_blocos
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto, ParadaDoContexto
from app.ia.prompts.saida import ParametrosDeAlteracao, SaidaDeAlteracao
from app.servicos.recomendacoes import Candidato
from app.ia.validacao import _compativel as _cidade_compativel
from app.ia.validacao import _normalizar as _normalizar_cidade
from app.ia.validacao import (
    LIMITE_DE_VIZINHANCA_EM_KM,
    graus_em_km,
    lugar_verificado_aceito,
    pontos_localizados,
)
from app.mapas.pesquisa import categoria_aceita
from app.ia.composto.contexto_em_memoria import aplicar_ao_contexto
from app.ia.composto.expansoes import _expandir_chegada
from app.ia.composto.linguagem import _GENERICAS_DE_NOME, _normal, ordinal_escolhido
from app.ia.composto.tipos import (
    ANTECEDENCIA_PADRAO_DA_SAIDA,
    Expansao,
    ItemDeOperacao,
    Primitiva,
    _MAXIMO_DE_RETIRADAS_AO_ADAPTAR,
    _MENOR_ATIVIDADE,
    _TIPOS_FIXOS,
    _dia_ou_pergunta,
    _dias_ordenados,
    _ler_hora,
    _minutos,
    _ordenar_por_ordem_decrescente,
    _pergunta,
    _saida_horario,
    _saida_remover,
    _texto_hora,
)


# ---------- Tarefa 12: hospedagem e aeroportos ----------

_AVISO_SEM_RESERVA = "Isto é um registro do seu planejamento, não uma reserva."


def _saida_neutra() -> SaidaDeAlteracao:
    return SaidaDeAlteracao(texto="x", operacao="alterar_horarios", parametros=ParametrosDeAlteracao())


def _eh_aeroporto(candidato: Candidato) -> bool:
    """A mesma regra da busca (`mapas.pesquisa.categoria_aceita`): tipo principal e tipos do Google; sem tipo, não se recusa."""

    return categoria_aceita("aeroporto", candidato.tipo_principal, list(candidato.tipos))


def _destinos_do_estado(estado: ContextoDaViagem) -> list[str]:
    nomes: list[str] = []
    for destino in estado.destinos:
        nome = destino.cidade or destino.nome_destino
        if nome and nome not in nomes:
            nomes.append(nome)
    return nomes


def _da_viagem(estado: ContextoDaViagem, candidato: Candidato, *, com_partida: bool = True) -> bool:
    """Mesma regra do plano e da execução: cidade da viagem (sem homônimo distante) ou a até 100 km das paradas."""

    return lugar_verificado_aceito(
        estado, candidato.cidade, candidato.pais, candidato.latitude, candidato.longitude, candidato.sigla_do_pais,
        com_partida=com_partida,
    )


def plano_inviavel_por_cidade(estado: ContextoDaViagem, cidade: str, o_que: str, *, nao_encontrado: bool = False) -> PlanoDeAlteracao:
    """Mesma recusa estruturada de `_fora_da_viagem`, para quando só se sabe o NOME da cidade (antes de pesquisar)."""

    destinos = _destinos_do_estado(estado)
    da_viagem = f" (destinos: {', '.join(destinos)})" if destinos else ""
    if nao_encontrado:  # D17(b): a busca voltou, mas nenhum resultado é do lugar pedido
        pergunta = (
            f"Não encontrei {o_que} em {cidade} perto desta viagem{da_viagem}. "
            "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
        )
    else:
        pergunta = (
            f"Não consigo definir {o_que} em {cidade}: ela não faz parte desta viagem{da_viagem}. "
            "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
        )
    primeira = destinos[0] if destinos else "a viagem"
    return _pergunta("inviavel_geografico", pergunta, [f"Procurar em {primeira}", "Manter como está"])


def _fora_da_viagem(estado: ContextoDaViagem, candidato: Candidato, o_que: str) -> PlanoDeAlteracao:
    """Recusa objetiva (S4.3): o lugar não é da viagem. Explica e oferece uma alternativa dentro dela."""

    destinos = _destinos_do_estado(estado)
    onde = ", ".join(parte for parte in (candidato.cidade, candidato.pais) if parte) or "outro lugar"
    da_viagem = f" (destinos: {', '.join(destinos)})" if destinos else ""
    pergunta = (
        f"Não consigo definir {candidato.nome} como {o_que}: fica em {onde}, que não faz parte desta viagem{da_viagem}. "
        "Posso procurar uma opção perto dos destinos ou manter como está. O que prefere?"
    )
    primeira = destinos[0] if destinos else "a viagem"
    return _pergunta("inviavel_geografico", pergunta, [f"Procurar em {primeira}", "Manter como está"])


def _hotel_nomeado(candidato: Candidato, mensagem: str | None, *, por_posicao: bool = True) -> bool:
    """A mensagem ESCOLHE este hotel: o nomeia, repete uma opção da lista ou a indica pela posição ("o segundo", "opção 2").

    Nomear: as palavras do nome que não são genéricas nem a própria área pedida estão na mensagem ("Ritz Leblon Hotel" não é
    nomeado por "um hotel no Leblon"; falta "ritz"). Sem nenhuma palavra distintiva ("Rio Hotel", "Janeiro Hotel") vale o nome
    inteiro. Hotel batizado só com o nome da área ("Santa Teresa Hotel") nunca é nomeado por um pedido de área.
    """

    from app.ia.destino_citado import area_pedida

    texto = _normal(mensagem)
    if not texto:
        return False
    posicao = ordinal_escolhido(mensagem) if por_posicao else None
    if posicao is not None and candidato.por_area:
        # A posição é a da lista que a pessoa VIU (`numero` do candidato guardado), não a da busca do servidor.
        return posicao == candidato.numero
    nome_inteiro = _normal(candidato.nome)
    if nome_inteiro and (nome_inteiro == texto or f" {nome_inteiro} " in f" {texto} "):
        return True  # o clique na opção (texto igual) ou o nome completo dentro da frase
    palavras_da_mensagem = set(texto.replace(",", " ").split())
    area = area_pedida(mensagem) or frozenset()
    primeiro_trecho = re.split(r"\s[-–—|]\s|,", candidato.nome)[0]
    distintivas = [
        p for p in _normal(primeiro_trecho).replace("-", " ").split() if len(p) >= 3 and p not in _GENERICAS_DE_NOME and p not in area
    ]
    if not distintivas:
        # só palavras genéricas ou da área: o nome inteiro (sem a área pedida) precisa estar na mensagem
        todas = [p for p in _normal(primeiro_trecho).split() if p not in area]
        return bool(todas) and not area and all(p in palavras_da_mensagem for p in todas)
    return all(p in palavras_da_mensagem for p in distintivas)


def lista_de_hotel_imediata(
    candidatos: tuple[Candidato, ...], ultima_fala_do_assistente: str | None, lista_exibida_agora: bool = False
) -> bool:
    """R1: a fala IMEDIATAMENTE anterior do assistente é a lista de área (cita algum hotel da lista) ou a pergunta `hospedagem_escolha`."""

    if lista_exibida_agora and any(c.por_area for c in candidatos):
        return True  # o último turno exibiu a lista de área (registro do servidor; o texto da fala pode não citar os nomes)
    texto = _normal(ultima_fala_do_assistente)
    if not texto:
        return False
    if "qual destes hoteis prefere" in texto:
        return True
    return any(
        _normal(nome) and _normal(nome) in texto for c in candidatos if c.por_area for nome in (c.nome, *c.opcoes_da_area)
    )


_COM_VERBO = re.compile(
    r"\b(inclu\w*|adicion\w*|coloc\w*|poe|bota\w*|quero|queria|gostei|vamos|ver|mostr\w*|detalh\w*|fal\w*|conta|diga|tir\w*|remov\w*|troc\w*|"
    r"reserv\w*|escolh\w*|fico|ficar|prefiro)\b"
)


# E2-1: pergunta de INFORMAÇÃO sobre a opção ("o primeiro é caro?", "o segundo é longe?", "e o primeiro?") vai ao modelo, não vira
# "o que fazer com ele?".
_PERGUNTA_DE_INFORMACAO = re.compile(
    r"\b(e|eh|fica|ficam|custa|custam|tem|qual|quais|quanto|quantos|quando|onde|como|porque|abre|fecha|funciona|horario|horarios|"
    r"preco|caro|barato|longe|perto|nota|avaliacao|avaliado|melhor|pior|diferenca)\b"
)


def escolha_sem_verbo(
    candidatos: tuple[Candidato, ...], mensagem: str | None, lista_acabou_de_ser_exibida: bool
) -> Candidato | None:
    """P2: mensagem curta que só ESCOLHE uma opção da lista que o turno anterior acabou de mostrar ("a terceira", "opção 2").

    `lista_acabou_de_ser_exibida` vem do registro da lista exibida no turno anterior (não do texto da fala). Sem verbo de
    incluir/ver/tirar e SEM cara de pergunta ("?", "é caro", "fica longe", "qual…"): o servidor pergunta "o que fazer com ela?"
    com dois botões; pergunta de informação segue para o modelo.
    """

    texto = _normal(mensagem)
    if (
        not texto
        or not lista_acabou_de_ser_exibida
        or not candidatos
        or "?" in (mensagem or "")
        or len(texto.split()) > 5
        or texto.startswith(("nao", "nem"))
        or _COM_VERBO.search(texto)
        or _PERGUNTA_DE_INFORMACAO.search(texto)
    ):
        return None
    posicao = ordinal_escolhido(mensagem)
    if posicao is None:
        return None
    return next((c for c in candidatos if c.numero == posicao), None)


def hotel_escolhido_da_lista(
    candidatos: tuple[Candidato, ...], mensagem: str | None, *, imediato: bool = False
) -> Candidato | None:
    """O hotel que a mensagem ESCOLHE entre os da última lista de área mostrada, se for um só.

    Por nome (nome inteiro/palavras distintivas) vale sempre; por POSIÇÃO ("o segundo", "opção 2") só no turno imediatamente
    seguinte à lista (`imediato`) e sem substantivo depois do ordinal (R1).
    """

    da_area = [c for c in candidatos if c.por_area]
    achados = [c for c in da_area if _hotel_nomeado(c, mensagem, por_posicao=imediato)]
    return achados[0] if len(achados) == 1 else None


def _expandir_nova(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
    mensagem: str | None = None,
) -> Expansao | PlanoDeAlteracao:
    if estado.proposta is None or not estado.proposta.dias:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    candidato: Candidato | None = None
    if item.lugar_ref:
        candidato = resolver(item.lugar_ref)
        if candidato is None:
            return _pergunta(
                "lugar_desconhecido",
                "Esse lugar ainda não foi pesquisado no mapa, então ele ainda não pode entrar no roteiro como lugar verificado. "
                "Quer que eu pesquise na cidade da viagem?",
            )
    if item.operacao == "definir_hospedagem":
        if candidato is None:
            return _pergunta("hospedagem_sem_lugar", "Qual é o hotel? Diga o nome para eu conferir no mapa.")
        if not categoria_aceita("hospedagem", candidato.tipo_principal, list(candidato.tipos)):
            return _pergunta(
                "hospedagem_invalida",
                f"{candidato.nome} não aparece no mapa como hospedagem. Quer que eu procure outro hotel?",
                ["Procurar outro hotel", "Manter a hospedagem atual"],
            )
        if not _da_viagem(estado, candidato, com_partida=False):
            return _fora_da_viagem(estado, candidato, "hospedagem")
        if candidato.por_area and not _hotel_nomeado(candidato, mensagem):
            # D18: a pessoa pediu uma ÁREA, não um hotel: o assistente não escolhe por ela; mostra as opções verificadas.
            opcoes = list(candidato.opcoes_da_area) or [candidato.nome]
            return _pergunta("hospedagem_escolha", "Qual destes hotéis prefere? Escolha um e eu preparo a alteração.", opcoes[:4])
        return Expansao([Primitiva(_saida_neutra(), candidato, item_novo=item)], "", item.operacao)
    chegada = item.operacao == "definir_aeroporto_chegada"
    texto_da_hora = item.hora_de_chegada if chegada else item.hora_de_saida
    hora = _ler_hora(texto_da_hora)
    if texto_da_hora and hora is None:
        return _pergunta("parametros_invalidos", "Não entendi o horário do voo. Pode repetir (horário no formato 14:30)?")
    if candidato is None and hora is None:
        rotulo = "chegada" if chegada else "saída"
        return _pergunta("aeroporto_sem_dados", f"Qual é o aeroporto de {rotulo}? Diga o nome para eu conferir no mapa.")
    if candidato is not None and not _eh_aeroporto(candidato):
        return _pergunta(
            "aeroporto_invalido",
            f"{candidato.nome} não aparece no mapa como aeroporto. Quer que eu procure o aeroporto certo?",
            ["Procurar o aeroporto", "Cancelar"],
        )
    if candidato is not None and not _da_viagem(estado, candidato, com_partida=False):
        return _fora_da_viagem(estado, candidato, "aeroporto")
    primitivas = [Primitiva(_saida_neutra(), candidato, item_novo=item)]
    avisos: list[str] = []
    entendi = None
    dias = _dias_ordenados(estado)
    if hora is None:
        quando = "chegada" if chegada else "saída"
        avisos.append(
            f"Ainda não sei o horário do voo de {quando}; o dia {dias[0].numero_do_dia if chegada else dias[-1].numero_do_dia} "
            f"não foi reorganizado."
        )
        return Expansao(primitivas, "", item.operacao, avisos=avisos)
    if chegada:
        ajuste = _expandir_chegada(
            estado,
            ItemDeOperacao(
                operacao="ajustar_chegada",
                numero_do_dia=dias[0].numero_do_dia,
                hora_de_chegada=item.hora_de_chegada,
                margem_minutos=item.margem_minutos,
                se_nao_couber=item.se_nao_couber,
            ),
        )
        if isinstance(ajuste, PlanoDeAlteracao):
            if ajuste.codigo != "nada_a_ajustar":
                return ajuste
            return Expansao(primitivas, "", item.operacao, avisos=avisos)
        return Expansao(
            [*primitivas, *ajuste.primitivas], ajuste.cabecalho, item.operacao,
            avisos=avisos, entendi=ajuste.entendi, motivo=ajuste.motivo,
        )
    ajuste = _ajustes_da_saida(
        estado, dias[-1], _minutos(hora), item.margem_minutos, item.se_nao_couber,
    )
    if isinstance(ajuste, PlanoDeAlteracao):
        return ajuste
    return Expansao(
        [*primitivas, *ajuste.primitivas], ajuste.cabecalho, item.operacao,
        avisos=ajuste.avisos, entendi=ajuste.entendi, motivo=ajuste.motivo,
    )


def _com_hora_da_chegada(estado: ContextoDaViagem, item: ItemDeOperacao, expansao):
    """D10: `ajustar_chegada` no dia 1 também guarda a hora do voo (`viagens.hora_de_chegada`). Em outro dia, não."""

    dias = _dias_ordenados(estado)
    if not dias:
        return expansao
    numero = item.numero_do_dia if item.numero_do_dia is not None else (dias[0].numero_do_dia if len(dias) == 1 else None)
    if isinstance(expansao, PlanoDeAlteracao):
        if expansao.codigo == "nada_a_ajustar" and numero == dias[0].numero_do_dia and _ler_hora(item.hora_de_chegada) is not None:
            # P8: o dia 1 já começa depois da chegada, mas a hora do voo é dado novo: o plano é só o registro dela (sem pergunta).
            hora = _texto_hora(_minutos(_ler_hora(item.hora_de_chegada)))
            registro = Primitiva(
                _saida_neutra(),
                item_novo=ItemDeOperacao(operacao="definir_aeroporto_chegada", hora_de_chegada=item.hora_de_chegada),
            )
            return Expansao(
                [registro], "", item.operacao,
                avisos=[f"O dia {numero} já começa depois da chegada às {hora}; só registrei o horário do voo."],
                entendi=f"Você chega no dia {numero} às {hora}.",
            )
        return expansao
    if not isinstance(expansao, Expansao):
        return expansao
    if numero != dias[0].numero_do_dia:
        return expansao
    registro = Primitiva(
        _saida_neutra(),
        item_novo=ItemDeOperacao(operacao="definir_aeroporto_chegada", hora_de_chegada=item.hora_de_chegada),
    )
    return Expansao(
        [registro, *expansao.primitivas], expansao.cabecalho, expansao.tipo,
        avisos=expansao.avisos, entendi=expansao.entendi, motivo=expansao.motivo,
    )


def _expandir_saida(
    estado: ContextoDaViagem,
    item: ItemDeOperacao,
    resolver: Callable[[str | None], Candidato | None],
) -> Expansao | PlanoDeAlteracao:
    """`ajustar_saida`: o último dia (ou o dia citado) termina `antecedência` antes do voo. Grava só a hora do voo."""

    del resolver
    ordenados = _dias_ordenados(estado)
    if not ordenados:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    ultimo = ordenados[-1].numero_do_dia
    if item.numero_do_dia is not None and item.numero_do_dia != ultimo:
        # D10: o voo de saída vale para o último dia (é nele que `viagens.hora_de_saida` se aplica).
        return _pergunta(
            "saida_dia_invalido",
            f"O voo de saída vale para o último dia da viagem (dia {ultimo}). Quer ajustar o dia {ultimo} ao voo?",
            [f"Ajustar o dia {ultimo}", "Cancelar"],
        )
    dia = _dia_ou_pergunta(estado, ultimo)
    if isinstance(dia, PlanoDeAlteracao):
        return dia
    hora = _ler_hora(item.hora_de_saida)
    if hora is None:
        return _pergunta("saida_sem_horario", f"A que horas é o seu voo de saída no dia {dia.numero_do_dia}? (por exemplo, 20:00)")
    ajuste = _ajustes_da_saida(estado, dia, _minutos(hora), item.margem_minutos, item.se_nao_couber)
    if isinstance(ajuste, PlanoDeAlteracao):
        return ajuste
    registro = Primitiva(
        _saida_neutra(),
        item_novo=ItemDeOperacao(operacao="definir_aeroporto_saida", hora_de_saida=item.hora_de_saida, margem_minutos=item.margem_minutos),
    )
    return Expansao([registro, *ajuste.primitivas], ajuste.cabecalho, "ajustar_saida", avisos=ajuste.avisos, entendi=ajuste.entendi, motivo=ajuste.motivo)


def _ajustes_da_saida(
    estado: ContextoDaViagem,
    dia: DiaDoContexto,
    voo: int | None,
    margem: int | None,
    escolha: str | None,
) -> Expansao | PlanoDeAlteracao:
    """Encurta ou retira o que passaria do limite (voo − antecedência). Sem hora do voo ninguém chama esta função."""

    if voo is None:
        return _pergunta("saida_sem_horario", f"A que horas é o seu voo de saída no dia {dia.numero_do_dia}? (por exemplo, 20:00)")
    antecedencia = _antecedencia_da_saida(estado, margem)
    if not 0 <= antecedencia <= 1440:
        return _pergunta("margem_invalida", "A antecedência antes do voo deve ficar entre 0 e 24 horas. Qual você prefere?")
    limite = voo - antecedencia
    horas_de_antecedencia = f"{antecedencia // 60} h" + (f" {antecedencia % 60:02d} min" if antecedencia % 60 else "")
    avisos = [
        f"Considerei {horas_de_antecedencia} de antecedência antes do voo; se preferir outra, é só dizer.",
        "O tempo até o aeroporto será conferido ao calcular o dia.",
    ]
    cabecalho = f"Ajustar o dia {dia.numero_do_dia} ao voo às {_texto_hora(voo)}, com {horas_de_antecedencia} de antecedência."
    entendi = f"Você sai no dia {dia.numero_do_dia}, voo às {_texto_hora(voo)}."
    if limite <= 0:
        return _pergunta("margem_invalida", "Com essa antecedência o dia não teria horário útil antes do voo. Qual antecedência você prefere?")
    sair: list[ParadaDoContexto] = []
    encurtar: list[tuple[ParadaDoContexto, int, int, str]] = []
    for atividade in sorted(dia.paradas, key=lambda p: p.ordem_no_dia):
        inicio, fim = _minutos(atividade.hora_de_inicio), _minutos(atividade.hora_de_fim)
        if inicio is None or atividade.tipo_da_parada in _TIPOS_FIXOS or atividade.tipo_da_parada in ("chegada", "livre"):
            continue
        termino = fim if fim is not None else inicio
        if termino <= limite:
            continue
        if limite - inicio >= _MENOR_ATIVIDADE:
            encurtar.append((atividade, inicio, limite, f"precisa terminar às {_texto_hora(limite)}, antes do voo"))
        else:
            sair.append(atividade)
    if not sair and not encurtar:
        return Expansao([], cabecalho, "ajustar_saida", avisos=avisos, entendi=entendi, motivo=None)
    if sair and escolha == "manter":
        primeiro = min(_minutos(a.hora_de_inicio) or 0 for a in sair)
        novo_voo = primeiro + _MENOR_ATIVIDADE + antecedencia
        return _pergunta(
            "saida_novo_horario",
            f"Para manter tudo como está, o voo de saída no dia {dia.numero_do_dia} teria de ser depois das {_texto_hora(novo_voo)} "
            f"(com {horas_de_antecedencia} de antecedência). A que horas é o seu voo?",
        )
    adaptar = escolha == "adaptar"
    if adaptar and len(sair) <= _MAXIMO_DE_RETIRADAS_AO_ADAPTAR:
        escolha = "retirar"
    elif adaptar:
        escolha = None
    if sair and escolha is None:
        nomes = ", ".join(f"“{a.nome_da_parada}”" for a in sair[:3]) + (f" e mais {len(sair) - 3}" if len(sair) > 3 else "")
        verbo = "não cabe" if len(sair) == 1 else "não cabem"
        return _pergunta(
            "saida_atividade_nao_cabe",
            f"Com o voo às {_texto_hora(voo)}, {nomes} {verbo} no dia {dia.numero_do_dia}. O que você prefere?",
            ["Retirar do roteiro", "Manter e mudar o horário do voo"],
        )
    primitivas: list[Primitiva] = []
    for atividade in sair:
        primitivas.append(
            Primitiva(
                _saida_remover(dia.numero_do_dia, atividade.ordem_no_dia),
                motivo=f"não cabe antes do voo às {_texto_hora(voo)} e você escolheu retirar; será RETIRADA do roteiro",
                id_do_alvo=atividade.id,
            )
        )
    for atividade, inicio, fim, motivo in encurtar:
        primitivas.append(Primitiva(_saida_horario(dia.numero_do_dia, atividade.ordem_no_dia, inicio, fim), motivo=motivo, id_do_alvo=atividade.id))
    motivo_curto = (
        f"Não cabe antes do voo às {_texto_hora(voo)}." if len(sair) == 1
        else f"Não cabem antes do voo às {_texto_hora(voo)}." if sair
        else "O que passaria do limite antes do voo termina mais cedo."
    )
    return Expansao(_ordenar_por_ordem_decrescente(primitivas), cabecalho, "ajustar_saida", avisos=avisos, entendi=entendi, motivo=motivo_curto)


def _antecedencia_da_saida(estado: ContextoDaViagem, margem: int | None) -> int:
    if margem is not None:
        return margem
    guardada = estado.viagem.antecedencia_da_saida_em_minutos
    return ANTECEDENCIA_PADRAO_DA_SAIDA if guardada is None else guardada


def _eh_registro(operacao: OperacaoPlanejada) -> bool:
    """Registro só da hora do voo (aeroporto sem lugar), que o plano acrescenta a `ajustar_chegada/saida` (D10)."""

    return operacao.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida") and operacao.nome_novo is None and operacao.registra_voo is None


def _planejar_nova(estado: ContextoDaViagem, primitiva: Primitiva):
    """Planeja hospedagem/aeroporto sobre o estado. Devolve `(operacao, primitiva, plano, novo_estado)` ou a recusa."""

    item = primitiva.item_novo
    candidato = primitiva.candidato
    if item is None or estado.proposta is None or not estado.proposta.dias:
        return _pergunta("proposta_ausente", "Não há roteiro vigente para alterar.")
    if candidato is not None and not _da_viagem(estado, candidato, com_partida=False):
        return _fora_da_viagem(estado, candidato, "hospedagem" if item.operacao == "definir_hospedagem" else "aeroporto")
    if item.operacao == "definir_hospedagem":
        planejada = _planejar_hospedagem(estado, item, candidato)
    else:
        planejada = _planejar_aeroporto(estado, item, candidato)
    if isinstance(planejada, PlanoDeAlteracao):
        return planejada
    operacao, avisos, ausentes = planejada
    try:
        novo = aplicar_ao_contexto(estado, operacao)
    except ExecucaoRecusada as erro:
        return _pergunta("operacao_recusada", f"{erro} Pode ajustar o pedido?")
    plano = _plano(
        classificacao="alteracao",
        situacao="validada",
        exige_confirmacao=True,
        referencia_de_confirmacao=operacao.referencia,
        resumo=operacao.explicacao,
        operacoes=[operacao],
        avisos=avisos,
        informacoes_ausentes=ausentes,
        impactos=[_IMPACTO, *avisos],
    )
    return operacao, primitiva, plano, novo


def _hospedagens_do_estado(estado: ContextoDaViagem) -> list[tuple[DiaDoContexto, ParadaDoContexto]]:
    return [
        (dia, parada)
        for dia in _dias_ordenados(estado)
        for parada in sorted(dia.paradas, key=lambda p: p.ordem_no_dia)
        if parada.tipo_da_parada == "hospedagem"
    ]


def _cidades_do_dia(dia: DiaDoContexto) -> list[str]:
    return [p.cidade for p in dia.paradas if p.cidade and p.tipo_da_parada not in ("chegada", "livre", "deslocamento")]


def _mesma_cidade(esquerda: str | None, direita: str | None) -> bool:
    return bool(esquerda) and bool(direita) and _cidade_compativel(_normalizar_cidade(esquerda), _normalizar_cidade(direita))


def _perto(dia: DiaDoContexto, candidato: Candidato) -> bool:
    """Alguma parada localizada do dia a até o limite de vizinhança do candidato (linha reta, cálculo local)."""

    if candidato.latitude is None or candidato.longitude is None:
        return False
    return any(
        graus_em_km(float(candidato.latitude), float(candidato.longitude), lat, lon) <= LIMITE_DE_VIZINHANCA_EM_KM
        for lat, lon in pontos_localizados(dia)
    )


def _dias_do_mesmo_hotel(hospedagens, alvo) -> list[int]:
    """Dias das paradas de hospedagem do MESMO hotel contíguas a `alvo` (mesma regra de `aplicar_alteracao`)."""

    def chave(parada):
        if parada.lugar is not None:
            return ("lugar", parada.lugar.id)
        return ("nome", " ".join((parada.nome_da_parada or "").casefold().split()))

    posicao = next((i for i, (_d, p) in enumerate(hospedagens) if p.id == alvo.id), None)
    if posicao is None:
        return []
    k = chave(alvo)
    inicio = fim = posicao
    while inicio > 0 and chave(hospedagens[inicio - 1][1]) == k:
        inicio -= 1
    while fim + 1 < len(hospedagens) and chave(hospedagens[fim + 1][1]) == k:
        fim += 1
    return [d.numero_do_dia for d, _p in hospedagens[inicio : fim + 1]]


def _planejar_hospedagem(estado: ContextoDaViagem, item: ItemDeOperacao, candidato: Candidato | None):
    if candidato is None:
        return _pergunta("hospedagem_sem_lugar", "Qual é o hotel? Diga o nome para eu conferir no mapa.")
    dias = _dias_ordenados(estado)
    hospedagens = _hospedagens_do_estado(estado)
    blocos = calcular_blocos(dias, estado.destinos)  # as paradas do contexto trazem `lugar`: a coordenada já vale
    bloco_pedido = blocos.da_cidade(candidato.cidade, candidato.pais)
    dia: DiaDoContexto | None = None
    alvo: ParadaDoContexto | None = None

    def _do_bloco(bloco: int) -> list[tuple[DiaDoContexto, ParadaDoContexto]]:
        return [(d, p) for d, p in hospedagens if blocos.da_hospedagem(p, d.numero_do_dia) == bloco]

    def cobre(numero: int, dia_alvo: DiaDoContexto) -> tuple[DiaDoContexto, ParadaDoContexto] | None:
        """Hotel que vale no dia (D9: o último com dia ≤ ao dia; T20: só os do bloco do destino), se for da cidade pedida ou do dia."""

        bloco = blocos.do_dia(numero)
        do_bloco = _do_bloco(bloco)
        if not do_bloco:
            return None
        vigentes = [(d, p) for d, p in do_bloco if d.numero_do_dia <= numero]
        d, p = vigentes[-1] if vigentes else do_bloco[0]
        da_cidade = (
            bloco == bloco_pedido  # o hotel do bloco da cidade pedida, mesmo escrito em outro idioma ("Brussel")
            or _mesma_cidade(p.cidade, candidato.cidade)
            or any(_mesma_cidade(p.cidade, c) for c in _cidades_do_dia(dia_alvo))
        )
        return (d, p) if da_cidade else None

    if item.numero_do_dia is not None:
        achado = _dia_ou_pergunta(estado, item.numero_do_dia)
        if isinstance(achado, PlanoDeAlteracao):
            return achado
        no_dia = [p for d, p in hospedagens if d.id == achado.id]
        if no_dia:
            dia, alvo = achado, no_dia[0]
        else:
            coberto = cobre(achado.numero_do_dia, achado)
            dia, alvo = coberto if coberto is not None else (achado, None)
    elif bloco_pedido is not None:
        # T20: a cidade pedida é um destino: quem decide é o BLOCO dela, nunca um dia de outra cidade que só a cita (a véspera
        # com o jantar ou o check-in já em Bruxelas).
        primeiro = next(d for d in dias if d.numero_do_dia == blocos.blocos[bloco_pedido].dias[0])
        do_bloco = _do_bloco(bloco_pedido)
        if do_bloco:
            vigentes = [(d, p) for d, p in do_bloco if d.numero_do_dia <= primeiro.numero_do_dia]
            dia, alvo = vigentes[-1] if vigentes else do_bloco[0]
        else:
            dia, alvo = primeiro, None
    else:
        dias_da_cidade = [d for d in dias if any(_mesma_cidade(candidato.cidade, c) for c in _cidades_do_dia(d))]
        if dias_da_cidade:
            # Destino-país: o dia em que a maior parte das atividades é na cidade pedida; uma só atividade na véspera não basta.
            primeiro = next(
                (
                    d
                    for d in dias_da_cidade
                    if 2 * sum(_mesma_cidade(candidato.cidade, c) for c in _cidades_do_dia(d)) > len(_cidades_do_dia(d))
                ),
                dias_da_cidade[0],
            )
            coberto = cobre(primeiro.numero_do_dia, primeiro)
            # Sem hotel que valha na cidade pedida, o novo entra no 1º dia dela (nunca troca o hotel de outra cidade).
            dia, alvo = coberto if coberto is not None else (primeiro, None)
        else:
            # N2/D11: o nome da cidade não casou com nenhum dia (município vizinho). A faixa vem da PROXIMIDADE: os dias cujas
            # paradas localizadas estão a até o limite de vizinhança do hotel pedido, a mesma regra que o validou.
            proximos = [d for d in dias if _perto(d, candidato)]
            if not proximos:
                if not hospedagens:
                    dia = dias[0]
                else:
                    opcoes = [f"Dia {d.numero_do_dia}: {p.nome_da_parada}" for d, p in hospedagens[:8]]
                    # R2: com `numero_do_dia=1` a chamada seguinte TROCA o hotel que o dia 1 já tem; o texto diz o que acontece.
                    dia1_tem_hotel = any(d.numero_do_dia == dias[0].numero_do_dia for d, _p in hospedagens)
                    ultima = (
                        f"Trocar a hospedagem do dia {dias[0].numero_do_dia}"
                        if dia1_tem_hotel
                        else f"Incluir como nova hospedagem no dia {dias[0].numero_do_dia}"
                    )
                    return _pergunta(
                        "hospedagem_ambigua",
                        f"Não sei a qual parte da viagem pertence {candidato.nome}. Qual hospedagem quer trocar?",
                        [*opcoes, ultima],
                    )
            else:
                escolhas = [cobre(x.numero_do_dia, x) or (x, None) for x in proximos]
                distintas = {(d.id, p.id if p is not None else None) for d, p in escolhas}
                if len(distintas) > 1 and any(p is not None for _d, p in escolhas):
                    opcoes = [f"Dia {d.numero_do_dia}: {p.nome_da_parada}" for d, p in hospedagens[:8]]
                    return _pergunta("hospedagem_ambigua", "Esse hotel fica perto de mais de uma parte da viagem. Qual hospedagem quer trocar?", opcoes)
                # Faixa coberta por um hotel: troca esse. Sem hotel que valha ali (outra cidade): hotel novo no 1º dia próximo.
                dia, alvo = escolhas[0]
    assert dia is not None
    cidade = candidato.cidade or (alvo.cidade if alvo else None) or next(iter(_cidades_do_dia(dia)), None)
    pais = candidato.pais or (alvo.pais if alvo else None) or next((p.pais for p in dia.paradas if p.pais), None)
    if not cidade or not pais:
        return _pergunta(
            "cidade_nao_confirmada",
            f"Não consegui confirmar pelo mapa em que cidade fica {candidato.nome}, então não posso defini-lo como hospedagem. Quer que eu procure outro hotel?",
            ["Procurar outro hotel", "Cancelar"],
        )
    nova = None if alvo is not None else uuid.uuid4()
    atual = alvo.nome_da_parada if alvo is not None else None
    explicacao = (
        f"Trocar a hospedagem {atual} por {candidato.nome} (dia {dia.numero_do_dia})."
        if atual
        else f"Definir {candidato.nome} como hospedagem (dia {dia.numero_do_dia})."
    )
    operacao = OperacaoPlanejada(
        referencia=f"definir_hospedagem:{dia.numero_do_dia}:{alvo.ordem_no_dia if alvo else 0}",
        tipo="definir_hospedagem",
        entidade="dia",
        id_do_dia=dia.id,
        id_da_parada=alvo.id if alvo else None,
        numero_do_dia=dia.numero_do_dia,
        ordem_no_dia=alvo.ordem_no_dia if alvo else None,
        nome_da_parada=atual,
        nome_novo=candidato.nome,
        cidade=cidade,
        pais=pais,
        nome_do_lugar_atual=atual,
        id_da_nova_parada=nova,
        explicacao=explicacao,
        justificativa="",
        valida=True,
        codigo=None,
    )
    avisos = [_AVISO_SEM_RESERVA]
    if alvo is not None:
        avisos.append(f"A nova hospedagem passa a valer para os dias seguintes em {cidade}.")
        repetidos = _dias_do_mesmo_hotel(hospedagens, alvo)
        if len(repetidos) > 1:
            avisos.append(
                "Este hotel aparece em mais de uma parada do roteiro ("
                + ", ".join(f"dia {n}" for n in repetidos)
                + "): a troca vale para todas elas."
            )
    else:
        avisos.append("Não havia hospedagem no roteiro: ela entra no fim do dia sem horário definido.")
    return operacao, avisos, []


def _planejar_aeroporto(estado: ContextoDaViagem, item: ItemDeOperacao, candidato: Candidato | None):
    chegada = item.operacao == "definir_aeroporto_chegada"
    dias = _dias_ordenados(estado)
    dia = dias[0] if chegada else dias[-1]
    texto_da_hora = item.hora_de_chegada if chegada else item.hora_de_saida
    hora = _ler_hora(texto_da_hora)
    antecedencia = None if chegada else item.margem_minutos
    if antecedencia is not None and not 0 <= antecedencia <= 1440:
        return _pergunta("margem_invalida", "A antecedência antes do voo deve ficar entre 0 e 24 horas. Qual você prefere?")
    rotulo = "chegada" if chegada else "saída"
    nome = candidato.nome if candidato is not None else None
    partes = [f"{'Chegar' if chegada else 'Sair'} pelo {nome}" if nome else f"Registrar o voo de {rotulo}"]
    partes.append(f"no dia {dia.numero_do_dia}")
    if hora is not None:
        partes.append(f"às {_texto_hora(_minutos(hora))}")
    explicacao = " ".join(partes) + "."
    atual = estado.viagem.aeroporto_de_chegada if chegada else estado.viagem.aeroporto_de_saida
    operacao = OperacaoPlanejada(
        referencia=f"{item.operacao}:{dia.numero_do_dia}:0",
        tipo=item.operacao,
        entidade="roteiro",
        id_do_dia=dia.id,
        numero_do_dia=dia.numero_do_dia,
        nome_novo=nome,
        cidade=candidato.cidade if candidato else None,
        pais=candidato.pais if candidato else None,
        hora_do_voo=hora,
        antecedencia_em_minutos=antecedencia,
        nome_do_lugar_atual=atual.nome_do_lugar if atual is not None else None,
        explicacao=explicacao,
        justificativa="",
        valida=True,
        codigo=None,
    )
    return operacao, [], (["hora_do_voo"] if hora is None else [])
