"""Conferência do candidato contra a viagem. Não grava e não chama modelo."""

import unicodedata
from datetime import time, timedelta

from app.ia.contexto import ContextoDaViagem
from app.ia.prompts.saida import DiaCandidato, ParadaCandidata, SaidaDeGeracao


class CandidatoRejeitado(Exception):
    """A proposta não pode ser gravada. O código é curto e o texto não leva o roteiro."""

    def __init__(self, codigo: str) -> None:
        self.codigo = codigo
        super().__init__("A proposta gerada não passou na validação.")


def validar_candidato(contexto: ContextoDaViagem, saida: SaidaDeGeracao) -> None:
    """Confere fidelidade ao pedido. Não altera o candidato e não publica."""

    if saida.informacoes_ausentes or not saida.candidato.dias:
        raise CandidatoRejeitado("resposta_incompleta")
    candidato = saida.candidato
    viagem = contexto.viagem
    if not any(dia.paradas for dia in candidato.dias):
        raise CandidatoRejeitado("resposta_incompleta")
    if (
        candidato.quantidade_de_dias != viagem.quantidade_de_dias
        or len(candidato.dias) != viagem.quantidade_de_dias
    ):
        raise CandidatoRejeitado("dias_divergentes")
    if candidato.quantidade_de_viajantes != viagem.quantidade_de_viajantes:
        raise CandidatoRejeitado("viajantes_divergentes")
    if candidato.moeda != viagem.moeda:
        raise CandidatoRejeitado("moeda_divergente")
    if candidato.faixa_de_orcamento != viagem.faixa_de_orcamento:
        raise CandidatoRejeitado("orcamento_divergente")
    termino = viagem.data_de_inicio + timedelta(days=viagem.quantidade_de_dias - 1)
    if candidato.data_de_inicio != viagem.data_de_inicio or candidato.data_de_termino != termino:
        raise CandidatoRejeitado("datas_divergentes")
    if candidato.data_de_termino != viagem.data_de_termino:
        raise CandidatoRejeitado("datas_divergentes")
    numeros = {dia.numero_do_dia for dia in candidato.dias}
    if numeros != set(range(1, viagem.quantidade_de_dias + 1)):
        raise CandidatoRejeitado("dias_divergentes")
    for dia in candidato.dias:
        esperada = viagem.data_de_inicio + timedelta(days=dia.numero_do_dia - 1)
        if dia.data_dia != esperada:
            raise CandidatoRejeitado("datas_divergentes")
        if _sobrepoe(dia):
            raise CandidatoRejeitado("horarios_sobrepostos")
    if not contexto.destinos:
        raise CandidatoRejeitado("destino_ausente")
    _conferir_destinos(contexto, candidato.dias)


def _sobrepoe(dia: DiaCandidato) -> bool:
    janelas = [
        parada
        for parada in dia.paradas
        if parada.hora_de_inicio is not None and parada.hora_de_fim is not None
    ]
    janelas.sort(key=lambda parada: (parada.hora_de_inicio or time.min, parada.ordem_no_dia))
    for anterior, seguinte in zip(janelas, janelas[1:]):
        inicio = seguinte.hora_de_inicio
        fim = anterior.hora_de_fim
        if inicio is not None and fim is not None and inicio < fim:
            return True
    return False


def _conferir_destinos(contexto: ContextoDaViagem, dias: list[DiaCandidato]) -> None:
    permitidas = _cidades_permitidas(contexto)
    vistas: set[str] = set()
    for dia in dias:
        for parada in dia.paradas:
            cidade = _normalizar(parada.cidade)
            if not any(_compativel(cidade, permitida) for permitida in permitidas):
                raise CandidatoRejeitado("destino_extra")
            vistas.add(cidade)
    for destino in contexto.destinos:
        nomes = {_normalizar(destino.nome_destino)}
        if destino.lugar is not None and destino.lugar.cidade:
            nomes.add(_normalizar(destino.lugar.cidade))
        if not any(_compativel(vista, nome) for vista in vistas for nome in nomes):
            raise CandidatoRejeitado("destino_ausente")


def _cidades_permitidas(contexto: ContextoDaViagem) -> set[str]:
    nomes = {_normalizar(contexto.viagem.local_de_partida)}
    partida = contexto.viagem.lugar_de_partida
    if partida is not None:
        if partida.cidade:
            nomes.add(_normalizar(partida.cidade))
        nomes.add(_normalizar(partida.nome_do_lugar))
    for destino in contexto.destinos:
        nomes.add(_normalizar(destino.nome_destino))
        if destino.lugar is not None and destino.lugar.cidade:
            nomes.add(_normalizar(destino.lugar.cidade))
    nomes.discard("")
    return nomes


def _compativel(esquerda: str, direita: str) -> bool:
    if not esquerda or not direita:
        return False
    if esquerda == direita:
        return True
    menor, maior = sorted((esquerda, direita), key=len)
    return len(menor) >= 4 and menor in maior


def _normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(letra for letra in decomposto if not unicodedata.combining(letra))
    return " ".join(sem_acento.casefold().split())


def lugar_da_parada(contexto: ContextoDaViagem, parada: ParadaCandidata):
    """Devolve o lugar desta viagem quando o nome, a cidade e o país coincidem uma vez."""

    achados = []
    for lugar in _lugares(contexto):
        if not _compativel(_normalizar(lugar.nome_do_lugar), _normalizar(parada.nome_da_parada)):
            continue
        if lugar.cidade and not _compativel(_normalizar(lugar.cidade), _normalizar(parada.cidade)):
            continue
        if lugar.pais and not _compativel(_normalizar(lugar.pais), _normalizar(parada.pais)):
            continue
        achados.append(lugar.id)
    if len(achados) == 1:
        return achados[0]
    return None


def _lugares(contexto: ContextoDaViagem):
    vistos = []
    partida = contexto.viagem.lugar_de_partida
    if partida is not None:
        vistos.append(partida)
    for destino in contexto.destinos:
        if destino.lugar is not None:
            vistos.append(destino.lugar)
    if contexto.proposta is not None:
        for dia in contexto.proposta.dias:
            for parada in dia.paradas:
                if parada.lugar is not None:
                    vistos.append(parada.lugar)
    unicos = []
    ids = set()
    for lugar in vistos:
        if lugar.id in ids:
            continue
        ids.add(lugar.id)
        unicos.append(lugar)
    return unicos
