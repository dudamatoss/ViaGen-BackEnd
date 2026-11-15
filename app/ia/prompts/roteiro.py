"""Pedido de geração de roteiro. Monta o texto e não chama o modelo."""

from app.ia.contexto import ContextoDaViagem
from app.ia.prompts.comum import DESCRICAO_DO_CANDIDATO, GERAR_ROTEIRO, PedidoPreparado, montar_pedido

INSTRUCOES_DE_ROTEIRO = f"""\
Tarefa: montar um candidato de roteiro para a viagem descrita nos dados.

- Considere todos os destinos informados.
- Respeite a data de início e a data de término.
- Distribua as atividades entre os dias disponíveis.
- Considere preferências, orçamento e estilo de viagem quando esses dados existirem.
- Organize as atividades em uma sequência lógica.
- Use deslocamento e proximidade somente quando os dados trouxerem essa informação. Não invente distância nem tempo.
- Evite atividade incompatível com o período disponível.
- Se um dado necessário estiver ausente, registre isso em informacoes_ausentes e não o invente.
- Preferência, lugar catalogado, proposta vigente, dias ou paradas ainda não gravados são esperados nesta primeira proposta. Não deixe o candidato vazio por causa deles e não os copie para informacoes_ausentes.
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
