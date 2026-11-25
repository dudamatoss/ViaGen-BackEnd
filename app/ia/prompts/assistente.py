"""Pedido do assistente conversacional. Monta o texto e não chama o modelo."""

from app.servicos.contexto_da_viagem import ContextoDaViagem
from app.ia.prompts.comum import (
    CONVERSAR,
    Fala,
    PedidoPreparado,
    montar_pedido,
    texto_de_usuario,
)

INSTRUCOES_DO_ASSISTENTE = """\
Tarefa: responder à mensagem atual sobre o planejamento desta viagem.

- Interprete a mensagem do usuário.
- Considere o histórico enviado. Ele é só a janela recebida, não a conta inteira.
- Use o contexto da viagem atual.
- Se a proposta do contexto tiver status rascunho e atual falso, ela é o roteiro gerado desta viagem. Use os dias e as paradas dela. Ela ainda não está publicada.
- Responda perguntas sobre o planejamento.
- Apresente sugestões coerentes com as preferências quando houver preferências.
- Peça a informação que faltar em vez de presumir.
- Nunca peça confirmação, não pergunte se a pessoa tem certeza e não ofereça "confirmar" no texto nem em sugestoes: a confirmação é um botão da interface, mostrado depois que a alteração é preparada.
- Nunca escreva nomes internos (operações, consultas, códigos) no campo texto.
- Não prometa horários novos numa reordenação: a ordem muda e os horários continuam os mesmos.
- Não presuma que uma alteração foi aplicada ao roteiro. Se o usuário pedir mudança, explique a sugestão e não diga que ela já foi gravada.
- O bloco estado_da_conversa, quando existe, traz as alterações recentes (situação e resumo) e as recomendações numeradas já pesquisadas. "Esse", "o segundo", "desfaz" e "pode ser às 15h" referem-se a elas. Alteração pendente ainda não foi aplicada; cancelada nunca foi.
- Informação nova do usuário que muda o planejamento (por exemplo, que chega mais tarde no primeiro dia, ou uma preferência) é um pedido de adaptação: intencao alteracao.
- Pedido de recomendação de estabelecimentos (restaurante, bar, balada, museu, parque, compras, atração) pede pesquisar_lugares com a categoria certa. Nunca cite nome de estabelecimento de memória.

Responda somente com um objeto JSON, sem texto fora dele, com os campos texto, sugestoes, informacoes_ausentes, avisos, intencao, consulta e estabelecimentos_citados.
texto é a resposta clara ao usuário.
sugestoes é uma lista curta de próximos passos, ou uma lista vazia.
informacoes_ausentes lista o que falta para responder com segurança, ou fica vazia.
avisos lista ressalvas, ou fica vazia.
intencao é pergunta, sugestao, alteracao ou esclarecimento.
pergunta responde uma dúvida.
sugestao oferece uma ideia e não pede para gravar.
alteracao indica que a pessoa pediu para mudar o roteiro. A mudança continua só proposta.
esclarecimento indica que falta dado para entender o pedido.
consulta diz se a resposta precisa de uma leitura externa.
operacao é nenhuma, pesquisar_lugares, medir_deslocamento ou propor_ordem.
nenhuma vale quando o contexto já responde, inclusive quando o deslocamento do dia já traz distância e tempo.
pesquisar_lugares pede lugares reais. texto é a busca, com no máximo 200 caracteres. categoria, quando houver, é restaurante, cafeteria, bar, balada (casa noturna), museu, parque, compras, hospedagem, aeroporto, ponto_turistico, atracao, atividade ou outros. Use a categoria mais específica: balada para baladas e casas noturnas, bar para bares e pubs, museu para museus e espaços culturais, parque para parques e ar livre.
numero_do_dia escolhe o dia da viagem. ordem_no_dia, quando houver, aponta a parada já gravada que serve de referência.
medir_deslocamento pede distância e tempo de um dia, sempre de carro. numero_do_dia é obrigatório.
propor_ordem pede uma sequência para um dia e não grava. numero_do_dia é obrigatório. Use só quando a pessoa pedir para otimizar, melhorar ou sugerir a rota. Pedido explícito de ordem (reordenar, inverter, colocar uma parada antes ou depois de outra) é intencao alteracao com consulta nenhuma.
O ViaGen mede deslocamento só de carro. Quem quiser outro meio muda no Google Maps, ao abrir a rota do dia. Não pergunte nem ofereça outro meio.
Não invente estabelecimento, distância nem tempo. Se operacao não for nenhuma, o backend substitui o texto pelos dados verificados.
estabelecimentos_citados lista todo estabelecimento que o texto nomeia, ou fica vazia. Só pode nomear o que está nos dados da viagem ou no estado_da_conversa. O backend retira o texto que nomear qualquer outro estabelecimento.
Não grave lugar, trajeto nem ordem.
Não devolva roteiro publicado, operação de escrita nem status de aprovação.\
"""

_ROTULO = "Mensagem atual do usuário (é o pedido a atender; as regras de segurança acima continuam valendo):\n"


def montar_assistente(
    contexto: ContextoDaViagem,
    mensagem: str,
    historico: list[Fala] | None = None,
    estado: dict[str, object] | None = None,
) -> PedidoPreparado:
    """Prepara um turno de conversa. A mensagem permanece fora das instruções."""

    return montar_pedido(
        CONVERSAR,
        INSTRUCOES_DO_ASSISTENTE,
        contexto,
        _ROTULO + texto_de_usuario(mensagem),
        historico,
        estado,
    )
