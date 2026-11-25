"""Guardas de escopo e de troca: o plano só mexe no que a pessoa pediu.

Parte do plano composto (`app.ia.composto`); as funções foram movidas sem alteração de corpo.
"""

import re
from app.servicos.contexto_da_viagem import ContextoDaViagem, ParadaDoContexto
from app.ia.composto.linguagem import (
    _CLAUSULAS,
    _DIZ_QUE_FICA,
    _ESCOPO_AMPLO,
    _ORDINAL,
    _PERGUNTA_DE_ATIVIDADE,
    _PERGUNTA_DE_ESCOPO,
    _SO_ESTE_ESCOPO,
    _VERBO_DE_INCLUIR,
    _VERBO_DE_REMOVER,
    _VERBO_DE_TIRAR_OU_TROCAR,
    _VERBO_DE_TROCAR,
    _citada,
    _consente,
    _normal,
    _parada_do_item,
    _resposta,
    dias_citados,
)
from app.ia.composto.tipos import ItemDeOperacao, ResultadoDoPlano, _pergunta, _recusa


def guarda_de_troca(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    anteriores: tuple[str, ...] = (),
) -> ResultadoDoPlano | None:
    """Recusa remover/substituir uma parada que a pessoa não citou quando ela só pediu para incluir. None = segue.

    Cita a parada: o nome (palavra com peso), um ordinal ("a segunda", "parada 2"), ou a conversa imediatamente
    anterior (pergunta ou pedido em que a parada já foi nomeada) com um verbo de troca/remoção na mensagem atual.
    Não bloqueia: escopo amplo ("tira tudo do dia 2"), mensagem sem verbo de incluir, nem remoção que o número de verbos de tirar/trocar da
    mensagem comporta ("inclui X e tira o almoço" licencia uma retirada pelo tipo, sem o nome).
    """

    texto = _normal(mensagem)
    if not texto or not _VERBO_DE_INCLUIR.search(texto):
        return None
    # D2 (Tarefa 11): pedido de chegada/ritmo e instruções `ajustar_*` não desligam mais a guarda. Ela só olha
    # os itens `remover_atividade`/`substituir_lugar`; as retiradas das instruções são feitas pelo servidor, com
    # motivo, e não passam por aqui.
    if _ESCOPO_AMPLO.search(texto):
        return None
    verbos = len(_VERBO_DE_TIRAR_OU_TROCAR.findall(texto))
    contexto_anterior = _normal(" ".join(anteriores))
    ordinal = _ORDINAL.search(texto) is not None
    sem_citacao: list[tuple[int, ItemDeOperacao, ParadaDoContexto]] = []
    citadas = 0
    for posicao, item in enumerate(itens, start=1):
        if item.operacao not in ("remover_atividade", "substituir_lugar"):
            continue
        parada = _parada_do_item(contexto, item)
        if parada is None:
            continue  # o planejador recusa o alvo que não existe
        if _citada(parada.nome_da_parada, texto) or (ordinal and item.ordem_no_dia is not None):
            citadas += 1
        elif verbos and contexto_anterior and _citada(parada.nome_da_parada, contexto_anterior):
            citadas += 1  # a conversa anterior já nomeou a parada e a pessoa respondeu com verbo de troca/remoção
        else:
            sem_citacao.append((posicao, item, parada))
    folga = max(verbos - citadas, 0)
    if len(sem_citacao) <= folga:
        return None
    posicao, item, parada = sem_citacao[folga]
    nome = parada.nome_da_parada
    inclusao = next((i for i in itens if i.operacao in ("adicionar_parada", "substituir_lugar") and (i.nome_da_parada or i.nome_novo)), None)
    novo = (inclusao.nome_novo or inclusao.nome_da_parada) if inclusao is not None and inclusao.operacao == "adicionar_parada" else (item.nome_novo or None)
    novo_texto = novo or "o lugar novo"
    pergunta = f"Você quer trocar {nome} ou encaixar {novo_texto} antes ou depois dele?"
    plano = _pergunta(
        "troca_nao_pedida",
        pergunta,
        [f"Trocar {nome}", f"Encaixar {novo_texto} antes de {nome}", f"Encaixar {novo_texto} depois de {nome}"],
    )
    return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))


def _dias_do_escopo(contexto: ContextoDaViagem, mensagem: str | None, anteriores: tuple[str, ...]) -> set[int]:
    """Dias da mensagem + os que a pessoa autorizou ao responder a pergunta de escopo da guarda (A1).

    Se a última fala do assistente foi a pergunta da guarda, a resposta ("Incluir o dia 2", "pode", "sim") vale para
    os dias que a pergunta oferecia e para os que a pessoa já tinha citado. "Só o dia 1" volta ao escopo da mensagem.
    """

    citados = dias_citados(contexto, mensagem)
    if not anteriores or not _PERGUNTA_DE_ESCOPO.search(_normal(anteriores[-1])):
        return citados
    if _SO_ESTE_ESCOPO.search(_normal(mensagem)) and citados:
        return citados
    original = dias_citados(contexto, anteriores[-2]) if len(anteriores) >= 2 else set()
    if _resposta(mensagem) == "nao":
        # "não", "não quero mexer no dia 2", "deixa o dia 2": o dia citado numa negativa NÃO é autorizado; vale o
        # escopo que a pessoa tinha pedido antes.
        return original
    if not _consente(mensagem):
        return citados | original  # "hum", "talvez": neutro, não autoriza o dia da pergunta
    return citados | original | dias_citados(contexto, anteriores[-1])


