# Decisões arquiteturais

Status usados:

- **aprovada**: pode orientar implementação
- **recomendada**: proposta desta pesquisa, ainda bloqueada
- **adiada**: não entra na primeira versão
- **rejeitada para a primeira versão**: não adotar agora, mesmo que a biblioteca seja válida

Nenhuma decisão abaixo está **aprovada**. A implementação deve esperar a mudança explícita deste status.

## Recomendadas

### D1. Provedor e API

Usar a API da OpenAI pelo SDK oficial `openai`, pela Responses API. Chat Completions fica de fora porque o guia de reasoning informa que ela não faz function calling com GPT-6 Astra nem com GPT-6.1 Sol.

### D2. Seleção de modelo por regras

Selecionar modelo e `reasoning.effort` com as regras de [04-selecao-dinamica-de-modelos.md](04-selecao-dinamica-de-modelos.md). Não criar uma chamada de modelo só para escolher outro modelo. Não usar `reasoning.mode = pro` na primeira versão. Não usar Astra como padrão.

### D3. Candidato separado do roteiro publicado

O modelo devolve um candidato em Structured Outputs. O usuário só recebe estado `aprovado` ou `aprovado_com_ressalvas`, depois das camadas de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).

### D4. Mapas como fonte geográfica

Resolver paradas com Places API (New), usando Geocoding para endereço estático, e estimar deslocamento com Routes API `computeRoutes` por dia, preferindo Place ID. Pedir field mask mínima. Não tratar horário ausente como estabelecimento fechado.

### D5. Histórico na aplicação

Guardar mensagens e versões do roteiro no ViaGen. Enviar ao modelo uma janela, com `store: false`. Não usar Conversations API, Assistants API nem `previous_response_id` como memória do produto.

### D6. Orquestração explícita e pequena

Implementar gerar, validar e reparar como pipeline Python. O validador é código, não ferramenta opcional.

### D7. Dados mínimos no prompt

Enviar dados da viagem e preferências que alterem o roteiro. Não enviar e-mail, telefone nem segredo. Chaves só em ambiente.

### D8. Custo com teto

Limitar reparos, escalada de modelo, chamadas de ferramenta e orçamento diário. Registrar uso de tokens. Orçar pelo preço cheio e tratar cache como economia eventual.

## Adiadas

### D9. LangGraph

Adotar `langgraph` e `langgraph-checkpoint-postgres` somente se a retomada depois de queda do processo, a aprovação humana no meio da geração ou a bifurcação de checkpoint forem requisitos. Até lá, a pipeline de D6 permanece.

### D10. Agents SDK

Reavaliar se o turno de ferramentas de leitura ficar difícil de manter. A publicação do roteiro continua depois do validador.

### D11. RAG

Reavaliar para texto de ajuda do próprio ViaGen ou notas longas do usuário. Não usar RAG para provar lugar, horário ou deslocamento.

### D12. Fila durável

Reavaliar quando a geração não puder terminar dentro da requisição ou precisar sobreviver a restart. `BackgroundTasks` do FastAPI não cobre esse caso.

### D13. LangSmith ou outro tracing externo

Reavaliar junto com a decisão de privacidade. Log estruturado sem corpo de prompt é o ponto de partida.

### D14. Otimização automática da ordem das paradas

A Routes API documenta otimizar a ordem. Usar isso altera a proposta do modelo e fica para uma decisão de produto.

## Rejeitadas para a primeira versão

### D15. LangChain como camada obrigatória

O ganho documentado é portabilidade e RAG. Nenhum dos dois é requisito atual. O SDK oficial já cobre schema e ferramentas.

### D16. Crítico por segundo modelo

Um segundo LLM não verifica Place ID nem duração. A validação bloqueante é regra mais Google Maps.

### D17. Modelo único para todas as tarefas

A tabela de preços torna Astra inadequado para extração simples e Luna arriscado como gerador padrão antes de uma avaliação.

### D18. Exibir o candidato bruto

Inclui a resposta no estilo do mock atual, que confirma a alteração sem validar.

## Condição para virar aprovada

Uma decisão passa a **aprovada** quando houver aceite explícito nesta lista, com a data. Agentes não devem marcar aprovação por conta própria.
