"""Disponibilidade das ações de deslocamento de um dia: função única, sem rede (Tarefa 11, D5'/D9).

O GET de disponibilidade e os POSTs de "calcular deslocamentos" e "propor ordem do dia" usam `avaliar_dia`.
Ela só lê o que já está gravado (parada e lugar com coordenada). Não chama o Google e não identifica lugar.

Cada parada cai em um destes estados:

- `localizada`: lugar gravado com latitude e longitude válidas;
- `transparente`: chegada, livre, deslocamento (`TIPOS_SEM_LUGAR`): não tem lugar por natureza, nunca bloqueia,
  não é ponto e NÃO quebra trechos nem segmentos (M06). O trecho é medido entre as paradas localizáveis vizinhas,
  ignorando-a; na otimização ela fica fixa na posição (âncora de horário);
- `sem_estabelecimento`: atividade genérica de parada antiga sem tipo ("Almoço"): não bloqueia, não é ponto e,
  como hoje, quebra a sequência;
- `a_identificar`: exige estabelecimento, sem local gravado, e a identificação ainda não falhou. É
  *potencialmente localizável*: o POST tenta identificá-la no clique (comportamento que já existia, D9);
- `sem_local`: exige estabelecimento e a identificação já falhou (registro em memória do processo, sem
  migration). Bloqueia como sempre.

Parada antiga com `tipo_da_parada` nulo segue a regra legada de `dispensa_lugar` (exige local, salvo atividade
genérica por nome).
"""

import time as relogio
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Sequence

from app.esquemas.deslocamento import (
    DisponibilidadeDoDia,
    ParadaAIdentificar,
    ParadaSemLocalizacao,
)
from app.esquemas.parada import TIPOS_SEM_LUGAR
from app.mapas.identificacao import dispensa_lugar, mensagem_de_paradas_sem_lugar
from app.mapas.ordem import Atividade, horarios_se_cruzam
from app.modelos.lugar import Lugar
from app.modelos.parada import Parada

PARADAS_NO_MAXIMO_DO_CALCULO = 27
PONTOS_NO_MAXIMO_DE_UM_SEGMENTO = 25

Estado = Literal["localizada", "transparente", "sem_estabelecimento", "a_identificar", "sem_local"]

# Identificação que já falhou: guardada só em memória do processo (não há coluna para isso e migration está
# fora do escopo). Some ao reiniciar: a parada volta a "a identificar" e uma nova tentativa a registra de novo.
_VALIDADE_DA_FALHA_EM_SEGUNDOS = 6 * 60 * 60
_falhas: dict[uuid.UUID, float] = {}


LIMITE_DE_FALHAS_GUARDADAS = 5000  # D13: o dicionário em memória não cresce sem limite


def registrar_falha_de_identificacao(ids: Sequence[uuid.UUID]) -> None:
    """Registra falha DEFINITIVA de identificação (resposta válida sem resultado compatível).

    Erro de serviço do Google (cota, timeout, 5xx, prazo) não entra aqui: quem chama exclui
    `IdentificacaoDeParada.nao_consultadas` (A5). Premissa conhecida (D13): um único processo; com vários
    processos cada um tem a sua memória e persistir exigiria migration.
    """

    agora = relogio.monotonic()
    for identificador in ids:
        _falhas.pop(identificador, None)
        _falhas[identificador] = agora
    while len(_falhas) > LIMITE_DE_FALHAS_GUARDADAS:
        _falhas.pop(next(iter(_falhas)))


def limpar_falha_de_identificacao(ids: Sequence[uuid.UUID]) -> None:
    for identificador in ids:
        _falhas.pop(identificador, None)


def identificacao_ja_falhou(identificador: uuid.UUID) -> bool:
    momento = _falhas.get(identificador)
    if momento is None:
        return False
    if relogio.monotonic() - momento > _VALIDADE_DA_FALHA_EM_SEGUNDOS:
        _falhas.pop(identificador, None)
        return False
    return True


def esquecer_falhas() -> None:
    """Só para testes."""

    _falhas.clear()


def _coordenada_valida(latitude: Decimal | None, longitude: Decimal | None) -> bool:
    return (
        latitude is not None
        and longitude is not None
        and -90 <= latitude <= 90
        and -180 <= longitude <= 180
    )


def estado_da_parada(parada: Parada, lugares: dict[uuid.UUID, Lugar]) -> Estado:
    if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
        return "transparente"
    lugar = lugares.get(parada.id_lugar) if parada.id_lugar is not None else None
    if lugar is not None and _coordenada_valida(lugar.latitude, lugar.longitude):
        if not _sem_estabelecimento(parada):
            return "localizada"
    if _sem_estabelecimento(parada):
        return "sem_estabelecimento"
    if identificacao_ja_falhou(parada.id):
        return "sem_local"
    return "a_identificar"


