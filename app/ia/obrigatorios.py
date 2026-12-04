"""Pontos obrigatórios da geração (T18, BE-A2): refs, ligação ao lugar do ponto e garantia pós-IA.

Obrigatório = ponto que a pessoa selecionou em "Pontos turísticos" (`pontos_destino`, com `id_google`). Texto livre
(`atracoes`, `observacoes`) é preferência, sem garantia (decisão B5 da responsável).

A garantia é **determinística** e roda depois da IA: nenhum ponto obrigatório é omitido nem substituído.
1. janela livre no dia do destino → o ponto entra;
2. senão, uma SUGESTÃO do ViaGen cede a janela (nunca refeição, hospedagem, chegada, outro obrigatório) e a retirada é informada;
3. senão, o ponto NÃO é gravado: conflito `sem_janela` com alternativas e a geração termina bloqueada (a pessoa decide).
O obrigatório nunca sobrepõe outra parada e nunca fica sem horário.
Dia fechado (`horario_funcionamento`) só é detectado quando o Google informou o horário daquele lugar.
"""

from dataclasses import dataclass, field
from datetime import date, time, timedelta

from app.esquemas.pendencia import AlternativaDeConflito, Ajuste, Conflito
from app.ia.prompts.saida import DiaCandidato, ParadaCandidata, SaidaDeGeracao
from app.mapas.identificacao import compativel
from app.mapas.texto import normalizar
from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.servicos.pendencias import PontoObrigatorio

_MARCADOR = "Estimativa de planejamento"
_INICIO_DO_DIA = time(8, 0)
_FIM_DO_DIA = time(22, 0)
_DURACAO_PREFERIDA = timedelta(minutes=90)
_DURACAO_MINIMA = timedelta(minutes=60)
_DIAS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
_TIPOS_QUE_CEDEM = frozenset({"atracao"})


@dataclass
class ResultadoDaGarantia:
    saida: SaidaDeGeracao
    ajustes: list[Ajuste] = field(default_factory=list)
    conflitos: list[Conflito] = field(default_factory=list)
    sem_janela: list[PontoObrigatorio] = field(default_factory=list)
    incluidos: dict[str, tuple[int, str]] = field(default_factory=dict)  # ref -> (dia, nome normalizado)
    avisos: list[str] = field(default_factory=list)


def pontos_do_contexto(contexto: ContextoDaViagem) -> list[PontoObrigatorio]:
    """Mesma numeração `p1…` de `servicos/pendencias.pontos_obrigatorios` (destino por ordem, depois ponto por ordem)."""

    itens: list[PontoObrigatorio] = []
    contador = 0
    for destino in sorted(contexto.destinos, key=lambda d: (d.ordem_do_destino, str(d.id))):
        for ponto in sorted(destino.pontos, key=lambda p: p.ordem):
            contador += 1
            itens.append(
                PontoObrigatorio(
                    ref=f"p{contador}",
                    nome=ponto.nome,
                    id_google=ponto.place_id,
                    id_do_destino=destino.id,
                    cidade=ponto.cidade or destino.cidade or destino.nome_destino,
                    pais=ponto.pais or destino.pais,
                    latitude=ponto.lugar.latitude if ponto.lugar is not None else None,
                    longitude=ponto.lugar.longitude if ponto.lugar is not None else None,
                )
            )
    return itens


OPCAO_REMOVER_OBRIGATORIO = "Remover mesmo assim"
OPCAO_MANTER_OBRIGATORIO = "Manter como está"
CODIGO_PONTO_OBRIGATORIO = "ponto_obrigatorio"
_OPERACOES_QUE_TIRAM = frozenset({"remover_atividade", "substituir_lugar"})


def nomes_das_obrigatorias_atingidas(contexto: ContextoDaViagem, operacoes) -> list[str]:
    """Nomes dos pontos escolhidos pela pessoa que o plano removeria ou trocaria (T18, B3-ii). Remover uma duplicata (outra
    parada com o mesmo lugar continua no roteiro) não conta. Só leitura do contexto."""

    if contexto.proposta is None:
        return []
    ids_de_lugar = {p.lugar.id for d in contexto.destinos for p in d.pontos if p.lugar is not None}
    nomes_de_ponto = {normalizar(p.nome) for d in contexto.destinos for p in d.pontos}
    paradas = [(parada, dia) for dia in contexto.proposta.dias for parada in dia.paradas]

    def e_obrigatoria(parada) -> bool:
        if parada.tipo_da_parada in ("chegada", "deslocamento", "livre"):
            return False
        if parada.lugar is not None:
            return parada.lugar.id in ids_de_lugar
        return parada.tipo_da_parada in (None, "atracao") and normalizar(parada.nome_da_parada) in nomes_de_ponto

    alvos = {
        getattr(operacao, "id_da_parada", None)
        for operacao in operacoes
        if getattr(operacao, "tipo", None) in _OPERACOES_QUE_TIRAM
    }
    alvos.discard(None)
    nomes: list[str] = []
    for parada, _dia in paradas:
        if parada.id not in alvos or not e_obrigatoria(parada):
            continue
        duplicata = any(
            outra.id not in alvos
            and e_obrigatoria(outra)
            and parada.lugar is not None
            and outra.lugar is not None
            and outra.lugar.id == parada.lugar.id
            for outra, _d in paradas
        )
        if not duplicata:
            nomes.append(parada.nome_da_parada)
    return nomes


