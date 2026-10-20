# LangGraph

Fontes: [visão do Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [uso do Graph API](https://docs.langchain.com/oss/python/langgraph/use-graph-api), [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [memória](https://docs.langchain.com/oss/python/langgraph/add-memory) e a referência de `StateGraph.add_conditional_edges`. Consulta em 19 de outubro de 2026.

## Modelo de execução

LangGraph representa um fluxo como grafo.

- **Estado**: snapshot compartilhado. Em `StateGraph`, cada nó recebe o estado e devolve uma atualização parcial. Cada chave pode ter um reducer para combinar escritas.
- **Nós**: funções. Podem chamar um modelo ou executar código comum.
- **Arestas**: decidem o próximo nó. Há aresta fixa, aresta condicional, entrada fixa e entrada condicional.

A execução ocorre em super-steps. Se um nó tem várias saídas ao mesmo tempo, os destinos correm em paralelo naquele passo. A documentação pede um único mecanismo de roteamento por nó: aresta normal ou roteamento dinâmico. Misturar os dois faz os dois caminhos poderem executar.

`StateGraph` é um construtor. Só o grafo compilado oferece `invoke`, `stream` e as variantes assíncronas. `config_schema` está deprecado desde a v0.6.0 em favor de `context_schema`.

A aresta condicional recebe o estado e devolve o nome do próximo nó, uma sequência de nós, ou `END`. Sem anotação de retorno ou `path_map`, a visualização assume que a aresta pode ir a qualquer nó.

`Command` é a alternativa quando a mesma função atualiza estado e escolhe a rota.

Há também um agente pré-construído sobre esses primitivos. O tutorial de RAG com LangGraph mostra o caso em que o agente decide buscar ou responder. Para o ViaGen, esse agente livre é o padrão a evitar na geração: a checagem de mapas precisa estar numa aresta que o modelo não controle.

## Checkpoints

Um checkpointer grava um snapshot a cada super-step, agrupado por thread. Ao invocar o grafo é obrigatório passar `thread_id` em `configurable`. Sem esse identificador não há como retomar.

A documentação associa checkpoints a quatro capacidades:

- interrupção para aprovação humana
- memória da conversa dentro da thread
- time travel e bifurcação de um checkpoint anterior
- retomada após falha, sem refazer nós do mesmo super-step que já tiveram escrita pendente gravada

Modos de durabilidade, do menos ao mais durável:

- `exit`: grava ao sair, com melhor desempenho e sem recuperação no meio da execução
- `async`: grava enquanto o próximo passo segue, com risco se o processo cair
- `sync`: grava antes do próximo passo

Implementações documentadas:

| Pacote | Classe | Uso indicado na documentação |
| --- | --- | --- |
| `langgraph-checkpoint`, já acompanhado do LangGraph | `InMemorySaver` | Experimento. Perde o estado ao encerrar o processo |
| `langgraph-checkpoint-sqlite` | `SqliteSaver`, `AsyncSqliteSaver` | Experimento e fluxo local |
| `langgraph-checkpoint-postgres` | `PostgresSaver`, `AsyncPostgresSaver` | Produção |
| `langgraph-checkpoint-mongodb` | `MongoDBSaver` | Produção, se MongoDB for o banco |

O guia de memória exige `checkpointer.setup()` na primeira utilização do checkpointer Postgres. A instalação documentada pede `psycopg[binary,pool]`, `langgraph` e `langgraph-checkpoint-postgres`. O guia de checkpointers menciona a tabela `checkpoint_writes` e também cita Azure Cosmos DB. A página de memória cita ainda checkpointers Redis e Oracle. Essas estruturas são da biblioteca, não o modelo de negócio do ViaGen. A documentação também cita `DeltaChannel`, em beta a partir de `langgraph` 1.2, para guardar deltas em vez do estado inteiro. A API pode mudar.

Memória de longo prazo entre threads usa store, por exemplo `InMemoryStore` nos exemplos, separada do checkpointer. Preferências estáveis do viajante cabem melhor no banco da aplicação do que no estado volátil do grafo.

O tamanho do checkpoint cresce se cada passo guardar o roteiro completo e o histórico. A documentação alerta esse custo e oferece o canal de delta como mitigação ainda beta.

## Aplicabilidade ao ViaGen

O fluxo de roteiro é um grafo de verdade:

1. classificar a solicitação
2. gerar um candidato estruturado
3. validar forma e consistência
4. consultar mapas
5. seguir para aprovação, ressalva ou reparo
6. encerrar depois de um limite de reparos

Arestas condicionais expressam esse desvio sem pedir ao modelo que “lembre” de se validar. Checkpoint em Postgres permitiria retomar uma geração longa se o processo caísse. O frontend já mostra estado de espera em “Preparando roteiro...”, então a geração pode durar o bastante para isso importar.

Limitações para a decisão:

- LangGraph acrescenta `langgraph`, o checkpointer e, na prática, peças de `langchain-core`. É uma dependência de orquestração, não de modelo.
- O estado serializado pode conter dados pessoais e o roteiro inteiro. É dado da aplicação e precisa da mesma proteção do PostgreSQL.
- `InMemorySaver` não serve para mais de um processo nem para restart.
- O Agent Server da LangChain faz checkpoint automaticamente, mas introduz outro serviço hospedado. Não é necessário para usar a biblioteca.
- Um orquestrador Python pequeno também consegue encadear as mesmas etapas. A diferença é que checkpoints, retomada e interrupção teriam de ser escritos e testados aqui.

## Conclusão do estudo

LangGraph é a opção mais alinhada quando a geração precisar de retomada durável, reparo limitado e aprovação humana no meio do fluxo. Enquanto o fluxo for uma pipeline síncrona curta, o SDK da OpenAI mais funções Python explícitas cobrem o mesmo comportamento com menos dependências.

A recomendação é manter a pipeline explícita e só adotar LangGraph quando a retomada durável for requisito aprovado. Até lá, não instalar a biblioteca. Ver [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md).
