"""Aplica uma operação já resolvida sobre cópias dos dias. Não grava."""

import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, time

from app.erros import ExecucaoRecusada
from app.esquemas.alteracao import OperacaoPlanejada
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.servicos.hospedagem_do_dia import cabe_na_faixa

MENSAGEM_ROTEIRO_MUDOU = "O roteiro mudou desde este plano. A alteração não foi aplicada."
MENSAGEM_JA_EXECUTADA = "Esta alteração já foi executada."
MENSAGEM_CANCELADA = "Esta alteração foi cancelada e não pode ser executada."
MENSAGEM_PROPOSTA = "A proposta deste plano não é mais a vigente."
MENSAGEM_PARADA = "A parada deste plano não está mais nesse dia."
MENSAGEM_DIA = "O dia deste plano não está mais na proposta vigente."
MENSAGEM_ORDEM = "A ordem pedida não cabe mais nas atividades deste dia."
MENSAGEM_HORARIO = "O horário pedido não cabe mais no dia. A alteração não foi aplicada."
MENSAGEM_JANELA = "O horário final precisa ser depois do inicial. A alteração não foi aplicada."
MENSAGEM_CRONOLOGIA = "O horário pedido ficaria fora da ordem cronológica do dia. A alteração não foi aplicada."
MENSAGEM_CIDADE = "A cidade desta alteração não pertence mais à viagem."
MENSAGEM_LUGAR = "O lugar desta alteração não está mais no catálogo. Nenhum lugar foi inventado."
MENSAGEM_INVALIDA = "Esta alteração não pode ser aplicada ao roteiro."
MENSAGEM_EXPIRADA = "Esta alteração expirou. Peça a alteração de novo para confirmá-la."
PERGUNTA_DE_CONFIRMACAO = "Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?"

# Motivo estruturado do 409, por mensagem fixa. Mensagem fora da lista vira "invalida".
MOTIVOS_DE_RECUSA = {
    MENSAGEM_JA_EXECUTADA: "ja_executada",
    MENSAGEM_CANCELADA: "cancelada",
    MENSAGEM_ROTEIRO_MUDOU: "roteiro_mudou",
    MENSAGEM_PROPOSTA: "proposta_trocada",
    MENSAGEM_EXPIRADA: "expirada",
    MENSAGEM_CRONOLOGIA: "cronologia",
    MENSAGEM_HORARIO: "horario",
    MENSAGEM_JANELA: "horario_invalido",
    MENSAGEM_ORDEM: "ordem",
    MENSAGEM_PARADA: "parada",
    MENSAGEM_DIA: "dia",
    MENSAGEM_CIDADE: "cidade",
    MENSAGEM_LUGAR: "lugar",
    MENSAGEM_INVALIDA: "invalida",
}


@dataclass
class ParadaAlvo:
    id: uuid.UUID
    id_do_dia: uuid.UUID
    ordem_no_dia: int
    nome_da_parada: str
    cidade: str
    pais: str
    id_lugar: uuid.UUID | None
    hora_de_inicio: time | None
    hora_de_fim: time | None
    horario_visita: str = "ainda_nao_verificado"
    comentario: str | None = None
    # Tarefa 9. A alteração do assistente só troca ou move a parada: estes campos acompanham a
    # parada ao mover e são limpos ao substituir o lugar (não descrevem mais o local novo).
    tipo_da_parada: str | None = None
    atividade_principal: str | None = None
    descricao: str | None = None
    destaques: list[str] | None = None
    dicas: list[str] | None = None
    origem_da_hospedagem: str | None = None


@dataclass
class DiaAlvo:
    id: uuid.UUID
    numero_do_dia: int
    data_dia: date
    paradas: list[ParadaAlvo] = field(default_factory=list)


@dataclass
class EfeitoDaAlteracao:
    dias: list[DiaAlvo]
    afetados: list[uuid.UUID]
    retirar_trajetos: bool


