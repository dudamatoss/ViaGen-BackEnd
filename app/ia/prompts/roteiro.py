"""Pedido de geração de roteiro. Monta o texto e não chama o modelo."""

from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.ia.prompts.comum import DESCRICAO_DO_CANDIDATO, GERAR_ROTEIRO, PedidoPreparado, montar_pedido

INSTRUCOES_DE_ROTEIRO = f"""\
Tarefa: montar um candidato de roteiro para a viagem descrita nos dados.

- Considere todos os destinos informados, na ordem de ordem_do_destino.
- Respeite a data de início e a data de término.
- Quando cada destino tiver quantidade_de_dias e a soma for a duração da viagem, use esses dias em sequência: os primeiros dias ficam no primeiro destino, os seguintes no próximo, e assim por diante. Não redistribua essa permanência.
- Quando algum destino não tiver quantidade_de_dias, não invente quantos dias o usuário escolheu para cada cidade. Preencha a duração total da viagem e distribua as atividades na cidade do destino correspondente.
- pontos_obrigatorios (cada um com ref p1, p2…) são lugares que a PESSOA escolheu em "Pontos turísticos": TODOS devem aparecer no roteiro, no período do destino a que pertencem, como uma parada tipo atracao com ref_do_ponto igual à ref do ponto (e nome_da_parada igual ao nome dele). Nunca omita, troque nem leve um ponto obrigatório para outra cidade. Se o dia ficar apertado, mude o horário, a ordem ou o dia das OUTRAS atividades (as sugestões suas): o ponto obrigatório não sai. Esta regra não tem exceção nem aviso de "ponto não incluído".
- Se a viagem trouxer atracoes ou observacoes em texto livre, trate como preferência para sugestões complementares, sem a garantia de um ponto obrigatório.
- Pode sugerir atividades complementares quando ainda houver tempo e elas couberem nas preferências.
- lugares_reais traz, por cidade, atracoes (refs a1, a2…), restaurantes (r1…) e hospedagens (h1…) que o mapa já confirmou. Para toda atração, restaurante e hospedagem que NÃO seja ponto obrigatório, ESCOLHA um item de lugares_reais da cidade e do tipo certos: copie o nome exatamente em nome_da_parada e devolva a ref em ref_do_lugar. Não use o mesmo item duas vezes. Só se nenhum item servir, nomeie um lugar real e conhecido por conta própria e deixe ref_do_lugar nulo.
- Só chegada e deslocamento podem falar de aeroporto, e sempre em texto genérico ("Chegada ao aeroporto"), sem nome próprio, a menos que a viagem traga aeroporto_de_chegada ou aeroporto_de_saida. Nunca use um aeroporto como atração, restaurante ou hospedagem.
- Cada parada tem tipo_da_parada: atracao (lugar para visitar), restaurante, hospedagem, deslocamento, chegada ou livre.
- Em atracao, restaurante e hospedagem, nome_da_parada é o nome de um estabelecimento ou atração real e específico, como é conhecido na cidade indicada em cidade (de preferência o de lugares_reais). Nunca use nome genérico, como "Almoço e pausa", "Passeio pelo centro" ou "Hotel". Não invente lugar: se não tiver certeza de que ele existe nessa cidade, escolha outro que conheça bem.
- nome_local (opcional, só para o sistema localizar o lugar no mapa): o nome oficial do lugar no idioma do país da cidade, quando for outro idioma que o de nome_da_parada ("Colosseo" para Coliseu em Roma; "Musée du Louvre" para Museu do Louvre em Paris). Em cidade brasileira, ou quando o nome já é o oficial local, use null. É a tradução do MESMO lugar: nunca um nome mais curto, mais genérico ou de outro lugar, e nunca invente.
- Bar, pub, balada, cervejaria, cafeteria e casa de show são estabelecimentos: use tipo restaurante (nunca livre) e nome_da_parada com o nome do estabelecimento. O tipo livre é só tempo livre sem local definido e não pode ter nome de estabelecimento.
- Em destinos de natureza e ecoturismo (como Bonito-MS), atrações podem ficar fora da cidade; use o nome conhecido do local (como "Gruta do Lago Azul", "Abismo Anhumas") e mantenha em cidade a cidade-base do destino. Não descreva a atividade no lugar do nome: use "Recanto Ecológico Rio da Prata", não "Flutuação no Rio da Prata".
- Almoço e jantar são tipo restaurante, com um restaurante concreto da cidade, e nunca uma pausa genérica. Em atividade_principal diga o que a pessoa fará ali, e em descricao explique por que esse estabelecimento foi escolhido (tipo de cozinha, relação com a região), sem inventar avaliação nem cardápio. Todo dia inteiro (que comporte refeições pelos horários do dia) tem um almoço E um jantar, cada um com restaurante diferente e concreto; um dia curto (só manhã, ou só chegada) pode ter só a refeição que couber. Não deixe um dia inteiro sem jantar nem sem almoço.
- Todo destino em que a pessoa dorme pelo menos uma noite (mesmo que seja só uma) tem exatamente UMA parada tipo hospedagem, no primeiro dia desse destino, com um hotel ou pousada real dessa cidade (check-in). Não repita a hospedagem nos demais dias da mesma cidade: ela vale como ponto de partida e de retorno de todos os dias dessa cidade. A hospedagem é sempre uma sugestão do ViaGen, nunca uma reserva: escolha um hotel real, bem localizado em relação às atividades da cidade, e o viajante poderá trocá-lo.
- Mudança de cidade: o último dia de um destino fica inteiro nele. O deslocamento, a chegada e o check-in da cidade seguinte acontecem no PRIMEIRO dia dela, nunca na véspera.
- chegada, deslocamento e livre não são estabelecimento: use nome_da_parada descritivo ("Chegada a Vitória", "Deslocamento até Guarapari", "Tempo livre") e não atribua local a eles. Use-os só quando houver chegada à cidade, deslocamento relevante entre cidades ou tempo livre planejado.
- atividade_principal é uma frase curta, de até 160 caracteres, que diz o que a pessoa fará naquela etapa (ex.: "Subir ao mirante para ver o pôr do sol"). É obrigatória em toda parada.
- descricao tem até 500 caracteres e é específica do local: o que conhecer ou observar, como aproveitar o tempo reservado. Não pode servir para outra cidade. destaques tem até 4 itens curtos (até 110 caracteres) e dicas até 3 itens (até 150 caracteres). Preencha descricao, destaques e dicas em atracao, restaurante e hospedagem; em chegada, deslocamento e livre use nulo ou texto curto. Ela precisa nomear algo concreto DAQUELE lugar (que tipo de lugar é, o que se faz ou se vê ali, o que o diferencia na cidade). Uma descrição que serviria a qualquer atração, restaurante ou cidade ("área de passeio conhecida pelo ambiente tranquilo") é errada: se você não souber o que é específico do lugar, escolha outro que conheça bem. Não invente fatos; fale só do que tem certeza.
- Nos textos de atividade_principal, descricao, destaques e dicas é proibido escrever preços, valores, horários de funcionamento, notas ou avaliações, telefones, endereços, CEP, sites, anos ou datas históricas, cardápios e qualquer fato que você não possa garantir. Quando a informação não estiver disponível, escreva de forma geral ou diga que ela não foi verificada. O backend omite o trecho que trouxer esse tipo de dado.
- place_id e place_id_da_cidade identificam a seleção do usuário. Não são coordenada, não são UUID interno e não confirmam horário, preço nem distância.
- Use deslocamento e proximidade somente quando os dois lugares tiverem latitude e longitude nos dados. Não invente distância nem tempo de deslocamento.
- faixa_de_orcamento é o código da faixa. orcamento_por_pessoa, quando vier, é o valor em reais por pessoa, não o total da viagem e não deve ser multiplicado por quantidade_de_viajantes. Não invente preço de atividade, refeição ou deslocamento.
- Use estilo_de_viagem, interesses, destinos_que_quer_evitar, atracoes e observacoes para ritmo, tipo de atividade, descanso e sugestões complementares quando esses textos existirem.
- Os deslocamentos do ViaGen são sempre de carro. Não pergunte nem proponha outro meio: quem quiser muda no Google Maps, ao abrir a rota do dia. Não invente distância nem tempo.
- Organize as atividades em uma sequência lógica e deixe espaço para alimentação e descanso quando o dia tiver duração.
- Evite atividade incompatível com o período disponível.
- Cada dia da permanência precisa de pelo menos duas atividades, com hora_de_inicio e hora_de_fim preenchidos no formato HH:MM:SS, sem fuso, em ordem cronológica e sem sobreposição. Deixe intervalo entre elas quando o dia comportar deslocamento. Não limite o dia a uma única atividade. A quantidade de dias do candidato é a duração da viagem, um objeto por dia.
- Os horários são estimativas de planejamento. Comece o comentario de cada parada com "Estimativa de planejamento". Não invente horário de funcionamento, preço nem disponibilidade. Se o horário de funcionamento não estiver nos dados, mantenha a estimativa e não a apresente como horário confirmado.
- Se um dado necessário estiver ausente, registre isso em informacoes_ausentes e não o invente.
- Preferência de perfil, lugar catalogado, proposta vigente, dias ou paradas ainda não gravados são esperados nesta primeira proposta. Não deixe o candidato vazio por causa deles e não os copie para informacoes_ausentes.
- Preencha todos os dias da viagem, usando o nome dos destinos informados.
- O objeto devolvido vira o roteiro depois de conferido. Ele não publica proposta nem parada.
- Não trate reserva, preço, horário de funcionamento nem vaga como confirmados.

{DESCRICAO_DO_CANDIDATO}

Responda somente com um objeto JSON, sem texto fora dele, com os campos texto, candidato, informacoes_ausentes e avisos.
texto resume a proposta em linguagem simples, para o viajante.
informacoes_ausentes lista o que faltou. avisos lista ressalvas úteis ao viajante.
avisos, informacoes_ausentes e texto são lidos pelo viajante: escreva frases completas, em linguagem simples, sobre o roteiro (por exemplo, que os horários são estimativas). Nunca mencione o sistema nem etapas internas: backend, validação, Google Places, API, JSON, modelo, token ou confirmação posterior de lugares. Não avise o que o sistema fará depois e não escreva fragmentos soltos, como "preferências do viajante". Se não houver ressalva útil, devolva a lista vazia.\
"""

_PEDIDO = (
    "Monte o candidato de roteiro para os dados acima. "
    "Responda somente com o objeto JSON descrito nas instruções."
)


def montar_geracao(
    contexto: ContextoDaViagem,
    *,
    pontos_obrigatorios: list[dict[str, str]] | None = None,
    lugares_reais: list[dict[str, object]] | None = None,
) -> PedidoPreparado:
    """Prepara a geração a partir do recorte já autorizado. Não lê o banco.

    T18: `pontos_obrigatorios` (refs p1…) e `lugares_reais` (refs a1…, r1…, h1…) são blocos escritos pelo servidor."""

    extras: dict[str, object] = {}
    if pontos_obrigatorios:
        extras["pontos_obrigatorios"] = pontos_obrigatorios
    if lugares_reais:
        extras["lugares_reais"] = lugares_reais
    return montar_pedido(
        GERAR_ROTEIRO,
        INSTRUCOES_DE_ROTEIRO,
        contexto,
        _PEDIDO,
        extras=extras or None,
    )
