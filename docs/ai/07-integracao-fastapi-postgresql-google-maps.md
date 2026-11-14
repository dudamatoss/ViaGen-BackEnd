# Integração com FastAPI, PostgreSQL e Google Maps Platform

Atualização de 14 de novembro de 2026: `app/mapas/pontos.py` chama `places:autocomplete` para sugerir pontos turísticos e não grava. `app/mapas/cidades.py` continua no autocomplete de cidades de um país. `app/mapas/pesquisa.py` continua na busca textual e no detalhe do lugar escolhido. Não calcula rota e não altera D4. O uso previsto de Places, Geocoding e Routes continua descrito abaixo. A geração de rascunho já existe e está em [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md). O ciclo de vida cria o motor assíncrono e o descarta no desligamento. Não há pool de conexões ociosas: E2 e E3 mantêm uma conexão por uso, com `NullPool`.

## FastAPI

A documentação oficial define FastAPI sobre Pydantic e Starlette. Isso combina com o restante da arquitetura porque o mesmo modelo Pydantic pode validar o pedido HTTP e servir de schema para `responses.parse`.

Pontos da documentação que afetam o desenho:

- **Lifespan** abre e fecha recursos de processo antes da primeira requisição e no desligamento. A documentação do FastAPI cita um pool como exemplo. No ViaGen o ciclo de vida só prepara o motor com `NullPool`.
- **`Depends`** injeta clientes e configuração por requisição. Dependência com `yield` é o lugar de sessão de banco por pedido.
- **`BackgroundTasks`** roda trabalho depois da resposta. O guia cita e-mail e processamento que o cliente não precisa esperar. A documentação também deixa claro que a tarefa usa recursos próprios: a sessão de banco da requisição não deve ser reaproveitada dentro da tarefa.

`BackgroundTasks` não é fila durável. Se o processo morrer, a tarefa some. Gerar um roteiro com várias chamadas a modelo e mapas pode passar do tempo confortável de uma requisição HTTP. O frontend já tem texto de espera, mas ainda não tem contrato de processamento assíncrono.

Enquanto a geração for curta e o processo for único, uma requisição que espera o resultado é mais simples. Quando a geração precisar sobreviver a restart, o mecanismo adequado é um registro durável de trabalho no PostgreSQL e um executor que retome esse registro. Isso é decisão posterior, não uma tabela a criar agora. LangGraph com `PostgresSaver` resolve a retomada do grafo, e mesmo assim o pedido HTTP precisa de um identificador de trabalho que a aplicação controle.

O cliente OpenAI assíncrono existe no SDK. Um endpoint `async` que chame o cliente síncrono bloqueia o event loop. Quando houver implementação, a chamada ao modelo e ao Google deve usar cliente assíncrono, ou uma fila fora do event loop.

Configuração sensível entra por ambiente, no padrão que a referência do SDK Python mostra para `OPENAI_API_KEY`. `pydantic-settings` é a dependência oficial do FastAPI para isso e passou a ser usada na configuração da conexão, em `app/configuracao.py`.

## PostgreSQL

Papel previsto, sem modelo físico:

- roteiro versionado e seu estado de validação
- mensagens do assistente daquele roteiro
- ressalvas e erros estruturados da última validação
- Place IDs já resolvidos
- uso de tokens e custo estimado por operação, para o teto operacional
- preferências de viagem que o frontend já coleta e hoje só existem no cliente

O que não fazer neste momento:

- não criar tabela de negócio
- não misturar o futuro esquema do ViaGen com as tabelas que `PostgresSaver.setup()` criaria para o LangGraph
- não adotar pgvector enquanto RAG documental não for um requisito aprovado. Esta pesquisa não aprofundou o pgvector além de reconhecê-lo como extensão possível, e não há corpus que justifique a extensão

Checkpoints do LangGraph, se um dia forem aprovados, guardam estado do grafo. O roteiro que o produto exibe deve estar em tabelas da aplicação, porque a interface, a exclusão de conta e a auditoria não podem depender do formato interno do checkpointer.

Excluir a conta, já previsto na interface, terá de apagar roteiros, mensagens e estados de validação. O desenho desse apagamento fica para a modelagem autorizada.

## Google Maps Platform

Fontes: [Places API (New)](https://developers.google.com/maps/documentation/places/web-service/overview), [Place Details](https://developers.google.com/maps/documentation/places/web-service/place-details), [campos e SKUs](https://developers.google.com/maps/documentation/places/web-service/data-fields), [Geocoding](https://developers.google.com/maps/documentation/geocoding/overview) e [Routes](https://developers.google.com/maps/documentation/routes/overview).

| API | Função no ViaGen | Limite que muda o desenho |
| --- | --- | --- |
| Places API (New), Text Search e Place Details | Resolver nome de parada para Place ID e, se preciso, horário | Sem field mask a chamada falha. Cada campo tem SKU. Horário regular e corrente estão em Enterprise. Curinga `*` é desencorajado em produção |
| Geocoding API | Endereço estático para coordenada e Place ID, ou o inverso | A documentação posiciona a API para endereços definidos, não como busca ambígua de estabelecimento |
| Routes API, `computeRoutes` | Duração e distância entre paradas de um dia | Place ID é preferível a coordenada ou endereço. Até 25 waypoints intermediários. Acima de 10, o preço sobe |
| Routes API, `computeRouteMatrix` | Matriz entre várias origens e destinos | Até 625 elementos, origem vezes destino. Útil para escolher entre opções, não para validar um dia já ordenado |

A chave do Google fica só no backend. O frontend não deve recebê-la para estas chamadas de validação. Restrição de chave, cota e faturamento são configurados no projeto Google Cloud. Os números de preço do Google não foram copiados para cá porque a tabela muda por SKU e região; a regra estável é pedir o menor field mask que a validação usa.

Não é obrigatório usar o cliente legado `googlemaps` de Python. Places (New) e Routes são HTTP JSON. `httpx` já é a biblioteca HTTP do SDK da OpenAI. Um cliente oficial novo só deve entrar se a implementação mostrar ganho real sobre chamadas HTTP diretas.

Dados do Google têm atribuição e termos de uso. O texto exibido ao usuário e o tempo de cache de Place ID precisam respeitar esses termos. O prazo de cache não foi verificado a ponto de virar número nesta pesquisa; fica em aberto.

## Como os três se encontram

```text
FastAPI recebe o pedido já validado por Pydantic
  -> aplicação seleciona o modelo
  -> OpenAI devolve o candidato
  -> aplicação consulta Places e Routes
  -> PostgreSQL guarda somente a versão com estado final
  -> FastAPI devolve esse estado ao frontend
```

A ordem impede persistir candidato não validado como se fosse o roteiro corrente. Rascunho técnico pode existir para retomada, mas a leitura da interface usa a última versão aprovada.