def _diz_que_fica(texto: str, nome: str) -> bool:
    """A mensagem diz, na oração que cita ESTA atividade, que ela fica (e sem verbo de retirar na mesma oração).

    D-F2 por atividade: em "tira a torre e deixa o mosteiro" só o Mosteiro fica; a Torre segue licenciada.
    """

    for oracao in _CLAUSULAS.split(texto):
        if oracao and _citada(nome, oracao) and _DIZ_QUE_FICA.search(oracao) and not _VERBO_DE_REMOVER.search(oracao):
            return True
    return False


def _verbos_sem_atividade(contexto: ContextoDaViagem, texto: str, verbo: re.Pattern[str]) -> int:
    """Quantos verbos do padrão aparecem em orações que não citam nenhuma atividade da viagem."""

    nomes = [p.nome_da_parada for d in (contexto.proposta.dias if contexto.proposta else []) for p in d.paradas]
    total = 0
    for oracao in _CLAUSULAS.split(texto):
        if oracao and not any(_citada(nome, oracao) for nome in nomes):
            total += len(verbo.findall(oracao))
    return total


def _retirada_negada(texto: str, nome: str) -> bool:
    """O nome aparece como objeto de um verbo de retirar NEGADO e de nenhum verbo de retirar afirmado.

    "não tira o mosteiro, tira a torre" e "não tira o mosteiro tira a torre" (sem separador): cada verbo cobre o trecho
    até o próximo verbo; só a Torre é pedida. B12.
    """

    negada = afirmada = False
    for oracao in _CLAUSULAS.split(texto):
        verbos = list(_VERBO_DE_REMOVER.finditer(oracao))
        if not verbos:
            # Negação elíptica (B13): "tira a torre e não o mosteiro", "tira a torre, o mosteiro não": a oração cita o nome,
            # não tem verbo (herda o da anterior) e traz a negação.
            if _citada(nome, oracao) and re.search(r"\b(nao|nem|sem|nunca|jamais)\b", oracao):
                negada = True
            continue
        for indice, achado in enumerate(verbos):
            fim = verbos[indice + 1].start() if indice + 1 < len(verbos) else len(oracao)
            if not _citada(nome, oracao[achado.end() : fim]):
                continue
            if re.search(r"\b(nao|nem|sem|nunca|jamais)\b(?:\s+\w+){0,2}\s*$", oracao[: achado.start()]):
                negada = True
            else:
                afirmada = True
    return negada and not afirmada


def _nome_unico_na_viagem(contexto: ContextoDaViagem, nome: str) -> bool:
    """Só uma parada da viagem tem esse nome. "Jantar", "Almoço", "Hotel" se repetem: não identificam o dia."""

    if contexto.proposta is None:
        return False
    alvo = _normal(nome)
    return sum(1 for d in contexto.proposta.dias for p in d.paradas if _normal(p.nome_da_parada) == alvo) == 1


def _esta_nomeada(
    contexto: ContextoDaViagem, item: ItemDeOperacao, texto: str, citados: set[int] | None = None
) -> bool:
    """A atividade do item foi nomeada na mensagem de um jeito que dispensa citar o dia dela.

    R2-A2: nome que se repete em outros dias ("Jantar") não libera o dia: o dia citado restringe a atividade.
    """

    parada = _parada_do_item(contexto, item) if (item.nome_da_parada or item.ordem_no_dia is not None) else None
    if parada is None:
        return False
    if _diz_que_fica(texto, parada.nome_da_parada) or _retirada_negada(texto, parada.nome_da_parada):
        return False  # "mantém/não tira o Castelo": citar a atividade para dizer que ela fica não libera o dia dela
    if _ORDINAL.search(texto) is not None and item.ordem_no_dia is not None:
        return True
    if not (_citada(parada.nome_da_parada, texto) and _nome_unico_na_viagem(contexto, parada.nome_da_parada)):
        return False
    # R3-M1: "Jantar na Lapa" (nome único) não libera o dia dela quando a palavra citada ("jantar") também casa com
    # uma atividade de um dia citado: o dia citado restringe a atividade.
    for dia in contexto.proposta.dias if contexto.proposta is not None else []:
        if dia.numero_do_dia in (citados or set()) and any(_citada(p.nome_da_parada, texto) for p in dia.paradas):
            return False
    return True