def _sem_estabelecimento(parada: Parada) -> bool:
    # Chegada, livre e deslocamento nunca são ponto, mesmo com `id_lugar` herdado de dados antigos
    # (a identificação os ignora: `TIPOS_SEM_LUGAR`). Parada genérica antiga sem tipo e sem lugar também.
    if parada.tipo_da_parada is not None:
        return dispensa_lugar(parada.tipo_da_parada, parada.nome_da_parada)
    return parada.id_lugar is None and dispensa_lugar(None, parada.nome_da_parada)


def estado_com_ponto(parada: Parada, tem_ponto: bool) -> Estado:
    """Estado da parada DEPOIS da identificação (M4): a mesma regra do GET, com o ponto já resolvido.

    O GET e o POST da otimização usam as mesmas categorias: transparente, sem_estabelecimento (genérica antiga
    sem lugar), localizada, e `sem_local` para a que exige lugar e não o obteve.
    """

    if parada.tipo_da_parada in TIPOS_SEM_LUGAR:
        return "transparente"
    if tem_ponto:
        return "localizada"
    if _sem_estabelecimento(parada):
        return "sem_estabelecimento"
    return "sem_local"


def _potencial(estado: Estado) -> bool:
    return estado in ("localizada", "a_identificar")


def segmentos(estados: Sequence[Estado]) -> list[list[int]]:
    """Blocos de paradas potencialmente localizáveis, com 2 ou mais. Índices na ordem do dia.

    Parada transparente (chegada, livre, deslocamento): o bloco continua por cima dela (os índices do bloco podem não ser
    contíguos). Parada sem local (ou a identificar que falhou) quebra o bloco.
    """

    blocos: list[list[int]] = []
    atual: list[int] = []
    for indice, estado in enumerate(estados):
        if estado == "transparente":
            continue
        if _potencial(estado):
            atual.append(indice)
            continue
        if len(atual) >= 2:
            blocos.append(atual)
        atual = []
    if len(atual) >= 2:
        blocos.append(atual)
    return blocos


def _lista_de_nomes(itens: Sequence[str]) -> str:
    unicos = list(dict.fromkeys(item for item in itens if item))
    if len(unicos) <= 1:
        return "".join(unicos)
    return ", ".join(unicos[:-1]) + " e " + unicos[-1]


@dataclass
class ResultadoDaDisponibilidade:
    """`DisponibilidadeDoDia` e o estado de cada parada (o serviço usa para identificar e segmentar)."""

    disponibilidade: DisponibilidadeDoDia
    estados: list[Estado]
    a_identificar: list[Parada]
    sem_local: list[Parada]
    # Paradas sem local que a pessoa esperaria ver na rota (nome para a mensagem): não inclui chegada/livre/deslocamento.
    nao_localizadas: list[str]


def avaliar_dia(
    id_do_dia: uuid.UUID,
    numero_do_dia: int,
    paradas: Sequence[Parada],
    lugares: dict[uuid.UUID, Lugar],
    trechos_extras: int = 0,
) -> ResultadoDaDisponibilidade:
    paradas = sorted(paradas, key=lambda parada: (parada.ordem_no_dia, str(parada.id)))
    estados = [estado_da_parada(parada, lugares) for parada in paradas]
    a_identificar = [p for p, e in zip(paradas, estados, strict=True) if e == "a_identificar"]
    sem_local = [p for p, e in zip(paradas, estados, strict=True) if e == "sem_local"]

    blocos = segmentos(estados)
    pares = sum(len(bloco) - 1 for bloco in blocos)

    # D10: com hospedagem/aeroporto fechando o dia, uma atividade localizável já tem o que medir (ida e retorno).
    so_extras = trechos_extras > 0 and any(_potencial(estado) for estado in estados)
    codigo_calcular: str | None = None
    if len(paradas) < 2 and not so_extras:
        codigo_calcular = "dia_com_menos_de_duas_paradas"
    elif len(paradas) > PARADAS_NO_MAXIMO_DO_CALCULO:
        codigo_calcular = "mais_paradas_que_o_limite"
    elif pares == 0 and not so_extras:
        codigo_calcular = "sem_trecho_localizavel"

    codigo_propor: str | None = None
    atividades = [Atividade(parada.hora_de_inicio, parada.hora_de_fim) for parada in paradas]
    if len(paradas) < 2:
        codigo_propor = "dia_com_menos_de_duas_paradas"
    elif horarios_se_cruzam(atividades):
        codigo_propor = "horarios_se_cruzam"
    elif not blocos:
        codigo_propor = "sem_segmento_localizavel"
    elif any(len(bloco) > PONTOS_NO_MAXIMO_DE_UM_SEGMENTO for bloco in blocos):
        codigo_propor = "mais_paradas_que_o_limite"

    parcial = bool(a_identificar or sem_local)
    nomes_sem_local = [p.nome_da_parada for p in sem_local]
    nomes_a_identificar = [p.nome_da_parada for p in a_identificar]
    # G1: dia que só tem ida/retorno a medir pode calcular: a frase de "duas paradas" (da otimização) não se aplica.
    propor_para_o_motivo = None if (so_extras and codigo_calcular is None and codigo_propor == "dia_com_menos_de_duas_paradas") else codigo_propor
    motivo = _motivo(codigo_calcular, propor_para_o_motivo, nomes_sem_local, nomes_a_identificar)
    pode_calcular = codigo_calcular is None
    pode_propor = codigo_propor is None
    disponibilidade = DisponibilidadeDoDia(
        id_do_dia=id_do_dia,
        numero_do_dia=numero_do_dia,
        pode_calcular=pode_calcular,
        pode_propor=pode_propor,
        parcial=parcial and (pode_calcular or pode_propor),
        codigo_calcular=codigo_calcular,
        codigo_propor=codigo_propor,
        motivo=motivo,
        trechos_possiveis=pares if codigo_calcular is None else 0,
        segmentos_otimizaveis=len(blocos) if codigo_propor is None else 0,
        paradas_a_identificar=[
            ParadaAIdentificar(id=p.id, nome=p.nome_da_parada, ordem_no_dia=p.ordem_no_dia) for p in a_identificar
        ],
        paradas_sem_localizacao=[
            ParadaSemLocalizacao(id=p.id, nome=p.nome_da_parada, ordem_no_dia=p.ordem_no_dia) for p in sem_local
        ],
    )
    nao_localizadas = [
        p.nome_da_parada
        for p, e in zip(paradas, estados, strict=True)
        if e != "localizada" and p.tipo_da_parada not in TIPOS_SEM_LUGAR
    ]
    return ResultadoDaDisponibilidade(disponibilidade, estados, a_identificar, sem_local, nao_localizadas)


