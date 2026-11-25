"""Viabilidade geográfica do pedido (Tarefa 11, D4). Determinística, sem chamada paga.

Recusa com `inviavel_geografico` quando o pedido põe uma atividade numa cidade que não é a do dia e que não faz
parte da viagem (nem destino, nem partida). Cidade que faz parte da viagem, mas não é a do dia, não é recusada
(poderia travar a pessoa num ciclo de perguntas): o plano segue com um AVISO claro de que o ViaGen não tem medida
de tempo ou distância entre cidades e não inventa uma. A recusa é curta e traz alternativas tiradas do contexto.
"""

from typing import Callable

from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.ia.composto import ItemDeOperacao, ResultadoDoPlano, _dia_ou_pergunta, _pergunta
from app.servicos.contexto_da_viagem import ContextoDaViagem, DiaDoContexto
from app.servicos.recomendacoes import Candidato
from app.ia.validacao import (
    LIMITE_DE_VIZINHANCA_EM_KM,
    _compativel,
    _normalizar,
    cidade_da_viagem,
    distancia_minima_km,
    graus_em_km,
    lugar_homonimo_distante,
    pontos_localizados,
)
from app.esquemas.alteracao import PlanoDeAlteracao


def _cidades_dos_destinos(contexto: ContextoDaViagem) -> list[str]:
    nomes: list[str] = []
    for destino in contexto.destinos:
        nome = destino.cidade or destino.nome_destino
        if nome and nome not in nomes:
            nomes.append(nome)
    return nomes


def _cidades_do_dia(dia: DiaDoContexto) -> list[str]:
    cidades: list[str] = []
    for parada in dia.paradas:
        if parada.tipo_da_parada in TIPOS_SEM_LUGAR or not parada.cidade:
            continue
        if not any(_compativel(_normalizar(parada.cidade), _normalizar(c)) for c in cidades):
            cidades.append(parada.cidade)
    return cidades


def _lista(itens: list[str]) -> str:
    if len(itens) <= 1:
        return "".join(itens)
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def _distancia_minima_km(contexto: ContextoDaViagem, dia: DiaDoContexto, candidato: Candidato | None) -> float | None:
    if candidato is None:
        return None
    return distancia_minima_km(contexto, candidato.latitude, candidato.longitude, dia)