def aplicar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    """Devolve os dias depois da operação. A lista recebida não muda."""

    copia = deepcopy(dias)
    if operacao.tipo == "adicionar_parada":
        return _adicionar(operacao, copia)
    if operacao.tipo == "remover_atividade":
        return _remover(operacao, copia)
    if operacao.tipo == "substituir_lugar":
        return _substituir(operacao, copia)
    if operacao.tipo == "alterar_horarios":
        return _horarios(operacao, copia)
    if operacao.tipo == "reorganizar_sequencia":
        return _reorganizar(operacao, copia)
    if operacao.tipo == "transferir_entre_dias":
        return _transferir(operacao, copia)
    if operacao.tipo == "definir_hospedagem":
        return _definir_hospedagem(operacao, copia)
    if operacao.tipo in ("definir_aeroporto_chegada", "definir_aeroporto_saida"):
        # Aeroporto e hora do voo são da viagem, não de um dia: a execução grava em `viagens`. Nenhuma parada muda;
        # o dia (1º ou último) fica "afetado" só para o trecho de ida/retorno ser recalculado.
        # T17: o aeroporto de chegada é do dia 1 e o de saída, do último dia, qualquer que seja o `id_do_dia` informado.
        _exigir_dia(copia, operacao.id_do_dia)
        ordenados = sorted(copia, key=lambda item: item.numero_do_dia)
        dia = ordenados[0] if operacao.tipo == "definir_aeroporto_chegada" else ordenados[-1]
        return EfeitoDaAlteracao(copia, [dia.id], True)
    raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")