def guarda_de_escopo(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    mensagem: str | None,
    anteriores: tuple[str, ...] = (),
) -> ResultadoDoPlano | None:
    """Pergunta quando o plano mexe em dia ou atividade que a pessoa não citou. None = segue.

    - Dia: se a mensagem cita dia(s) e o plano altera outro dia (ou leva atividade para outro), pergunta antes.
      O dia de origem de uma atividade NOMEADA não precisa ser citado ("passa a Torre para o dia 2"). Mensagem sem
      dia (resposta curta a uma pergunta, "tira o almoço") não restringe. `ajustar_ritmo` sem dia, com dia citado,
      valeria para todos os dias: pergunta.
    - Atividade: `remover_atividade`/`substituir_lugar` de parada que a mensagem não nomeia só passa se houver
      verbo de tirar (para remover) ou de trocar (para substituir) sobrando para ela; "muda o horário" não libera.
    - Escopo amplo ("tudo", "do zero") libera as duas. A resposta à pergunta da guarda autoriza o escopo oferecido.
    """

    texto = _normal(mensagem)
    if not texto or _ESCOPO_AMPLO.search(texto) or contexto.proposta is None:
        return None
    citados = _dias_do_escopo(contexto, mensagem, anteriores)
    if citados:
        citado = sorted(citados)[0]
        for posicao, item in enumerate(itens, start=1):
            if item.se_nao_couber is not None:
                continue  # a pessoa já escolheu o que fazer ("passar para o dia 2"): o consentimento está dado
            if item.operacao == "ajustar_ritmo" and item.numero_do_dia is None:
                plano = _pergunta(
                    "escopo_nao_pedido",
                    f"Você falou do dia {citado}, mas esse ajuste de ritmo valeria para todos os dias. Quer só o dia {citado} ou o roteiro inteiro?",
                    [f"Só o dia {citado}", "Todos os dias"],
                )
                return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
            fora = {d for d in (item.numero_do_dia, item.numero_do_dia_destino) if d is not None and d not in citados}
            if item.numero_do_dia in fora and item.operacao != "ajustar_chegada":
                origem_livre = _esta_nomeada(contexto, item, texto, citados) or (
                    item.operacao == "transferir_entre_dias" and item.numero_do_dia_destino in citados
                )
                if origem_livre:
                    fora.discard(item.numero_do_dia)
            if fora:
                dia = sorted(fora)[0]
                plano = _pergunta(
                    "escopo_nao_pedido",
                    f"Você falou do dia {citado}, mas isso também mexeria no dia {dia}. Quer que eu inclua o dia {dia} ou altero só o dia {citado}?",
                    [f"Só o dia {citado}", f"Incluir o dia {dia}"],
                )
                return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
    anterior = _normal(" ".join(anteriores))
    # R2-M1: "pode", "isso mesmo" à pergunta "Você não pediu para retirar X…" é o consentimento para X (não repete a pergunta).
    consentida = (
        _normal(anteriores[-1])
        if anteriores and _PERGUNTA_DE_ATIVIDADE.search(_normal(anteriores[-1])) and _consente(mensagem)
        else ""
    )
    ordinal = _ORDINAL.search(texto) is not None
    # Verbo "de tirar/trocar" que está numa oração que cita uma atividade da viagem pertence a ELA ("tira a torre e
    # deixa o mosteiro": o "tira" é da Torre); só o verbo sem atividade citada licencia uma retirada pelo tipo.
    sobra = {
        "remover_atividade": _verbos_sem_atividade(contexto, texto, _VERBO_DE_REMOVER),
        "substituir_lugar": _verbos_sem_atividade(contexto, texto, _VERBO_DE_TROCAR),
    }
    pendentes: list[tuple[int, ItemDeOperacao, ParadaDoContexto]] = []
    for posicao, item in enumerate(itens, start=1):
        if item.operacao not in sobra:
            continue
        parada = _parada_do_item(contexto, item)
        if parada is None:
            continue
        # D-F2: "nem pensar, o castelo fica" cita o Castelo para dizer que ele fica: a citação não licencia a retirada.
        diz_que_fica = _diz_que_fica(texto, parada.nome_da_parada) or _retirada_negada(texto, parada.nome_da_parada)
        if (_citada(parada.nome_da_parada, texto) or (ordinal and item.ordem_no_dia is not None)) and not diz_que_fica:
            continue
        if consentida and _citada(parada.nome_da_parada, consentida):
            continue
        if anterior and _citada(parada.nome_da_parada, anterior) and sobra[item.operacao]:
            sobra[item.operacao] -= 1
            continue
        pendentes.append((posicao, item, parada))
    for posicao, item, parada in pendentes:
        if sobra[item.operacao] > 0:
            sobra[item.operacao] -= 1  # um verbo licencia uma retirada pelo tipo ("tira o almoço")
            continue
        acao = "retirar" if item.operacao == "remover_atividade" else "trocar"
        plano = _pergunta(
            "escopo_nao_pedido",
            f"Você não pediu para {acao} {parada.nome_da_parada}. Quer que eu faça isso mesmo assim?",
            [f"Sim, {acao} {parada.nome_da_parada}", "Não, manter como está"],
        )
        return ResultadoDoPlano(_recusa(plano, posicao, len(itens)), posicao=posicao, total=len(itens))
    return None