def bloco_do_prompt(obrigatorios: list[PontoObrigatorio]) -> list[dict[str, str]]:
    return [{"ref": p.ref, "nome": p.nome, "cidade": p.cidade or ""} for p in obrigatorios]


def fechado_no_dia(horarios: list[str] | None, dia: date) -> bool:
    """O Google informa "<dia da semana>: Fechado" para aquele dia da semana? Só a data civil do destino importa (sem fuso)."""

    if not horarios:
        return False
    nome = _DIAS[dia.weekday()]
    for linha in horarios:
        texto = linha.strip().lower()
        if texto.startswith(nome) and ("fechado" in texto or "closed" in texto):
            return True
    return False


def aplicar_refs_de_pontos(saida: SaidaDeGeracao, obrigatorios: list[PontoObrigatorio], ancoras=None) -> SaidaDeGeracao:
    """`ref_do_ponto` válido: nome e cidade passam a ser os do ponto (a identificação é pelo ponto, não pelo texto da IA).

    O tipo só é forçado a `atracao` quando a IA o deixou fora de um estabelecimento (nulo, livre, chegada, deslocamento);
    ponto que a pessoa selecionou e a IA tratou como restaurante/hospedagem mantém o tipo da IA (C3)."""

    por_ref = {p.ref: p for p in obrigatorios}
    dias = []
    mudou = False
    # 5-2: parada com o NOME EXATO do ponto tem prioridade: outra parada que escreveu a mesma ref perde a ref.
    exatas = {
        ponto.ref
        for d in saida.candidato.dias
        for p in d.paradas
        for ponto in obrigatorios
        if normalizar(p.nome_da_parada) == normalizar(ponto.nome) and (p.ref_do_ponto or "").strip().lower() in ("", ponto.ref)
    }
    if exatas:
        dias_novos = [
            d.model_copy(update={"paradas": [
                p.model_copy(update={"ref_do_ponto": None})
                if (p.ref_do_ponto or "").strip().lower() in exatas and normalizar(p.nome_da_parada) != normalizar(por_ref[(p.ref_do_ponto or "").strip().lower()].nome)
                else p
                for p in d.paradas
            ]})
            for d in saida.candidato.dias
        ]
        saida = saida.model_copy(update={"candidato": saida.candidato.model_copy(update={"dias": dias_novos})})
    # 5-1: só contam como "já ligados" os pontos cuja ref SOBREVIVE à coerência (uma ref espúria da IA, descartada adiante,
    # não pode impedir o reconhecimento da parada verdadeira do ponto).
    ja_ligados = {
        ponto.ref
        for d in saida.candidato.dias
        for p in d.paradas
        if (ponto := por_ref.get((p.ref_do_ponto or "").strip().lower())) is not None and _ref_do_ponto_e_coerente(p, ponto)
    }
    for dia in saida.candidato.dias:
        paradas = []
        for parada in dia.paradas:
            ponto = por_ref.get((parada.ref_do_ponto or "").strip().lower())
            reconhecida = False
            if ponto is None:
                # Rodada final: a IA pôs o ponto como parada COMUM (sem ref_do_ponto). Ela É o obrigatório se o lugar real que
                # ela escolheu (âncora) tem o Place ID do ponto, ou se o nome é o do ponto: nunca cede nem é retirada como sugestão.
                achado = _ponto_da_parada_comum(parada, obrigatorios, ja_ligados, ancoras)
                if achado is not None:
                    ja_ligados.add(achado.ref)
                    mudou = True
                    parada = parada.model_copy(update={"ref_do_ponto": achado.ref})
                    ponto = achado
                    reconhecida = True
                else:
                    paradas.append(parada)
                    continue
            if not reconhecida and not _ref_do_ponto_e_coerente(parada, ponto):
                # BE-7: o que a IA escreveu não é esse ponto (outro lugar, ou uma refeição/hospedagem): a ref é ignorada, a
                # parada fica como estava (nunca se apaga refeição) e a garantia inclui o ponto em outra janela.
                mudou = True
                paradas.append(parada.model_copy(update={"ref_do_ponto": None}))
                continue
            mudou = True
            tipo = parada.tipo_da_parada if parada.tipo_da_parada in ("atracao", "restaurante", "hospedagem") else "atracao"
            paradas.append(
                parada.model_copy(
                    update={
                        "nome_da_parada": ponto.nome,
                        "cidade": ponto.cidade or parada.cidade,
                        "pais": ponto.pais or parada.pais,
                        "tipo_da_parada": tipo,
                        "ref_do_ponto": ponto.ref,
                    }
                )
            )
        dias.append(dia.model_copy(update={"paradas": paradas}))
    if not mudou:
        return saida
    return saida.model_copy(update={"candidato": saida.candidato.model_copy(update={"dias": dias})})