def aplicar_varias(operacoes: list[OperacaoPlanejada], dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    """Aplica as operações em ordem, cada uma sobre o resultado da anterior. Tudo ou nada.

    Nada é gravado aqui: devolve os dias finais (cópias). Qualquer recusa (`ExecucaoRecusada`) em qualquer
    operação, ou um dia final fora da ordem cronológica ou com horários sobrepostos, descarta o conjunto
    inteiro. É a mesma função `aplicar` do plano de uma operação, então planejar e executar não divergem.
    """

    atuais = dias
    afetados: list[uuid.UUID] = []
    retirar = False
    for operacao in operacoes:
        efeito = aplicar(operacao, atuais)
        atuais = efeito.dias
        afetados.extend(item for item in efeito.afetados if item not in afetados)
        retirar = retirar or efeito.retirar_trajetos
    for dia in atuais:
        if dia.id in afetados:
            _exigir_dia_coerente(dia)
    return EfeitoDaAlteracao(atuais, afetados, retirar)


def _exigir_dia_coerente(dia: DiaAlvo) -> None:
    ordenadas = sorted(dia.paradas, key=lambda parada: parada.ordem_no_dia)
    if not ordem_cronologica([parada.hora_de_inicio for parada in ordenadas]):
        raise ExecucaoRecusada(MENSAGEM_CRONOLOGIA, "cronologia")
    marcadas = [
        (_sem_fuso(parada.hora_de_inicio), _sem_fuso(parada.hora_de_fim))
        for parada in ordenadas
        if parada.hora_de_inicio is not None and parada.hora_de_fim is not None
    ]
    for indice, (inicio, fim) in enumerate(marcadas):
        if fim <= inicio:
            raise ExecucaoRecusada(MENSAGEM_JANELA, "horario_invalido")
        for outro_inicio, outro_fim in marcadas[indice + 1 :]:
            if inicio < outro_fim and outro_inicio < fim:
                raise ExecucaoRecusada(MENSAGEM_HORARIO, "horario")


def _sem_fuso(valor: time | None) -> time | None:
    """O roteiro guarda relógio sem fuso; comparar com hora com fuso levantaria TypeError."""

    return None if valor is None else valor.replace(tzinfo=None)


def ordem_cronologica(horarios: list[time | None]) -> bool:
    """Os inícios com horário, na ordem do dia, nunca andam para trás."""

    marcados = [_sem_fuso(item) for item in horarios if item is not None]
    return all(anterior <= seguinte for anterior, seguinte in zip(marcados, marcados[1:]))


def posicao_cronologica(horarios: list[time | None], inicio: time | None) -> int:
    """Índice (base 0) em que a nova atividade entra sem ficar atrás de outra que começa depois."""

    inicio = _sem_fuso(inicio)
    if inicio is not None:
        for indice, existente in enumerate(horarios):
            if existente is not None and _sem_fuso(existente) > inicio:
                return indice
    return len(horarios)


def encaixe_cronologico(horarios: list[time | None], indice: int, inicio: time | None) -> bool:
    """Confere só os vizinhos com horário. Um dia já fora de ordem não trava a inclusão."""

    inicio = _sem_fuso(inicio)
    if inicio is None:
        return True
    antes = [_sem_fuso(item) for item in horarios[:indice] if item is not None]
    depois = [_sem_fuso(item) for item in horarios[indice:] if item is not None]
    return (not antes or antes[-1] <= inicio) and (not depois or inicio <= depois[0])


def ordem_apos_horario(
    paradas: list[tuple[int, time | None]],
    ordem: int,
    inicio: time | None,
) -> list[int]:
    """Nova sequência de ordens quando o horário tira a parada do lugar; vazia se ela fica onde está.

    `paradas` traz (ordem_no_dia, início) de todas as atividades do dia, antes da mudança.
    """

    atuais = [item[0] for item in sorted(paradas, key=lambda item: item[0])]
    outros = [item for item in sorted(paradas, key=lambda item: item[0]) if item[0] != ordem]
    horarios = [item[1] for item in outros]
    indice_atual = sum(1 for item in outros if item[0] < ordem)
    if inicio is None or encaixe_cronologico(horarios, indice_atual, inicio):
        return []
    sequencia = [item[0] for item in outros]
    sequencia.insert(posicao_cronologica(horarios, inicio), ordem)
    return [] if sequencia == atuais else sequencia


def _adicionar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    if not operacao.nome_da_parada or not operacao.cidade or not operacao.pais or operacao.ordem_no_dia is None:
        raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")
    _exigir_horario(dia, operacao.hora_de_inicio, operacao.hora_de_fim, None)
    # A parada entra na posição pedida; as que estavam nela ou depois descem uma.
    ordenadas = sorted(dia.paradas, key=lambda parada: parada.ordem_no_dia)
    indice = sum(1 for parada in ordenadas if parada.ordem_no_dia < operacao.ordem_no_dia)
    if not encaixe_cronologico([parada.hora_de_inicio for parada in ordenadas], indice, operacao.hora_de_inicio):
        raise ExecucaoRecusada(MENSAGEM_CRONOLOGIA, "cronologia")
    for parada in ordenadas[indice:]:
        parada.ordem_no_dia += 1
    dia.paradas.append(
        ParadaAlvo(
            # Plano composto: o id foi fixado no plano, para a execução criar a parada que uma operação
            # seguinte já referencia. Confirmação antiga (uma operação) não o traz.
            id=operacao.id_da_nova_parada or uuid.uuid4(),
            id_do_dia=dia.id,
            ordem_no_dia=operacao.ordem_no_dia,
            nome_da_parada=operacao.nome_da_parada,
            cidade=operacao.cidade,
            pais=operacao.pais,
            id_lugar=operacao.id_do_lugar,
            hora_de_inicio=operacao.hora_de_inicio,
            hora_de_fim=operacao.hora_de_fim,
        )
    )
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _paradas_do_mesmo_hotel(dias: list[DiaAlvo], alvo: ParadaAlvo) -> list[ParadaAlvo]:
    """Outras paradas de hospedagem do MESMO hotel que formam, com `alvo`, uma sequência contígua de hospedagens."""

    todas = [
        parada
        for dia in sorted(dias, key=lambda item: item.numero_do_dia)
        for parada in sorted(dia.paradas, key=lambda item: item.ordem_no_dia)
        if parada.tipo_da_parada == "hospedagem"
    ]
    if not any(parada is alvo for parada in todas):
        return []
    posicao = next(i for i, parada in enumerate(todas) if parada is alvo)
    inicio = posicao
    while inicio > 0 and cabe_na_faixa(todas[inicio : posicao + 1], todas[inicio - 1], todas[inicio]):
        inicio -= 1
    fim = posicao
    while fim + 1 < len(todas) and cabe_na_faixa(todas[inicio : fim + 1], todas[fim + 1], todas[fim]):
        fim += 1
    return [parada for parada in todas[inicio : fim + 1] if parada is not alvo]


def _trocar_hotel(parada: ParadaAlvo, operacao: OperacaoPlanejada) -> None:
    parada.nome_da_parada = operacao.nome_novo
    parada.cidade = operacao.cidade
    parada.pais = operacao.pais
    parada.id_lugar = operacao.id_do_lugar
    parada.tipo_da_parada = "hospedagem"
    # O conteúdo descrevia o hotel antigo: nada dele vale para o novo.
    parada.atividade_principal = None
    parada.descricao = None
    parada.destaques = None
    parada.dicas = None
    parada.comentario = None
    parada.origem_da_hospedagem = "informada"


def _definir_hospedagem(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    """Troca o lugar da hospedagem da cidade (marca `informada`) ou cria a parada no dia pedido, sem hora inventada."""

    dia = _exigir_dia(dias, operacao.id_do_dia)
    if not operacao.nome_novo or not operacao.cidade or not operacao.pais:
        raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")
    if operacao.id_da_parada is not None:
        parada = _exigir_parada(dia, operacao.id_da_parada)
        # ME4: o mesmo hotel repetido em dias seguidos (roteiro antigo) é UM hotel: a troca vale para todas as paradas dele
        # no período contíguo, senão o hotel antigo reaparece nos outros dias. Hotel diferente no meio quebra o período.
        repetidas = _paradas_do_mesmo_hotel(dias, parada)
        dias_afetados = [dia.id]
        for outra in repetidas:
            _trocar_hotel(outra, operacao)
            dia_da_outra = next(d.id for d in dias if any(p is outra for p in d.paradas))
            if dia_da_outra not in dias_afetados:
                dias_afetados.append(dia_da_outra)
        _trocar_hotel(parada, operacao)
        return EfeitoDaAlteracao(dias, dias_afetados, True)
    # Sem hospedagem na cidade: cria no fim do dia, sem horário (o horário de check-in não é inventado).
    ordenadas = sorted(dia.paradas, key=lambda item: item.ordem_no_dia)
    proxima = (ordenadas[-1].ordem_no_dia if ordenadas else 0) + 1
    dia.paradas.append(
        ParadaAlvo(
            id=operacao.id_da_nova_parada or uuid.uuid4(),
            id_do_dia=dia.id,
            ordem_no_dia=proxima,
            nome_da_parada=operacao.nome_novo,
            cidade=operacao.cidade,
            pais=operacao.pais,
            id_lugar=operacao.id_do_lugar,
            hora_de_inicio=None,
            hora_de_fim=None,
            tipo_da_parada="hospedagem",
            origem_da_hospedagem="informada",
        )
    )
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _remover(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    _exigir_parada(dia, operacao.id_da_parada)
    dia.paradas = [parada for parada in dia.paradas if parada.id != operacao.id_da_parada]
    _compactar(dia)
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _substituir(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(dia, operacao.id_da_parada)
    if not operacao.nome_novo or not operacao.cidade or not operacao.pais:
        raise ExecucaoRecusada(MENSAGEM_INVALIDA, "invalida")
    parada.nome_da_parada = operacao.nome_novo
    parada.cidade = operacao.cidade
    parada.pais = operacao.pais
    parada.id_lugar = operacao.id_do_lugar
    # O tipo da parada original é **herdado**: trocar um hotel por outro hotel continua exigindo que o
    # Google o classifique como hospedagem (sem tipo, a identificação seguiria só pelo nome). Se a pessoa
    # trocou por outro tipo de lugar, o Google não confirma com o tipo herdado: a execução limpa o tipo e
    # tenta uma vez pela regra de parada sem tipo (`ExecucaoDeAlteracao._reidentificar_substituidas`, M6);
    # sem confirmação fica "Local não confirmado" (nunca marcador por semelhança). Chegada, deslocamento
    # e livre nunca têm lugar.
    if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
        if operacao.id_do_lugar is not None:
            # Troca de uma parada livre/chegada/deslocamento por um lugar verificado: o lugar fica (o `place_id`
            # não se perde) e a parada deixa de ter "tipo sem lugar".
            parada.tipo_da_parada = None
        else:
            parada.id_lugar = None
    # O conteúdo descrevia o local antigo (restaurante, museu...). Mantê-lo mostraria a descrição de um
    # lugar no card de outro. A operação confirmada não traz conteúdo novo, então volta ao legado:
    # sem texto detalhado e sem o comentário anterior (F15).
    parada.atividade_principal = None
    parada.descricao = None
    parada.destaques = None
    parada.dicas = None
    parada.comentario = None
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _horarios(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(dia, operacao.id_da_parada)
    _exigir_horario(dia, operacao.hora_de_inicio, operacao.hora_de_fim, parada.id)
    parada.hora_de_inicio = operacao.hora_de_inicio
    parada.hora_de_fim = operacao.hora_de_fim
    if not operacao.nova_ordem:
        return EfeitoDaAlteracao(dias, [dia.id], False)
    # O horário tirou a parada da ordem: ela é reposicionada na mesma operação.
    _renumerar(dia, list(operacao.nova_ordem))
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _reorganizar(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    dia = _exigir_dia(dias, operacao.id_do_dia)
    por_ordem = {parada.ordem_no_dia: parada for parada in dia.paradas}
    pedida = list(operacao.nova_ordem)
    if len(pedida) != len(por_ordem) or sorted(pedida) != sorted(por_ordem):
        raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem")
    _renumerar(dia, pedida)
    return EfeitoDaAlteracao(dias, [dia.id], True)


def _renumerar(dia: DiaAlvo, pedida: list[int]) -> None:
    por_ordem = {parada.ordem_no_dia: parada for parada in dia.paradas}
    if len(pedida) != len(por_ordem) or sorted(pedida) != sorted(por_ordem):
        raise ExecucaoRecusada(MENSAGEM_ORDEM, "ordem")
    sequencia = [por_ordem[numero] for numero in pedida]
    if not ordem_cronologica([parada.hora_de_inicio for parada in sequencia]):
        raise ExecucaoRecusada(MENSAGEM_CRONOLOGIA, "cronologia")
    for indice, parada in enumerate(sequencia, start=1):
        parada.ordem_no_dia = indice


def _transferir(operacao: OperacaoPlanejada, dias: list[DiaAlvo]) -> EfeitoDaAlteracao:
    origem = _exigir_dia(dias, operacao.id_do_dia)
    parada = _exigir_parada(origem, operacao.id_da_parada)
    destino = next(
        (dia for dia in dias if dia.numero_do_dia == operacao.numero_do_dia_destino),
        None,
    )
    if destino is None or destino.id == origem.id or operacao.ordem_no_dia_destino is None:
        raise ExecucaoRecusada(MENSAGEM_DIA, "dia")
    _exigir_horario(destino, parada.hora_de_inicio, parada.hora_de_fim, None)
    # Entra na posição pedida (a do horário); as que estavam nela ou depois descem uma.
    ordenadas = sorted(destino.paradas, key=lambda item: item.ordem_no_dia)
    indice = sum(1 for item in ordenadas if item.ordem_no_dia < operacao.ordem_no_dia_destino)
    if not encaixe_cronologico([item.hora_de_inicio for item in ordenadas], indice, parada.hora_de_inicio):
        raise ExecucaoRecusada(MENSAGEM_CRONOLOGIA, "cronologia")
    for item in ordenadas[indice:]:
        item.ordem_no_dia += 1
    origem.paradas = [item for item in origem.paradas if item.id != parada.id]
    parada.id_do_dia = destino.id
    parada.ordem_no_dia = operacao.ordem_no_dia_destino
    destino.paradas.append(parada)
    _compactar(origem)
    return EfeitoDaAlteracao(dias, [origem.id, destino.id], True)


def _exigir_dia(dias: list[DiaAlvo], identificador: uuid.UUID | None) -> DiaAlvo:
    dia = next((item for item in dias if item.id == identificador), None)
    if dia is None:
        raise ExecucaoRecusada(MENSAGEM_DIA, "dia")
    return dia


def _exigir_parada(dia: DiaAlvo, identificador: uuid.UUID | None) -> ParadaAlvo:
    parada = next((item for item in dia.paradas if item.id == identificador), None)
    if parada is None:
        raise ExecucaoRecusada(MENSAGEM_PARADA, "parada")
    return parada


def _exigir_horario(
    dia: DiaAlvo,
    inicio: time | None,
    fim: time | None,
    ignorar: uuid.UUID | None,
) -> None:
    if inicio is not None and fim is not None and fim <= inicio:
        raise ExecucaoRecusada(MENSAGEM_JANELA, "horario_invalido")
    if inicio is None or fim is None:
        return
    for parada in dia.paradas:
        if parada.id == ignorar or parada.hora_de_inicio is None or parada.hora_de_fim is None:
            continue
        if inicio < parada.hora_de_fim and parada.hora_de_inicio < fim:
            raise ExecucaoRecusada(MENSAGEM_HORARIO, "horario")


def _compactar(dia: DiaAlvo) -> None:
    ordenadas = sorted(dia.paradas, key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
    for indice, parada in enumerate(ordenadas, start=1):
        parada.ordem_no_dia = indice
    dia.paradas = ordenadas
