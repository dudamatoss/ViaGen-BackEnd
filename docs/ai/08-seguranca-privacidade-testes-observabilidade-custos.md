# Segurança, privacidade, testes, observabilidade e custos

Nenhuma destas práticas foi implementada por completo. Elas são requisitos para a fase de código.

Atualização de 4 de novembro de 2026: `app/ia/prompts/` separa a instrução de sistema do texto do usuário e recusa forma inválida. A geração de rascunho, o turno do assistente e a leitura de alteração chamam o provedor pelo cliente único, com `store` falso, e não gravam o prompt. A leitura não executa a alteração. O restante desta página continua sem implementação.

## Dados que o ViaGen já pretende tratar

Pelo frontend, uma geração pode incluir origem, destinos, datas, quantidade de viajantes, orçamento, atrações, observações livres e preferências de viagem. O perfil também tem nome, e-mail, telefone e país. Observações livres podem conter dado sensível que o usuário escreveu por conta própria.

Princípio: cada chamada ao modelo e ao Google recebe o menor conjunto que a tarefa usa. E-mail, telefone e identificador interno não entram no prompt do roteiro.

## Provedor de modelo

Conforme o guia de dados da OpenAI, consultado em 19 de outubro de 2026:

- conteúdo da API não é usado para treino sem opt-in
- logs de abuso podem reter conteúdo por até 30 dias
- Responses armazena estado de aplicação por 30 dias se `store` não for desligado
- Conversations, Assistants, threads, vector stores, files e batches não são elegíveis a Zero Data Retention e guardam estado até a exclusão
- Zero Data Retention e Modified Abuse Monitoring dependem de aprovação da OpenAI e mudam o comportamento de `store`
- ferramenta de MCP remoto e outros serviços de terceiros seguem a retenção desses serviços
- prompt caching pode guardar tensores criptografados em GPU por até 24 horas

Recomendação operacional, ainda não aprovada como configuração:

- `store: false` nas chamadas de geração, de assistente e de leitura de alteração
- não usar Conversations API nem Assistants API como memória do produto
- não ativar opt-in de treino
- decidir explicitamente se a conta precisa de Zero Data Retention antes de produção
- tratar Google Maps como terceiro: o nome do lugar e a região saem do ViaGen para o Google

Chaves:

- `OPENAI_API_KEY` e a chave do Google só em ambiente ou cofre
- nenhum exemplo de código, teste ou documento deve conter chave real
- a chave do Google das chamadas de validação não vai para o navegador

## Abuso e injeção

O usuário controla observações, atrações e mensagens do assistente. Nome de lugar devolvido pelo Google também é texto externo.

- Esse texto não vira instrução de sistema.
- Esse texto não escolhe o estado `aprovado`.
- Ferramentas não aceitam SQL, caminho de arquivo nem código.
- Há teto de chamadas de ferramenta, de reparos e de tokens de saída.
- Há limite por usuário para geração e para mensagens do assistente, para conter custo e abuso.
- Recusa do modelo é um resultado normal, não um erro para contornar com um prompt mais agressivo.

O roteiro bloqueado não é embelezado por outro modelo para “ficar apresentável”.

## Testes

Quando a implementação existir, separar três níveis:

| Nível | O que executa | O que não executa |
| --- | --- | --- |
| Unidade | Regras de seleção de modelo, schema, fidelidade ao pedido, decisão de estado a partir de respostas gravadas | Rede, OpenAI e Google |
| Contrato dos clientes | Serialização do schema e da máscara de campos contra exemplos oficiais fixados no teste | Conta real, salvo um teste manual isolado |
| Avaliação offline | Conjunto pequeno de pedidos com resultado esperado de validação | Batch da OpenAI só quando o custo for aceito. O guia de Batch cita avaliação como caso de uso e prazo de até 24 horas |

Teste que chama modelo pago não entra na suíte padrão. Resposta de modelo não é snapshot frágil de texto livre; o assert é sobre estado de validação, Place ID esperado nos fixtures e obediência aos tetos.

Ainda não há conjunto de avaliação. Criá-lo faz parte de uma tarefa futura, com casos de um destino, vários destinos, lugar inexistente, horário fechado e deslocamento impossível.

## Observabilidade

Registrar por operação:

- identificador da operação e do roteiro
- modelo, esforço, modo e nível de serviço efetivo
- tokens de entrada, entrada em cache e saída, a partir do campo de uso da resposta
- latência
- quantidade de chamadas ao Google e quais APIs, sem gravar a chave
- estado final da validação e códigos de falha
- custo estimado com a tabela vigente

Não registrar por padrão o prompt completo, as observações ou o corpo integral do roteiro em log de aplicação. Esses campos são conteúdo do usuário. Se um ambiente de desenvolvimento precisar do corpo para depurar, isso deve ser opt-in local e ficar de fora de produção.

LangSmith é o tracing recomendado pela documentação do LangChain e do LangGraph. Usá-lo envia o traço, frequentemente com conteúdo, a mais um processador. Só faz sentido se LangGraph for adotado e se essa saída de dados for aprovada. Até lá, logs estruturados da própria API e o uso devolvido pela OpenAI são suficientes.

Métricas mínimas de operação: custo por roteiro aprovado, taxa de bloqueio, taxa de reparo, latência até o estado final e erros 429 ou indisponibilidade Flex, se Flex vier a ser usado.

## Custos

Fontes de custo já identificadas:

- tokens de entrada e saída, com preço muito diferente entre Luna, Sol e Astra
- esforço omitido, que cai em `medium` nos modelos GPT-6 citados pelo guia de reasoning
- `reasoning.mode = pro`
- reparos e escalada de modelo
- Places por campo, com horário em SKU mais caro
- Routes, mais cara acima de 10 waypoints intermediários
- cache de prompt como economia possível, não como premissa do orçamento

Controles recomendados:

- política de [04-selecao-dinamica-de-modelos.md](04-selecao-dinamica-de-modelos.md)
- field mask mínima
- validação por dia
- teto de reparos e de ferramentas
- orçamento diário da aplicação que passa a recusar geração nova ao ser atingido
- Batch apenas para avaliação, nunca para o pedido interativo
- revisar a página de preços antes de publicar uma estimativa ao usuário

Nenhuma estimativa em reais por roteiro foi calculada. Falta a aprovação dos tetos, o tamanho médio do prompt e a tabela vigente no dia da implementação.
