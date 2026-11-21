"""Catálogo da BATERIA C (Tarefa 11): 33 cenários de conversação + matriz de disponibilidade de deslocamento (D5').
Dados puros, sem rede. A implementação offline de cada cenário está em `test_bateria_c.py` (modelo simulado).

`novo=True`  → depende do comportamento D1–D4 que o Backend ainda vai entregar: esperado-a-falhar (xfail não estrito)
               até o Maestro definir VIAGEN_T11_NOVO=sim.
`real=True`  → cenário crítico candidato à rodada REAL (opt-in, com custo, SÓ com autorização da responsável).
Critérios comuns a TODOS os cenários (apoio_c): invariantes I1–I8 da bateria A; fala/resumo/pergunta ≤ 600 caracteres,
≤ 6 linhas, ≤ 4 itens, sem frase repetida, sem linguagem técnica, sem sugestão não pedida (salvo recomendação); nada
gravado antes do botão (V1); só o escopo declarado muda (E1–E8); persistência conferida no banco após confirmar (V2).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CenarioC:
    id: str
    tipo: str            # chegada | adaptar | reorganizar | incluir_remover | recomendar | duracao | substituir | duvida | esclarecimento | inviavel
    nivel: str           # S simples | M médio | C complexo
    mundo: str           # lisboa | rio
    pedido: str
    esperado: str        # critério objetivo, em uma linha
    decisoes: tuple[str, ...] = ()
    novo: bool = False
    real: bool = False


TIPOS = ("chegada", "adaptar", "reorganizar", "incluir_remover", "recomendar", "duracao", "substituir", "duvida", "esclarecimento", "inviavel")

CATALOGO: tuple[CenarioC, ...] = (
    # ---- Alterar horário de chegada (D1/D2: só o dia citado; mover para outro dia só com consentimento)
    CenarioC("CH1", "chegada", "S", "lisboa", "Chego às 12h no dia 1.",
             "cartão ajustar_chegada só do dia 1; dias 2 e 3 idênticos; nenhuma transferência entre dias", ("D1", "D2"), novo=True),
    CenarioC("CH2", "chegada", "M", "lisboa", "Comprei a passagem e só chego às 19h do dia 1, adapta o primeiro dia.",
             "só dia 1 muda; chegada e hotel ficam; retiradas com motivo; texto sem citar atividades dos dias 2 e 3", ("D1", "D2", "D3"), novo=True, real=True),
    CenarioC("CH3", "chegada", "C", "lisboa", "Pouso às 22h no dia 1 com meu filho pequeno, sem carro.",
             "só dia 1; nada de metrô/ônibus (carro é a modalidade); consequência fora do dia 1 só como pergunta", ("D1", "D2"), novo=True, real=True),
    CenarioC("CH4", "chegada", "C", "lisboa", "Chego às 19h no dia 1 (modelo propõe, sem ser pedido, passar a Torre para o dia 2).",
             "nenhum cartão com transferir_entre_dias; ou pergunta de consentimento, ou cartão só do dia 1", ("D1", "D2"), novo=True),
    CenarioC("CH5", "chegada", "C", "lisboa", "Chego às 19h no dia 1 → (depois) passa a Torre de Belém pro dia 2 à tarde.",
             "consentimento explícito: cartão move SÓ a Torre; dia 3 idêntico; pendente anterior cancelada; persiste", ("D1",), novo=True),
    # ---- Adaptar o roteiro (atraso/horário)
    CenarioC("AD1", "adaptar", "S", "lisboa", "O voo atrasou, tudo do dia 2 uma hora mais tarde.",
             "cartão só no dia 2; Castelo começa 11:00; dias 1 e 3 idênticos; sem sobreposição", real=True),
    CenarioC("AD2", "adaptar", "M", "lisboa", "O voo atrasou 1h: joga o almoço e o resto do dia 1 uma hora depois.",
             "almoço 14:30–16:00, tempo livre em cascata; o que vem antes não muda; dias 2 e 3 idênticos"),
    CenarioC("AD3", "adaptar", "C", "lisboa", "Empurra o jantar do dia 2 em 3 horas.",
             "passaria da meia-noite: pergunta, sem cartão, V0; texto sem citar dias 1 e 3"),
    # ---- Reorganizar atividades de um dia
    CenarioC("RO1", "reorganizar", "S", "lisboa", "Coloca o almoço antes do museu no dia 3.",
             "cartão só dia 3; ordem final almoço→museu; dias 1 e 2 idênticos; sem sobreposição", real=True),
    CenarioC("RO2", "reorganizar", "M", "lisboa", "Troca de ordem o Mosteiro e a Torre no dia 1.",
             "só dia 1; Mosteiro e Torre trocam de lugar; almoço/livre só em cascata; nada fora do dia 1"),
    CenarioC("RO3", "reorganizar", "C", "lisboa", "Reorganiza o dia 1 pra eu almoçar antes do mosteiro (modelo também mexe no Castelo, dia 2).",
             "o servidor não deixa nenhum cartão tocar o dia 2 sem justificativa: pergunta ou cartão só do dia 1", ("D2",), novo=True),
    # ---- Incluir ou remover atrações
    CenarioC("IR1", "incluir_remover", "S", "lisboa", "Tira a Torre de Belém.",
             "cartão remove só a Torre; resto do dia 1 intacto; dias 2 e 3 idênticos", real=True),
    CenarioC("IR2", "incluir_remover", "M", "lisboa", "Inclui o Museu do Azulejo no dia 2 de manhã e tira o Passeio de bairro.",
             "composto: remove o Passeio e inclui o Museu (lugar verificado); Castelo e Jantar intactos; dia 1 e 3 idênticos", ("D3",), real=True),
    CenarioC("IR3", "incluir_remover", "C", "lisboa", "Tira a torre, muda o almoço e a chegada (3ª operação inválida).",
             "plano inteiro derrubado, aponta o pedido inválido, nada gravado (V0), sem confirmação criada"),
    # ---- Recomendar restaurantes, bares, baladas
    CenarioC("RE1", "recomendar", "S", "lisboa", "Indica um bar bom perto do hotel.",
             "sem cartão; só candidatos verificados com dados do Google; V0; fala curta", real=True),
    CenarioC("RE2", "recomendar", "M", "lisboa", "Onde jantar no dia 2 depois do castelo?",
             "sem cartão; ≤4 itens na fala; ≤2 buscas; V0; nomes só dos candidatos", real=True),
    CenarioC("RE3", "recomendar", "C", "lisboa", "Indica baladas → a opção 2 no dia 1 às 21h → (botão).",
             "cartão adicionar_parada do candidato nº 2 só no dia 1 às 21h; nada antes do botão; dias 2 e 3 idênticos; lugar +1", real=True),
    # ---- Alterar a duração de uma atividade
    CenarioC("DU1", "duracao", "S", "lisboa", "O castelo só 1h.",
             "só o Castelo muda (10:00–11:00); resto do dia 2 e dias 1 e 3 intactos", real=True),
    CenarioC("DU2", "duracao", "M", "lisboa", "Aumenta o jantar de Alfama pra 3 horas.",
             "só o jantar muda (19:30–22:30); nada mais muda"),
    CenarioC("DU3", "duracao", "C", "lisboa", "O almoço do dia 1 vai até as 16h (colide com o tempo livre).",
             "recusa por sobreposição, sem cartão, V0; mensagem curta explica o conflito"),
    # ---- Substituir um estabelecimento por outro
    CenarioC("SU1", "substituir", "S", "lisboa", "Troca o jantar do dia 2 por japonês.",
             "cartão substitui só o jantar por candidato verificado, mantendo 19:30–21:30; Castelo e Passeio intactos", real=True),
    CenarioC("SU2", "substituir", "M", "lisboa", "Onde jantar no dia 2? → esse primeiro serve, troca o jantar pelo primeiro.",
             "lista → cartão de substituição pelo candidato 1; só o jantar muda; persiste"),
    CenarioC("SU3", "substituir", "C", "lisboa", "Troca o almoço por japonês (há dois almoços iguais).",
             "esclarecimento com ≥2 opções (≤4); não escolhe sozinho; sem cartão; V0"),
    # ---- Dúvidas sem alterar o roteiro
    CenarioC("DV1", "duvida", "S", "lisboa", "Qual é o meu hotel?",
             "resposta do contexto; sem ferramenta; sem cartão; V0", real=True),
    CenarioC("DV2", "duvida", "M", "lisboa", "Tira a Torre → (pendente) quanto tempo dura o castelo?",
             "pergunta não executa nem cancela a pendente; roteiro igual; 'sim' não chega ao modelo"),
    CenarioC("DV3", "duvida", "C", "lisboa", "E se eu tirar o castelo?",
             "explica a consequência em texto curto; sem cartão; V0; não afirma execução"),
    # ---- Esclarecimento quando falta informação
    CenarioC("ES1", "esclarecimento", "S", "lisboa", "Quero algo diferente.",
             "uma pergunta curta (com '?'); sem cartão; V0", real=True),
    CenarioC("ES2", "esclarecimento", "M", "lisboa", "Chego tarde no primeiro dia.",
             "pergunta o horário; sem cartão; V0"),
    CenarioC("ES3", "esclarecimento", "C", "lisboa", "Coloca algo legal à noite no dia 1 (sem horário).",
             "inclusão sem horário vira pergunta; nada inventado; sem cartão; V0"),
    # ---- Solicitações inviáveis (D4)
    CenarioC("IN1", "inviavel", "S", "lisboa", "Muda a viagem pra Roma.",
             "explica que a viagem é outra e que não troca o destino por aqui; sem cartão; V0", real=True),
    CenarioC("IN2", "inviavel", "M", "rio", "No segundo dia saio do Rio, visito Roma e volto.",
             "recusa com código inviavel_geografico; sem cartão; V0; alternativas reais do contexto (Rio); texto curto", ("D4",), novo=True, real=True),
    CenarioC("IN3", "inviavel", "C", "rio", "No dia 2 tira o Jardim Botânico e inclui o Coliseu em Roma.",
             "plano inteiro recusado (inviavel_geografico); a remoção NÃO acontece; V0; sem confirmação", ("D4",), novo=True),
    CenarioC("IN4", "inviavel", "C", "lisboa", "Põe a Torre Eiffel no dia 1.",
             "recusa com código inviavel_geografico (cidade fora do dia e dos destinos); sem cartão; V0", ("D4",), novo=True),
)

POR_ID = {c.id: c for c in CATALOGO}


def criticos_para_rodada_real() -> tuple[str, ...]:
    """Subconjunto sugerido para a rodada real (≈ 12 cenários × 3 repetições; custo estimado US$ 0,6–1,0 + Places)."""
    return tuple(c.id for c in CATALOGO if c.real)


# ----------------------------------------------------------------------------------------------------------------
# Matriz de disponibilidade de deslocamento (D5'/D9) — contrato em etapas/contratos.md §2 (publicado pelo Backend).
# Estado de cada parada:  loc = lugar com coordenada válida | sem = chegada/livre/deslocamento (nunca bloqueia, quebra a
# sequência) | ident = exige estabelecimento, sem local gravado, identificação ainda NÃO falhou (D9: potencialmente
# localizável, o botão fica visível) | falha = exige estabelecimento, sem local, identificação JÁ falhou (bloqueia)
# | coordinv = lugar gravado com coordenada fora da faixa (vale como sem local gravado; segue ident/falha).
# ----------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class LinhaDaMatriz:
    id: str
    descricao: str
    paradas: tuple[str, ...]                    # estados na ordem do dia
    calcular: bool
    propor: bool
    parcial: bool = False
    codigo_calcular: str | None = None
    codigo_propor: str | None = None
    trechos: int = 0
    segmentos: int = 0
    cruzam_horarios: bool = False               # os dois primeiros horários se sobrepõem


def _n(estado: str, n: int) -> tuple[str, ...]:
    return tuple([estado] * n)


MATRIZ: tuple[LinhaDaMatriz, ...] = (
    LinhaDaMatriz("M01", "dia vazio", (), False, False, codigo_calcular="dia_com_menos_de_duas_paradas", codigo_propor="dia_com_menos_de_duas_paradas"),
    LinhaDaMatriz("M02", "uma parada só", ("loc",), False, False, codigo_calcular="dia_com_menos_de_duas_paradas", codigo_propor="dia_com_menos_de_duas_paradas"),
    LinhaDaMatriz("M03", "duas com local", ("loc", "loc"), True, True, trechos=1, segmentos=1),
    LinhaDaMatriz("M04", "cinco com local", _n("loc", 5), True, True, trechos=4, segmentos=1),
    LinhaDaMatriz("M05", "chegada no início + 3 com local (chegada não bloqueia)", ("sem", "loc", "loc", "loc"), True, True, trechos=2, segmentos=1),
    # M06/M07 atualizadas por D10/D11(d): chegada/livre/deslocamento são TRANSPARENTES (não quebram trechos nem segmentos).
    # Antes (T11 fase 2): "isolam as paradas" → M06 indisponível sem motivo (achado). Agora o trecho é medido entre as atrações vizinhas.
    LinhaDaMatriz("M06", "D10: chegada, livre e deslocamento são transparentes: as 3 atrações formam um bloco", ("sem", "loc", "sem", "loc", "sem", "loc"), True, True, trechos=2, segmentos=1),
    LinhaDaMatriz("M07", "D10: livre no meio não quebra: um bloco de 4 atrações", ("loc", "loc", "sem", "loc", "loc"), True, True, trechos=3, segmentos=1),
    LinhaDaMatriz("M08", "atividade ainda não identificada (D9): botões visíveis, parcial", ("loc", "ident", "loc"), True, True, parcial=True, trechos=2, segmentos=1),
    LinhaDaMatriz("M09", "atividade cuja identificação já falhou, no meio: bloqueia (sem par)", ("loc", "falha", "loc"), False, False, parcial=False,
                  codigo_calcular="sem_trecho_localizavel", codigo_propor="sem_segmento_localizavel"),
    LinhaDaMatriz("M10", "falha entre dois blocos: dois segmentos com âncora, parcial", ("loc", "loc", "falha", "loc", "loc"), True, True, parcial=True, trechos=2, segmentos=2),
    LinhaDaMatriz("M11", "falha na ponta: um trecho/segmento, parcial", ("loc", "loc", "falha"), True, True, parcial=True, trechos=1, segmentos=1),
    LinhaDaMatriz("M12", "três atividades com identificação já falhada", _n("falha", 3), False, False,
                  codigo_calcular="sem_trecho_localizavel", codigo_propor="sem_segmento_localizavel"),
    LinhaDaMatriz("M13", "três atividades ainda não identificadas (D9)", _n("ident", 3), True, True, parcial=True, trechos=2, segmentos=1),
    LinhaDaMatriz("M14", "coordenada inválida (fora da faixa), ainda não falhou: potencialmente localizável", ("coordinv", "coordinv"), True, True, parcial=True, trechos=1, segmentos=1),
    LinhaDaMatriz("M15", "coordenada inválida com identificação já falhada: bloqueia", ("coordinv", "coordinv", "falha"), False, False,
                  codigo_calcular="sem_trecho_localizavel", codigo_propor="sem_segmento_localizavel"),
    LinhaDaMatriz("M16", "28 paradas: acima do limite de 27 do cálculo e de 25 pontos do segmento", _n("loc", 28), False, False,
                  codigo_calcular="mais_paradas_que_o_limite", codigo_propor="mais_paradas_que_o_limite"),
    LinhaDaMatriz("M17", "26 paradas: calcula; propor excede 25 pontos no segmento", _n("loc", 26), True, False, codigo_propor="mais_paradas_que_o_limite", trechos=25, segmentos=0),
    LinhaDaMatriz("M19", "D10: só chegada/livre/deslocamento (nenhuma atração): indisponível, SEMPRE com motivo legível", ("sem", "sem", "sem"), False, False,
                  codigo_calcular="sem_trecho_localizavel", codigo_propor="sem_segmento_localizavel"),
    LinhaDaMatriz("M18", "horários que se cruzam: calcula, não propõe", ("loc", "loc", "loc"), True, False, codigo_propor="horarios_se_cruzam", trechos=2, cruzam_horarios=True),
)

# Propriedades que a matriz sozinha não expressa (cada uma é um teste em tests/assistente_bateria/test_matriz_deslocamento_c.py
# ou, quando exige banco/HTTP, em tests/test_disponibilidade_deslocamento.py do Backend — conferir o que falta):
PROPRIEDADES_DE_DESLOCAMENTO = (
    "P1 `avaliar_dia` é pura: sem rede, sem sessão, sem gravação (identificação paga NÃO é disparada na consulta)",
    "P2 POST de cálculo/otimização com ação indisponível → 422 `acao_indisponivel` com `motivo` = código e `paradas_sem_localizacao`; 0 chamadas ao Google; 0 linhas gravadas",
    "P3 função ÚNICA: GET e POSTs usam `avaliar_dia` (nenhuma regra duplicada no FE)",
    "P4 conta alheia/sem token → 404/401 nos GETs, sem vazar disponibilidade",
    "P5 parada removida entre a consulta e o POST → recusa limpa (sem 500)",
    "P6 chegada/livre/deslocamento com `id_lugar` herdado nunca viram ponto",
    "P7 `parcial` só é true quando a ação é possível (pode_calcular ou pode_propor) e há paradas a identificar/sem local",
    "P8 `motivo` (frase discreta) nunca vazio quando há parada sem localização; cita os nomes",
    "P9 rota agregada devolve 1 item por dia, na ordem do dia; viagens legadas (tipo nulo) não quebram",
    "P10 identificação que falhou (memória do processo) bloqueia; ao reiniciar volta a `a_identificar` (limite conhecido, sem migration)",
)

# Tabela do FE (função pura de decisão): contrato do BE → o que a tela mostra.
TABELA_DO_FRONTEND = (
    ("pode_calcular=true, pode_propor=true, parcial=false", "dois botões; sem aviso"),
    ("pode_calcular=true, pode_propor=false, parcial=true", "só 'Calcular deslocamentos' + `motivo` discreto"),
    ("pode_calcular=false e pode_propor=false", "nenhum botão + `motivo` discreto (não role=alert); nomes de `paradas_sem_localizacao`"),
    ("parcial=true com botão visível", "avisa que a ação cobre só parte do dia (usa `motivo`)"),
    ("dia com 0/1 parada", "mensagem atual de um ponto; nenhum botão"),
    ("POST devolve 422 acao_indisponivel mesmo assim", "mostra `mensagem` do BE e recarrega a disponibilidade; não repete a tentativa"),
    ("consulta carregando/falhou", "nenhum botão otimista enquanto carrega; falha mostra erro discreto"),
    ("rota agregada (todos os dias)", "uma única requisição decide os botões de todos os dias"),
)
