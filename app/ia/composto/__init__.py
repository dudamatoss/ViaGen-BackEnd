"""Plano composto: de uma lista de pedidos do modelo a um plano de N operações, validado inteiro.

O modelo pede (`propor_alteracao(operacoes[])`); aqui o backend **expande** os pedidos em operações
simples (as mesmas seis que o plano de uma operação já grava) e valida o conjunto:

- cada operação é planejada por `planejar_alteracao` sobre o **estado resultante da anterior** (um
  contexto em memória, atualizado com a mesma função `aplicar` da execução), então o plano que o cartão
  mostra é o que a execução fará;
- `ajustar_chegada`, `deslocar_a_partir_de` e `ajustar_ritmo` são instruções de alto nível: viram
  `alterar_horarios`, `transferir_entre_dias`, `remover_atividade` e `adicionar_parada`, com o motivo de
  cada uma no texto do cartão. **Nada é apagado sem estar no cartão**;
- a criação de lugar só vem de candidato verificado do Places (`lugar_ref`); o modelo não escolhe id;
- qualquer operação recusada recusa o plano todo, com a pergunta certa. Nada é gravado aqui.

O limite é de `MAXIMO_DE_OPERACOES` (8). A confirmação, a execução atômica e o 409 são os de sempre
(`servicos/confirmacao_de_alteracao.py`, `servicos/execucao_de_alteracao.py`).


Este módulo virou um pacote (Tarefa 14, Etapa 2) e o `__init__` não reexporta nada (Etapa 4): importe do
submódulo que define o nome.

- `tipos`: tipos, constantes e auxiliares de recusa/pergunta (`ItemDeOperacao`, `ResultadoDoPlano`, `_pergunta`...);
- `contexto_em_memoria`: o contexto atualizado a cada operação (`aplicar_ao_contexto`);
- `expansoes`: instruções de alto nível → operações simples;
- `horarios`, `linguagem`, `escopo`: horários e períodos, leitura de texto livre, guardas de escopo;
- `hospedagem`: hotel nomeado/escolhido da lista, aeroportos e chegada;
- `planejamento`: `planejar_operacoes`, o ponto de entrada.
"""