def checar_viabilidade(
    contexto: ContextoDaViagem,
    itens: list[ItemDeOperacao],
    resolver: Callable[[str | None], Candidato | None],
) -> tuple[ResultadoDoPlano | None, list[str]]:
    """`(recusa, avisos)`. Sem recusa, os avisos entram no cartão.

    D12: candidato verificado (com coordenada) em município vizinho NÃO é inviável. Com a distância em linha reta às
    paradas localizadas (cálculo local, sem chamada paga): até 100 km é aceito com aviso (cidade, ~N km, tempo não
    medido); acima disso e fora dos destinos da viagem, `inviavel_geografico`. Sem coordenada vale a regra de
    cidade. Dia sem cidade conhecida não gera aviso de "outro lugar".
    """

    avisos: list[str] = []
    if contexto.proposta is None:
        return None, avisos
    for posicao, item in enumerate(itens, start=1):
        if item.operacao not in ("adicionar_parada", "substituir_lugar"):
            continue
        candidato = resolver(item.lugar_ref) if item.lugar_ref else None
        # D14: com candidato verificado, a cidade e a coordenada do Google prevalecem; a cidade que o modelo declarou
        # nunca completa a do candidato. Sem candidato, vale a cidade declarada (como antes).
        cidade = ((candidato.cidade if candidato is not None else item.cidade) or "").strip()
        lat = candidato.latitude if candidato is not None else None
        lon = candidato.longitude if candidato is not None else None
        if not cidade and candidato is None:
            continue
        dia = _dia_ou_pergunta(contexto, item.numero_do_dia)
        if isinstance(dia, PlanoDeAlteracao):
            continue  # dia inexistente: o planejador faz a pergunta certa
        do_dia = _cidades_do_dia(dia)
        pontos_do_dia = pontos_localizados(dia)
        km_dia = (
            min(graus_em_km(float(lat), float(lon), plat, plon) for plat, plon in pontos_do_dia)
            if lat is not None and lon is not None and pontos_do_dia
            else None
        )
        km_viagem = distancia_minima_km(contexto, lat, lon)  # todas as paradas localizadas da viagem
        nome = candidato.nome if candidato is not None else cidade
        rotulo = cidade or nome
        # R3-M2: homônimo distante (nome da cidade bate, país e coordenada não) não é da viagem.
        homonimo = candidato is not None and lugar_homonimo_distante(contexto, candidato.pais, lat, lon, candidato.sigla_do_pais)
        compativel_com_o_dia = (
            bool(cidade) and not homonimo and any(_compativel(_normalizar(cidade), _normalizar(c)) for c in do_dia)
        )
        if compativel_com_o_dia:
            if km_viagem is not None and km_viagem > LIMITE_DE_VIZINHANCA_EM_KM:
                # Homônimo ("Valencia", "Santa Cruz"): o nome bate, mas o lugar está longe de tudo o que o roteiro tem.
                aviso = (
                    f"{rotulo}: o lugar fica a ~{km_viagem:.0f} km em linha reta da parada mais próxima da viagem; "
                    "confira se é o lugar certo. O tempo de deslocamento não foi medido."
                )
                if aviso not in avisos:
                    avisos.append(aviso)
            continue
        onde = do_dia[0] if do_dia else None
        if candidato is not None and not cidade and km_viagem is None:
            # R3-M3: recusa curta com saída (sem pedir uma cidade que não poderia ser gravada como verificada):
            # o assistente oferece outro lugar ou cancelar, e a dica manda não repetir o mesmo lugar.
            plano = _pergunta(
                "cidade_nao_confirmada",
                f"Não consegui confirmar pelo mapa em que cidade fica {nome}, então não posso incluí-lo. "
                "Quer que eu procure outro lugar ou prefere cancelar?",
                ["Procurar outro lugar", "Cancelar"],
            )
            return ResultadoDoPlano(plano, posicao=posicao, total=len(itens)), avisos
        da_viagem = bool(cidade) and not homonimo and cidade_da_viagem(contexto, cidade)
        perto = km_viagem is not None and km_viagem <= LIMITE_DE_VIZINHANCA_EM_KM
        if not da_viagem and not perto:
            destinos = _cidades_dos_destinos(contexto)
            quando = f"e o dia {dia.numero_do_dia} é em {onde}" if onde else f"e o dia {dia.numero_do_dia} não tem esse lugar"
            distancia = f" (~{km_viagem:.0f} km em linha reta das paradas da viagem)" if km_viagem is not None else ""
            pergunta = (
                f"Não consigo incluir {rotulo}: ela não faz parte desta viagem"
                f"{' (destinos: ' + _lista(destinos) + ')' if destinos else ''}{distancia} {quando}. "
                "Posso sugerir algo na cidade do dia ou ajustar um dia dentro dos destinos. O que prefere?"
            )
            alternativas = [f"Sugerir algo em {onde or destinos[0]}"] if (onde or destinos) else []
            alternativas.append("Ajustar outro dia dentro dos destinos")
            plano = _pergunta("inviavel_geografico", pergunta, alternativas)
            return ResultadoDoPlano(plano, posicao=posicao, total=len(itens)), avisos
        # R2-M3: o aviso diz exatamente o que foi medido (paradas do dia ou, sem elas, da viagem).
        if km_dia is not None:
            aviso = f"{rotulo}: ~{km_dia:.0f} km em linha reta das paradas do dia; o tempo de deslocamento não foi medido."
        elif km_viagem is not None:
            aviso = f"{rotulo}: ~{km_viagem:.0f} km em linha reta das paradas da viagem; o tempo de deslocamento não foi medido."
        elif onde:
            aviso = f"{rotulo} faz parte da viagem, mas o dia {dia.numero_do_dia} é em {onde}. O ViaGen não calcula o tempo de deslocamento entre cidades: confira se cabe."
        else:
            continue  # dia sem cidade conhecida e sem distância: nada a dizer
        if aviso not in avisos:
            avisos.append(aviso)
    return None, avisos