_FRASES_DO_CODIGO = {
    "dia_com_menos_de_duas_paradas": "O dia precisa de pelo menos duas paradas.",
    "mais_paradas_que_o_limite": "O dia tem mais paradas do que o cálculo de rotas aceita.",
    "horarios_se_cruzam": "Os horários definidos não cabem numa sequência.",
}
_SEM_LOCAL_CALCULAR = "Para calcular os deslocamentos são necessárias ao menos duas paradas com local confirmado."
_SEM_LOCAL_PROPOR = "Para propor a ordem do dia são necessárias ao menos duas paradas com local confirmado."
_SEM_LOCAL_AMBAS = (
    "São necessárias ao menos duas paradas com local confirmado para calcular os deslocamentos e propor a ordem do dia."
)
_LOCALIZACAO = ("sem_trecho_localizavel", "sem_segmento_localizavel")


def _motivo(
    codigo_calcular: str | None,
    codigo_propor: str | None,
    sem_local: list[str],
    a_identificar: list[str],
) -> str | None:
    """Frase legível para o cliente. Sempre existe quando alguma ação está indisponível (M06)."""

    partes: list[str] = []
    if sem_local:
        partes.append(f"Falta confirmar o local de: {_lista_de_nomes(sem_local)}.")
    if a_identificar:
        partes.append(
            f"Vamos localizar {_lista_de_nomes(a_identificar)} ao executar a ação; "
            "o resultado pode ficar parcial se algum local não for encontrado."
        )
    if codigo_calcular in _LOCALIZACAO and codigo_propor in _LOCALIZACAO:
        partes.append(_SEM_LOCAL_AMBAS)
    else:
        frases: list[str] = []
        if codigo_calcular is not None:
            frases.append(_SEM_LOCAL_CALCULAR if codigo_calcular in _LOCALIZACAO else _FRASES_DO_CODIGO[codigo_calcular])
        if codigo_propor is not None:
            frases.append(_SEM_LOCAL_PROPOR if codigo_propor in _LOCALIZACAO else _FRASES_DO_CODIGO[codigo_propor])
        partes.extend(dict.fromkeys(frases))
    return " ".join(partes) or None


def mensagem_da_recusa(acao: Literal["calcular", "propor"], resultado: ResultadoDaDisponibilidade) -> str:
    """Mensagem do 422 `acao_indisponivel`. A frase do código quando houver; senão o que falta confirmar."""

    disponibilidade = resultado.disponibilidade
    codigo = disponibilidade.codigo_calcular if acao == "calcular" else disponibilidade.codigo_propor
    frase = _FRASES_DO_CODIGO.get(codigo or "")
    if codigo == "mais_paradas_que_o_limite" and acao == "calcular":
        frase = "O dia excede o limite de 27 paradas do cálculo."
    if frase:
        return frase
    if codigo in ("sem_trecho_localizavel", "sem_segmento_localizavel"):
        return mensagem_de_paradas_sem_lugar(resultado.nao_localizadas)
    faltam = [p.nome for p in disponibilidade.paradas_sem_localizacao]
    verbo = "calcular os deslocamentos" if acao == "calcular" else "propor a ordem do dia"
    if faltam:
        return f"Para {verbo}, falta confirmar o local de: {_lista_de_nomes(faltam)}."
    return f"Não há paradas consecutivas com local confirmado para {verbo}."