LIMIAR_DE_COERENCIA = 0.5  # BE-7: o nome que a IA escreveu precisa designar o lugar da ref (mesma régua da identificação, mais branda)


# 5-2: palavras que só dizem a CATEGORIA do lugar (ou a refeição/visita) não identificam nada: "Parque Lage" e "Parque do Flamengo"
# partilham "parque", mas são lugares diferentes.
_PALAVRAS_DE_CATEGORIA = frozenset(
    "parque praia museu igreja praca restaurante cafe cafeteria bar mercado teatro catedral basilica capela forte palacio jardim "
    "monumento mirante cachoeira trilha lagoa lago rio ilha pousada hotel hostel casa centro galeria shopping feira "
    "almoco jantar lanche cafe-da-manha visita passeio tour passear conhecer visitar".split()
)


def _palavras_que_identificam(nome: str | None) -> set[str]:
    from app.mapas.texto import tokens_distintivos

    return {t for t in tokens_distintivos(nome) if t not in _PALAVRAS_DE_CATEGORIA}


def nome_coerente(nome_da_ia: str | None, nome_do_lugar: str | None, minimo: float = LIMIAR_DE_COERENCIA) -> bool:
    """O nome da IA designa o lugar? Compara só as palavras que IDENTIFICAM (sem categoria, refeição ou "visita"), pela menor das duas
    coberturas. Com poucas palavras (≤2) é preciso casar quase tudo (≥0,8); nome sem palavra que identifique nunca é coerente."""

    from app.mapas.texto import normalizar as _normal

    if not (nome_da_ia and nome_do_lugar):
        return False
    if _normal(nome_da_ia) == _normal(nome_do_lugar):
        return True
    a, b = _palavras_que_identificam(nome_da_ia), _palavras_que_identificam(nome_do_lugar)
    if not a or not b:
        return False
    cobertura = len(a & b) / max(len(a), len(b))
    return cobertura >= (minimo if max(len(a), len(b)) >= 3 else max(minimo, 0.8))


def _ponto_da_parada_comum(parada: ParadaCandidata, obrigatorios: list[PontoObrigatorio], ja_ligados: set[str], ancoras) -> PontoObrigatorio | None:
    if parada.tipo_da_parada not in (None, "atracao", "restaurante", "hospedagem"):
        return None
    ancora = ancoras.obter(parada.ref_do_lugar) if ancoras is not None and parada.ref_do_lugar else None
    id_google = getattr(getattr(ancora, "resultado", None), "id_google", None)
    for ponto in obrigatorios:
        if ponto.ref in ja_ligados:
            continue
        if id_google and ponto.id_google and id_google == ponto.id_google:
            return ponto
        if (not ponto.cidade or not parada.cidade or compativel(ponto.cidade, parada.cidade)) and _ref_do_ponto_e_coerente(parada, ponto) and (
            nome_coerente(parada.nome_da_parada, ponto.nome, 0.8)
        ):
            return ponto
    return None


def _ref_do_ponto_e_coerente(parada: ParadaCandidata, ponto: PontoObrigatorio) -> bool:
    """`ref_do_ponto` só vale numa atração (ou parada sem tipo) com nome parecido com o do ponto; numa refeição ou hospedagem só
    se o nome é praticamente o do ponto (o ponto pode ser, ele mesmo, um restaurante). Chegada/deslocamento/livre nunca."""

    if parada.tipo_da_parada in (None, "atracao"):
        return nome_coerente(parada.nome_da_parada, ponto.nome)
    if parada.tipo_da_parada in ("restaurante", "hospedagem"):
        return nome_coerente(parada.nome_da_parada, ponto.nome, 0.8)
    return False


def _refs_presentes(saida: SaidaDeGeracao, obrigatorios: list[PontoObrigatorio]) -> dict[str, tuple[int, str]]:
    """Refs de ponto já presentes: por `ref_do_ponto` e, para dado fora da regra, por nome igual na mesma cidade."""

    achados: dict[str, tuple[int, str]] = {}
    for dia in saida.candidato.dias:
        for parada in dia.paradas:
            for ponto in obrigatorios:
                if ponto.ref in achados:
                    continue
                por_ref = (parada.ref_do_ponto or "").strip().lower() == ponto.ref
                por_nome = (
                    normalizar(parada.nome_da_parada) == normalizar(ponto.nome)
                    and (not ponto.cidade or compativel(ponto.cidade, parada.cidade))
                    and parada.tipo_da_parada in (None, "atracao")
                )
                if por_ref or por_nome:
                    achados[ponto.ref] = (dia.numero_do_dia, normalizar(parada.nome_da_parada))
    return achados


