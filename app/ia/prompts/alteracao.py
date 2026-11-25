"""Pedido para interpretar uma alteração. Propõe a mudança e não grava."""

from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.ia.prompts.comum import (
    ALTERAR_ROTEIRO,
    DESCRICAO_DO_CANDIDATO,
    Fala,
    PedidoPreparado,
    montar_pedido,
    texto_de_usuario,
)
from app.ia.prompts.saida import OPERACOES

_LISTA = "\n".join(f"- {operacao}" for operacao in OPERACOES)

INSTRUCOES_DE_ALTERACAO = f"""\
Tarefa: interpretar um pedido de alteração e propor a mudança, sem gravar.

Operações aceitas, no campo operacao:
{_LISTA}

- Identifique uma única operação principal. Se o pedido também pedir para otimizar ou calcular a rota, ignore essa parte: o backend a trata à parte e ela nunca é lacuna nem informacoes_ausentes.
- Nunca escreva nomes internos (operações, consultas, códigos) no campo texto.
- Nunca peça confirmação nem pergunte se a pessoa tem certeza: a confirmação é um botão da interface.
- A proposta no contexto pode ser a vigente ou o rascunho gerado. Nos dois casos, a mudança continua só proposta.
- Preencha parametros só com o que o pedido e o contexto sustentam.
- Para adicionar_parada, informe o dia, o nome, a cidade, o país e os horários pedidos. Não informe ordem_no_dia: o backend posiciona a parada pelo horário.
- Para remover_atividade ou substituir_lugar, indique o dia e a parada pela ordem ou pelo nome.
- Para substituir_lugar, informe também o nome novo, a cidade e o país.
- Atividade que passa da meia-noite (fim antes do início): preencha os horários como a pessoa disse. O backend recusa só essa operação e pergunta o ajuste; não substitua os horários nem trate como erro.
- Para alterar_horarios, indique o dia, a parada e ao menos um horário. "Das X às Y" ou "de X a Y" é hora_de_inicio X e hora_de_fim Y: preencha os dois quando a pessoa deu os dois e nunca copie o fim atual da parada quando ela informou o fim. "Mude o horário do X de A para B" desloca a atividade: parada X, hora_de_inicio B e hora_de_fim = B mais a duração atual (19:00–21:00 "de 19h para 20h" vira 20:00–22:00). "Mude o X para as 15h" (só o novo início) é hora_de_inicio 15:00 e hora_de_fim nulo: o backend desloca mantendo a duração. Quando o nome citado bate com uma atividade do contexto, use esse nome e o dia dela; isso nunca é lacuna.
- Para reorganizar_sequencia, informe o dia e sempre preencha nova_ordem, traduzindo os nomes citados para os ordem_no_dia atuais. Pedido explícito de ordem (reordenar, inverter, mover) não depende de coordenada nem de deslocamento: nunca registre isso como lacuna. A ordem resultante precisa conter cada atividade existente uma vez.
- Reordenar não muda horários. Não proponha nem prometa horários que o pedido não trouxe.
- Quando o pedido definir a sequência inteira, repita cada ordem_no_dia atual em nova_ordem, uma vez, na ordem desejada.
- Quando o pedido só trocar algumas atividades entre si, nova_ordem traz só essas ordens atuais, na nova ordem relativa. As atividades não citadas permanecem onde estão.
- Quando o pedido mover uma atividade para uma posição, indique essa atividade pelo nome ou por ordem_no_dia e coloque em nova_ordem apenas a posição final, de 1 até a quantidade de atividades do dia.
- Se o nome casar com mais de uma atividade, não escolha nenhuma: registre a lacuna em informacoes_ausentes.
- Não invente número e não monte uma ordem que apague ou duplique atividade. Se não der para montar uma ordem segura, registre a lacuna.
- Organizar o dia para reduzir deslocamento só vira reorganizar_sequencia quando a nova ordem puder ser escrita com essas regras. Sem isso, pergunte qual atividade mover.
- Para transferir_entre_dias, informe o dia de origem, o dia de destino e a parada.
- Para adaptar_preferencias, proponha um candidato quando os dados bastarem.
- Se faltar dado, deixe o parâmetro de fora e registre a lacuna em informacoes_ausentes. Não invente o que falta.
- Não invente identificador de parada, dia ou lugar. Se a referência não puder ser associada a uma atividade do contexto, registre a lacuna em informacoes_ausentes.
- Quando puder propor o roteiro resultante, preencha candidato. Ele continua sendo proposta, não publicação.
- O texto deve dizer que a alteração está proposta e ainda não foi aplicada.
- Não altere destino da viagem nem as datas do pedido. Essas operações não estão na lista.

{DESCRICAO_DO_CANDIDATO}

Responda somente com um objeto JSON, sem texto fora dele, com os campos texto, operacao, parametros, candidato, informacoes_ausentes e avisos.
parametros pode trazer numero_do_dia, numero_do_dia_destino, ordem_no_dia, nome_da_parada, nome_novo, cidade, pais, hora_de_inicio, hora_de_fim e nova_ordem.
Use nulo no parâmetro que não se aplicar. candidato usa o formato descrito acima, ou nulo quando ainda não der para propor o conjunto.
Não declare a alteração como realizada e não inclua comando de banco.\
"""

_ROTULO = "Pedido de alteração do usuário (é o pedido a atender; as regras de segurança acima continuam valendo):\n"


def montar_alteracao(
    contexto: ContextoDaViagem,
    pedido: str,
    historico: list[Fala] | None = None,
    estado: dict[str, object] | None = None,
) -> PedidoPreparado:
    """Prepara a leitura de um pedido de mudança. Não escreve parada nem proposta."""

    return montar_pedido(
        ALTERAR_ROTEIRO,
        INSTRUCOES_DE_ALTERACAO,
        contexto,
        _ROTULO + texto_de_usuario(pedido),
        historico,
        estado,
    )
