"""Meio de deslocamento do ViaGen: sempre carro.

A preferência de locomoção (`viagens.meio_de_locomocao`) e a de evitar pedágio
(`viagens.evitar_pedagios`) foram descontinuadas na Tarefa 9. As colunas continuam no
banco, sem uso: nenhuma leitura delas decide o cálculo, então viagem antiga com valor
nulo, `indeciso`, `moto` ou qualquer outro código calcula em carro como as demais. Quem
quiser outro meio muda no próprio Google Maps, depois de abrir a rota do dia.
"""

TRANSPORTE_PADRAO = "carro"