def _ocupado(dia: DiaCandidato) -> list[tuple[time, time]]:
    return sorted(
        (p.hora_de_inicio, p.hora_de_fim) for p in dia.paradas if p.hora_de_inicio is not None and p.hora_de_fim is not None
    )


def _somar(hora: time, delta: timedelta) -> time:
    total = hora.hour * 60 + hora.minute + int(delta.total_seconds() // 60)
    total = max(0, min(total, 23 * 60 + 59))
    return time(total // 60, total % 60)


def _minutos(hora: time) -> int:
    return hora.hour * 60 + hora.minute


def _hora_de_minutos(total: int) -> time:
    total = max(0, min(total, 23 * 60 + 59))
    return time(total // 60, total % 60)


def _limites_do_dia(contexto: ContextoDaViagem, dia: DiaCandidato, ponto: PontoObrigatorio) -> tuple[time, time]:
    """Janela em que o ponto obrigatório PODE ser visitado naquele dia (BE-2): depois da chegada, antes da saída e do lado
    certo de uma troca de cidade. Sem restrição, é o dia inteiro (08:00–22:00)."""

    inicio, fim = _INICIO_DO_DIA, _FIM_DO_DIA
    viagem = contexto.viagem
    # R1: só a chegada à cidade DO PONTO limita o início. "Chegada a Paraty" às 15:00 não impede visitar o Cristo (Rio) às 09:30.
    chegadas = [
        p.hora_de_fim
        for p in dia.paradas
        if p.tipo_da_parada == "chegada"
        and p.hora_de_fim is not None
        and (not ponto.cidade or not p.cidade or compativel(ponto.cidade, p.cidade))
    ]
    if chegadas:
        inicio = max(inicio, max(chegadas))
    if dia.numero_do_dia == 1 and getattr(viagem, "hora_de_chegada", None) is not None:
        inicio = max(inicio, _hora_de_minutos(_minutos(viagem.hora_de_chegada) + 60))  # 1 h para sair do aeroporto
    if dia.numero_do_dia == viagem.quantidade_de_dias:
        saida = getattr(viagem, "hora_de_saida", None)
        if saida is not None:
            antecedencia = getattr(viagem, "antecedencia_da_saida_em_minutos", None) or 180
            fim = min(fim, _hora_de_minutos(_minutos(saida) - antecedencia))
        for parada in dia.paradas:  # deslocamento até o aeroporto de saída
            if parada.tipo_da_parada == "deslocamento" and parada.hora_de_inicio is not None and _cita_aeroporto_no_nome(parada):
                fim = min(fim, parada.hora_de_inicio)
    deslocamentos = sorted(
        (p for p in dia.paradas if p.tipo_da_parada == "deslocamento" and p.hora_de_inicio is not None and p.hora_de_fim is not None),
        key=lambda p: p.hora_de_inicio,  # type: ignore[arg-type,return-value]
    )
    if deslocamentos and ponto.cidade and not _cita_aeroporto_no_nome(deslocamentos[0]):
        primeiro, ultimo = deslocamentos[0], deslocamentos[-1]
        com_lugar = [p for p in dia.paradas if p.tipo_da_parada in ("atracao", "restaurante", "hospedagem")]
        cidade_antes = any(compativel(ponto.cidade, p.cidade) for p in com_lugar if (p.hora_de_fim or time.min) <= primeiro.hora_de_inicio)  # type: ignore[operator]
        cidade_depois = any(compativel(ponto.cidade, p.cidade) for p in com_lugar if (p.hora_de_inicio or time.max) >= ultimo.hora_de_fim)  # type: ignore[operator]
        if cidade_depois and not cidade_antes:
            inicio = max(inicio, ultimo.hora_de_fim)  # type: ignore[type-var]
        elif cidade_antes and not cidade_depois:
            fim = min(fim, primeiro.hora_de_inicio)  # type: ignore[type-var]
    return inicio, fim


def _cita_aeroporto_no_nome(parada: ParadaCandidata) -> bool:
    from app.ia.validacao import _cita_aeroporto

    return _cita_aeroporto(parada.nome_da_parada)


def _dia_restrito(limites: tuple[time, time]) -> bool:
    return limites != (_INICIO_DO_DIA, _FIM_DO_DIA)


def _janela_livre(dia: DiaCandidato, inicio_do_dia: time = _INICIO_DO_DIA, fim_do_dia: time = _FIM_DO_DIA) -> tuple[time, time] | None:
    """Primeira folga de pelo menos 60 min (até 90) dentro dos limites do dia, sem encostar em outra parada."""

    cursor = inicio_do_dia
    ocupados = _ocupado(dia) + [(fim_do_dia, fim_do_dia)]
    for inicio, fim in ocupados:
        limite = min(_minutos(inicio), _minutos(fim_do_dia))
        folga = limite - _minutos(cursor)
        if folga >= int(_DURACAO_MINIMA.total_seconds() // 60):
            duracao = min(folga, int(_DURACAO_PREFERIDA.total_seconds() // 60))
            return cursor, _somar(cursor, timedelta(minutes=duracao))
        if _minutos(fim) > _minutos(cursor):
            cursor = fim
    return None


def _nova_parada(ponto: PontoObrigatorio, inicio: time, fim: time, ordem: int, pais_padrao: str = "") -> ParadaCandidata:
    return ParadaCandidata(
        ordem_no_dia=ordem,
        nome_da_parada=ponto.nome,
        cidade=ponto.cidade or "",
        pais=ponto.pais or pais_padrao or "-",
        hora_de_inicio=inicio,
        hora_de_fim=fim,
        comentario=f"{_MARCADOR}. Ponto escolhido por você para esta viagem.",
        tipo_da_parada="atracao",
        atividade_principal=f"Visitar {ponto.nome}"[:160],
        descricao="Ponto que você escolheu para esta viagem.",
        ref_do_ponto=ponto.ref,
    )


def _renumerar(dia: DiaCandidato, paradas: list[ParadaCandidata]) -> DiaCandidato:
    ordenadas = sorted(paradas, key=lambda p: (p.hora_de_inicio or time.min, p.ordem_no_dia))
    novas = [p.model_copy(update={"ordem_no_dia": posicao}) for posicao, p in enumerate(ordenadas, start=1)]
    return dia.model_copy(update={"paradas": novas})


def _dias_do_destino(
    contexto: ContextoDaViagem, saida: SaidaDeGeracao, ponto: PontoObrigatorio, mapa: dict | None
) -> list[DiaCandidato]:
    dias = list(saida.candidato.dias)
    if mapa is not None:
        destino = next((d for d in contexto.destinos if d.id == ponto.id_do_destino), None)
        escolhidos = [d for d in dias if mapa.get(d.numero_do_dia) is not None and mapa[d.numero_do_dia].id == getattr(destino, "id", None)]
        if escolhidos:
            return escolhidos
    if len(contexto.destinos) > 1 and ponto.cidade:
        por_cidade = [d for d in dias if any(compativel(ponto.cidade, p.cidade) for p in d.paradas)]
        if por_cidade:
            return por_cidade
    return dias


def garantir_obrigatorios(
    contexto: ContextoDaViagem,
    saida: SaidaDeGeracao,
    obrigatorios: list[PontoObrigatorio],
    horarios: dict[str, list[str]] | None = None,
    mapa_de_dias: dict | None = None,
) -> ResultadoDaGarantia:
    """Garante cada obrigatório no candidato (ver módulo). `horarios` = id_google -> linhas do Google, quando existirem."""

    horarios = horarios or {}
    nomes_dos_pontos = {normalizar(p.nome) for p in obrigatorios}
    resultado = ResultadoDaGarantia(saida=saida)
    presentes = _refs_presentes(saida, obrigatorios)
    por_ref = {p.ref: p for p in obrigatorios}
    # BE-2: obrigatório que a IA pôs ANTES da chegada, DEPOIS da saída ou do lado errado de uma troca de cidade não vale:
    # sai do dia e a garantia o reencaixa numa janela possível.
    for ref, (numero, nome) in list(presentes.items()):
        dia = next(d for d in resultado.saida.candidato.dias if d.numero_do_dia == numero)
        parada = next((p for p in dia.paradas if normalizar(p.nome_da_parada) == nome), None)
        inicio_ok, fim_ok = _limites_do_dia(contexto, dia, por_ref[ref])
        if parada is not None and parada.hora_de_inicio is not None and parada.hora_de_fim is not None and (
            parada.hora_de_inicio < inicio_ok or parada.hora_de_fim > fim_ok
        ):
            _aplicar(resultado, _renumerar(dia, [p for p in dia.paradas if p is not parada]))
            del presentes[ref]
    resultado.incluidos.update(presentes)
    dias_por_numero = {d.numero_do_dia: d for d in resultado.saida.candidato.dias}
    pais_padrao = next((p.pais for d in saida.candidato.dias for p in d.paradas), "")

    # Dia fechado para um obrigatório que a IA já colocou: avisa (não move: a pessoa escolhe a alternativa).
    for ref, (numero, nome) in presentes.items():
        ponto = por_ref[ref]
        dia = dias_por_numero[numero]
        if fechado_no_dia(horarios.get(ponto.id_google), dia.data_dia):
            resultado.conflitos.append(_conflito_de_funcionamento(ponto, dia, saida, horarios, _dias_do_destino(contexto, resultado.saida, ponto, mapa_de_dias)))

    for ponto in obrigatorios:
        if ponto.ref in presentes:
            continue
        candidatos = _dias_do_destino(contexto, resultado.saida, ponto, mapa_de_dias)
        abertos = [d for d in candidatos if not fechado_no_dia(horarios.get(ponto.id_google), d.data_dia)]
        limites = {d.numero_do_dia: _limites_do_dia(contexto, d, ponto) for d in candidatos}

        def chave(d: DiaCandidato) -> tuple[bool, int, int]:  # BE-2: dias inteiros primeiro; chegada/saída/troca de cidade por último
            return (_dia_restrito(limites[d.numero_do_dia]), len(d.paradas), d.numero_do_dia)

        ordem_de_preferencia = sorted(abertos, key=chave) + sorted([d for d in candidatos if d not in abertos], key=chave)
        colocado = False
        for dia in ordem_de_preferencia:
            atual = next(d for d in resultado.saida.candidato.dias if d.numero_do_dia == dia.numero_do_dia)
            janela = _janela_livre(atual, *limites[dia.numero_do_dia])
            if janela is None:
                continue
            nova = _nova_parada(ponto, janela[0], janela[1], len(atual.paradas) + 1, pais_padrao)
            _aplicar(resultado, _renumerar(atual, [*atual.paradas, nova]))
            resultado.incluidos[ponto.ref] = (atual.numero_do_dia, normalizar(ponto.nome))
            colocado = True
            if dia not in abertos:
                resultado.conflitos.append(_conflito_de_funcionamento(ponto, atual, resultado.saida, horarios, candidatos))
            break
        if colocado:
            continue
        for dia in ordem_de_preferencia:
            atual = next(d for d in resultado.saida.candidato.dias if d.numero_do_dia == dia.numero_do_dia)
            cedente = _escolher_cedente(atual, *limites[dia.numero_do_dia], protegidos=nomes_dos_pontos)
            if cedente is None:
                continue
            inicio, fim = _janela_do_cedente(atual, cedente, limites[dia.numero_do_dia][1])
            nova = _nova_parada(ponto, inicio, fim, cedente.ordem_no_dia, pais_padrao)
            restantes = [p for p in atual.paradas if p is not cedente]
            _aplicar(resultado, _renumerar(atual, [*restantes, nova]))
            resultado.incluidos[ponto.ref] = (atual.numero_do_dia, normalizar(ponto.nome))
            resultado.ajustes.append(
                Ajuste(nome=cedente.nome_da_parada, numero_do_dia=atual.numero_do_dia, motivo_ponto=ponto.nome)
            )
            resultado.avisos.append(
                f"Para encaixar {ponto.nome}, que você escolheu, retiramos {cedente.nome_da_parada} do dia {atual.numero_do_dia}."
            )
            colocado = True
            if dia not in abertos:
                resultado.conflitos.append(_conflito_de_funcionamento(ponto, atual, resultado.saida, horarios, candidatos))
            break
        if colocado:
            continue
        resultado.sem_janela.append(ponto)
        resultado.conflitos.append(_conflito_sem_janela(ponto, candidatos, resultado.saida, nomes_dos_pontos))
    # Invariante: o que consta como incluído TEM de estar no dia indicado (nada retirou a parada); senão vira `sem_janela`.
    for ref, (numero, nome) in list(resultado.incluidos.items()):
        dia = next((d for d in resultado.saida.candidato.dias if d.numero_do_dia == numero), None)
        if dia is None or not any(normalizar(p.nome_da_parada) == nome for p in dia.paradas):
            del resultado.incluidos[ref]
    # Invariante (rodada final do Tester): todo obrigatório termina incluído OU em `sem_janela` com conflito. Nada fica "omitido".
    for ponto in obrigatorios:
        if ponto.ref not in resultado.incluidos and all(p.ref != ponto.ref for p in resultado.sem_janela):
            resultado.sem_janela.append(ponto)
            resultado.conflitos.append(_conflito_sem_janela(ponto, _dias_do_destino(contexto, resultado.saida, ponto, mapa_de_dias), resultado.saida, nomes_dos_pontos))
    return resultado


def conflitos_de_distancia(
    saida: SaidaDeGeracao,
    obrigatorios: list[PontoObrigatorio],
    presentes: dict[str, tuple[int, str]],
    coordenadas: dict[tuple[int, str], tuple[float, float]],
    limiar_km: float,
) -> list[Conflito]:
    """Conflito `distancia` (acréscimo T18): ponto obrigatório a mais de `limiar_km` EM LINHA RETA de outro local do mesmo dia.

    Só usa coordenadas já validadas (o lugar do ponto e as âncoras/identificações do dia). É a distância em linha reta
    (haversine), **nunca** tempo de viagem: o texto diz isso. Sem Routes, sem custo. Informativo: o ponto fica no roteiro."""

    from app.mapas.resolucao import distancia_em_km

    por_dia = {dia.numero_do_dia: dia for dia in saida.candidato.dias}
    conflitos: list[Conflito] = []
    for ponto in obrigatorios:
        achado = presentes.get(ponto.ref)
        if achado is None or ponto.latitude is None or ponto.longitude is None:
            continue
        numero, _nome = achado
        dia = por_dia.get(numero)
        if dia is None:
            continue
        origem = (float(ponto.latitude), float(ponto.longitude))
        mais_longe: tuple[float, ParadaCandidata] | None = None
        for parada in dia.paradas:
            if parada.ref_do_ponto == ponto.ref:
                continue
            ponto_do_outro = coordenadas.get((numero, normalizar(parada.nome_da_parada)))
            if ponto_do_outro is None:
                continue
            km = distancia_em_km(origem, ponto_do_outro)
            if km > limiar_km and (mais_longe is None or km > mais_longe[0]):
                mais_longe = (km, parada)
        if mais_longe is None:
            continue
        km, outro = mais_longe
        alternativas: list[AlternativaDeConflito] = []
        for candidato in sorted(saida.candidato.dias, key=lambda d: (len(d.paradas), d.numero_do_dia)):
            if candidato.numero_do_dia == numero:
                continue
            distancias = [
                distancia_em_km(origem, coordenadas[(candidato.numero_do_dia, normalizar(p.nome_da_parada))])
                for p in candidato.paradas
                if (candidato.numero_do_dia, normalizar(p.nome_da_parada)) in coordenadas
            ]
            if distancias and max(distancias) <= limiar_km:
                alternativas.append(AlternativaDeConflito(tipo="mover_para_dia", numero_do_dia=candidato.numero_do_dia))
            if len(alternativas) == 2:
                break
        dedicado = sorted(saida.candidato.dias, key=lambda d: (len(d.paradas), d.numero_do_dia))[0]
        alternativas.append(AlternativaDeConflito(tipo="dia_dedicado", numero_do_dia=dedicado.numero_do_dia))
        if outro.tipo_da_parada in _TIPOS_QUE_CEDEM and not outro.ref_do_ponto:
            alternativas.append(
                AlternativaDeConflito(tipo="trocar_sugestao", numero_do_dia=numero, nome_da_parada=outro.nome_da_parada)
            )
        conflitos.append(
            Conflito(
                ponto=ponto.nome,
                ref=ponto.ref,
                codigo="distancia",
                explicacao=(
                    f"{ponto.nome} fica a cerca de {km:.0f} km, em linha reta, de {outro.nome_da_parada} no dia {numero}. "
                    "É a distância em linha reta entre os dois locais, não o tempo de viagem. "
                    "Ele foi mantido no roteiro; você pode movê-lo, dedicar um dia a ele ou trocar a sugestão."
                ),
                alternativas=alternativas,
            )
        )
    return conflitos


def _aplicar(resultado: ResultadoDaGarantia, dia_novo: DiaCandidato) -> None:
    candidato = resultado.saida.candidato
    dias = [dia_novo if d.numero_do_dia == dia_novo.numero_do_dia else d for d in candidato.dias]
    resultado.saida = resultado.saida.model_copy(update={"candidato": candidato.model_copy(update={"dias": dias})})


def _duracao(parada: ParadaCandidata) -> int:
    if parada.hora_de_inicio is None or parada.hora_de_fim is None:
        return 0
    return _minutos(parada.hora_de_fim) - _minutos(parada.hora_de_inicio)


def _escolher_cedente(
    dia: DiaCandidato, inicio_do_dia: time = _INICIO_DO_DIA, fim_do_dia: time = _FIM_DO_DIA, protegidos: set[str] | frozenset[str] = frozenset()
) -> ParadaCandidata | None:
    """Sugestão do ViaGen que pode ceder a janela: atração sem ref de ponto, DENTRO dos limites do dia (BE-2), com janela
    utilizável. Nunca refeição, hospedagem, chegada, deslocamento nem outro obrigatório. A mais curta, depois a mais tarde."""

    minimo = int(_DURACAO_MINIMA.total_seconds() // 60)
    candidatas = [
        p
        for p in dia.paradas
        if p.tipo_da_parada in _TIPOS_QUE_CEDEM
        and not p.ref_do_ponto
        and normalizar(p.nome_da_parada) not in protegidos  # defesa: parada com o nome de um ponto É o ponto, com ou sem ref
        and _duracao(p) >= 30
        and len(dia.paradas) >= 2
        and p.hora_de_inicio is not None
        and p.hora_de_inicio >= inicio_do_dia
    ]
    utilizaveis = [p for p in candidatas if _fim_possivel(dia, p, fim_do_dia) - _minutos(p.hora_de_inicio) >= minimo]  # type: ignore[arg-type]
    if not utilizaveis:
        return None
    return sorted(utilizaveis, key=lambda p: (_duracao(p), -p.ordem_no_dia))[0]


def _fim_possivel(dia: DiaCandidato, cedente: ParadaCandidata, fim_do_dia: time = _FIM_DO_DIA) -> int:
    """Até onde a janela do cedente pode ir sem encostar na parada seguinte nem passar do limite do dia (no máximo 90 min)."""

    proximas = [p.hora_de_inicio for p in dia.paradas if p is not cedente and p.hora_de_inicio is not None and p.hora_de_inicio >= (cedente.hora_de_fim or time.min)]
    limite = min((_minutos(h) for h in proximas), default=_minutos(fim_do_dia))
    return min(limite, _minutos(cedente.hora_de_inicio) + int(_DURACAO_PREFERIDA.total_seconds() // 60), _minutos(fim_do_dia))  # type: ignore[arg-type]


def _janela_do_cedente(dia: DiaCandidato, cedente: ParadaCandidata, fim_do_dia: time = _FIM_DO_DIA) -> tuple[time, time]:
    fim = _fim_possivel(dia, cedente, fim_do_dia)
    return cedente.hora_de_inicio, time(fim // 60, fim % 60)  # type: ignore[return-value]


def _alternativas(
    ponto: PontoObrigatorio, candidatos: list[DiaCandidato], saida: SaidaDeGeracao, horarios, protegidos: set[str] | frozenset[str] = frozenset()
) -> list[AlternativaDeConflito]:
    itens: list[AlternativaDeConflito] = []
    abertos = [d for d in candidatos if not fechado_no_dia((horarios or {}).get(ponto.id_google), d.data_dia)]
    # Viagem de 1 dia (ou destino com 1 dia): "mover para o dia" seria o próprio dia. Só alternativas aplicáveis.
    if len(candidatos) > 1:
        for dia in sorted(abertos, key=lambda d: (len(d.paradas), d.numero_do_dia))[:3]:
            itens.append(AlternativaDeConflito(tipo="mover_para_dia", numero_do_dia=dia.numero_do_dia))
    trocas = [
        AlternativaDeConflito(tipo="trocar_sugestao", numero_do_dia=dia.numero_do_dia, nome_da_parada=parada.nome_da_parada)
        for dia in candidatos
        for parada in dia.paradas
        if parada.tipo_da_parada in _TIPOS_QUE_CEDEM and not parada.ref_do_ponto and normalizar(parada.nome_da_parada) not in protegidos
    ]
    return [*itens, *trocas][:5] if len(candidatos) > 1 else trocas[:4]


def _conflito_sem_janela(
    ponto: PontoObrigatorio, candidatos: list[DiaCandidato], saida: SaidaDeGeracao, protegidos: set[str] | frozenset[str] = frozenset()
) -> Conflito:
    # Só dias do MESMO destino do ponto (`candidatos`); nunca outra cidade nem o dia único em que ele não coube.
    alternativas = _alternativas(ponto, candidatos, saida, {}, protegidos)
    if len(candidatos) <= 1:
        # Um dia só: dá para ampliar a viagem ou escolher quais pontos ficam (nunca "mover para o próprio dia").
        alternativas.append(AlternativaDeConflito(tipo="aumentar_dias"))
    alternativas.append(AlternativaDeConflito(tipo="escolher_pontos"))
    tipos = {a.tipo for a in alternativas}
    escolhas = []
    if "mover_para_dia" in tipos:
        escolhas.append("em qual dia incluí-lo")
    if "trocar_sugestao" in tipos:
        escolhas.append("qual sugestão do ViaGen pode sair")
    if "aumentar_dias" in tipos:
        escolhas.append("se vale ampliar a viagem")
    escolhas.append("quais pontos ficam")
    # texto coerente com as alternativas realmente oferecidas
    lista = escolhas[0] if len(escolhas) == 1 else ", ".join(escolhas[:-1]) + " ou " + escolhas[-1]
    return Conflito(
        ponto=ponto.nome,
        ref=ponto.ref,
        codigo="sem_janela",
        explicacao=f"{ponto.nome}, que você escolheu, não coube sem tirar outra atividade importante. Escolha {lista}.",
        alternativas=alternativas,
    )


def _conflito_de_funcionamento(
    ponto: PontoObrigatorio, dia: DiaCandidato, saida: SaidaDeGeracao, horarios, candidatos: list[DiaCandidato] | None = None
) -> Conflito:
    # Só dias do destino do ponto, abertos, e nunca o dia fechado em que ele está.
    dias = [d for d in (candidatos if candidatos is not None else list(saida.candidato.dias)) if d.numero_do_dia != dia.numero_do_dia]
    mover = [
        AlternativaDeConflito(tipo="mover_para_dia", numero_do_dia=d.numero_do_dia)
        for d in sorted(dias, key=lambda d: (len(d.paradas), d.numero_do_dia))
        if not fechado_no_dia((horarios or {}).get(ponto.id_google), d.data_dia)
    ][:3]
    return Conflito(
        ponto=ponto.nome,
        ref=ponto.ref,
        codigo="horario_funcionamento",
        explicacao=f"{ponto.nome} aparece como fechado no dia {dia.numero_do_dia}. Ele foi mantido no roteiro"
        + ("; escolha outro dia se preferir." if mover else "."),
        alternativas=mover,
    )
