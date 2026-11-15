"""Pedido de geração de roteiro. Monta o texto e não chama o modelo."""

from app.ia.contexto import ContextoDaViagem
from app.ia.prompts.comum import DESCRICAO_DO_CANDIDATO, GERAR_ROTEIRO, PedidoPreparado, montar_pedido

INSTRUCOES_DE_ROTEIRO = f"""\
Tarefa: montar um candidato de roteiro para a viagem descrita nos dados.

- Considere todos os destinos informados, na ordem de ordem_do_destino.
- Respeite a data de início e a data de término.
- Quando cada destino tiver quantidade_de_dias e a soma for a duração da viagem, use esses dias em sequência: os primeiros dias ficam no primeiro destino, os seguintes no próximo, e assim por diante. Não redistribua essa permanência.
- Quando algum destino não tiver quantidade_de_dias, não invente quantos dias o usuário escolheu para cada cidade. Preencha a duração total da viagem e distribua as atividades na cidade do destino correspondente.
- Cada ponto em pontos é uma prioridade daquele destino. Inclua todos no período desse destino. Não leve um ponto para outra cidade.
- Se um ponto selecionado não couber, registre um aviso com problema ponto_nao_incluido e cite o nome do ponto na mensagem. Não o omita sem esse aviso.
- Pode sugerir atividades complementares quando ainda houver tempo e elas couberem nas preferências. Uma sugestão não é um lugar validado pelo Google.
- place_id e place_id_da_cidade identificam a seleção do usuário. Não são coordenada, não são UUID interno e não confirmam horário, preço nem distância.
- Use deslocamento e proximidade somente quando os dois lugares tiverem latitude e longitude nos dados. Não invente distância nem tempo de deslocamento.
- faixa_de_orcamento é o código da faixa. orcamento_por_pessoa, quando vier, é o valor em reais por pessoa, não o total da viagem e não deve ser multiplicado por quantidade_de_viajantes. Não invente preço de atividade, refeição ou deslocamento.
- Use estilo_de_viagem, interesses, destinos_que_quer_evitar, atracoes e observacoes para ritmo, tipo de atividade, descanso e sugestões complementares quando esses textos existirem.
- meio_de_locomocao é a preferência geral da viagem. Os códigos são carro, a_pe, bicicleta, transporte_publico, aplicativo_ou_taxi, moto e indeciso. Use o código informado em toda a viagem. Não peça de novo e não troque o meio de cada dia. Se uma atividade precisar de outro meio, diga isso no comentário da parada, sem apagar a preferência principal. indeciso ou valor ausente significa que o usuário não escolheu: não apresente outro código como se ele tivesse escolhido.
- Não há preferência gravada de evitar pedágio. Não aplique essa regra. Se as observações pedirem isso e o meio for carro, considere o pedido só como texto do usuário, sem tratar como cálculo de rota.
- Organize as atividades em uma sequência lógica e deixe espaço para alimentação e descanso quando o dia tiver duração.
- Evite atividade incompatível com o período disponível.
- Se um dado necessário estiver ausente, registre isso em informacoes_ausentes e não o invente.
- Preferência de perfil, lugar catalogado, proposta vigente, dias ou paradas ainda não gravados são esperados nesta primeira proposta. Não deixe o candidato vazio por causa deles e não os copie para informacoes_ausentes.
- Preencha todos os dias da viagem, com pelo menos uma parada em algum dia, usando o nome dos destinos informados.
- O objeto devolvido é um candidato para validação e conversão posterior em roteiro. Ele não publica proposta nem parada.
- Não trate reserva, preço, horário de funcionamento nem vaga como confirmados.

{DESCRICAO_DO_CANDIDATO}

Responda somente com um objeto JSON, sem texto fora dele, com os campos texto, candidato, informacoes_ausentes e avisos.
texto resume a proposta e lembra que ela depende de validação.
informacoes_ausentes lista o que faltou. avisos lista ressalvas para o usuário.\
"""

_PEDIDO = (
    "Monte o candidato de roteiro para os dados acima. "
    "Responda somente com o objeto JSON descrito nas instruções."
)


def montar_geracao(contexto: ContextoDaViagem) -> PedidoPreparado:
    """Prepara a geração a partir do recorte já autorizado. Não lê o banco."""

    return montar_pedido(
        GERAR_ROTEIRO,
        INSTRUCOES_DE_ROTEIRO,
        contexto,
        _PEDIDO,
    )
