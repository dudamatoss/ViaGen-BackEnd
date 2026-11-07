# Comparação de bibliotecas

Recorte de 19 de outubro de 2026. Nenhuma biblioteca foi instalada. A comparação usa a documentação oficial citada em [11-referencias-oficiais.md](11-referencias-oficiais.md) e o formato do produto já visível no frontend.

## O que o ViaGen precisa da biblioteca

- chamada de modelo com schema estrito
- ferramentas de leitura para mapas
- escolha explícita de modelo e de esforço
- uma etapa de validação que o modelo não possa pular
- histórico sob controle da aplicação
- o mínimo de serviços extras

Não é requisito da primeira versão: trocar de provedor, indexar documentos, vários agentes especialistas, nem um servidor de agentes hospedado.

## Quadro

| Opção | O que cobre bem | Limite visto na documentação | Dependências | Encaixe no ViaGen |
| --- | --- | --- | --- | --- |
| SDK `openai` | Responses, `responses.parse`, ferramentas, uso de tokens, clientes síncrono e assíncrono, Python 3.9+ | Não traz orquestração, banco nem mapas. Não escolhe modelo sozinho | O pacote oficial e `httpx`, já usado por ele. Pydantic entra pelo auxiliar de parse e pelo FastAPI | Base recomendada |
| Agents SDK da OpenAI | Loop de ferramentas, handoffs, sessões, aprovações | O loop termina quando o modelo responde. Validação só é obrigatória se estiver fora do loop. Sessões de exemplo não são o banco do produto | Pacote `agents`, acoplado à OpenAI | Útil mais tarde para o turno de leitura. Não substitui o validador |
| LangChain | Ferramentas, schema portável entre provedores, loaders, retrievers e RAG em 2 passos ou agentic | `create_agent` esconde o fluxo. RAG não verifica mapa. LangSmith é outro destino de dados | `langchain` e integrações por provedor ou vetor | Não recomendado na primeira versão |
| LangGraph | Estado, aresta condicional, paralelo, checkpoint, retomada, interrupção humana | Checkpointer de produção é pacote à parte. O estado pode duplicar o roteiro. `DeltaChannel` está em beta. Agent Server é serviço opcional | `langgraph`, checkpointer e peças associadas do ecossistema | Recomendado só quando retomada durável for requisito |
| Pipeline Python própria | A mesma sequência de gerar, validar e reparar, com tetos visíveis no código | Checkpoints, time travel e interrupção teriam de ser escritos aqui | Só as bibliotecas já escolhidas | Recomendada para começar |
| Cliente Python legado do Google Maps | Atalho para APIs antigas de mapas | A validação alvo usa Places API (New) e Routes API em HTTP | Mais um cliente | Sem ganho obrigatório. `httpx` alcança as APIs documentadas |
| pgvector ou vector store do LangChain | Busca semântica em texto próprio | Não prova existência de lugar nem duração de deslocamento | Extensão e pipeline de ingestão | Adiar até haver corpus do próprio produto |

## Escolhas que se confundem com facilidade

**Saída estruturada.** O SDK oficial e o LangChain chegam a um objeto Pydantic. Com um único provedor, o caminho `responses.parse` evita a estratégia `ProviderStrategy` / `ToolStrategy`. LangChain passa a valer se a troca de provedor for aprovada.

**Agente.** Um agente que decide todas as ferramentas é adequado a pesquisa aberta. O roteiro do ViaGen tem uma checagem obrigatória. Aresta condicional ou um `if` no código expressam isso melhor do que uma ferramenta chamada `validar`, que o modelo pode não usar.

**Memória.** Thread de LangGraph, `previous_response_id`, Conversations API e tabela da aplicação resolvem problemas diferentes. Só a tabela da aplicação atende exclusão de conta, troca de modelo e `store: false` ao mesmo tempo.

**RAG e Google Maps.** Os dois trazem conhecimento externo. Maps devolve Place ID, horário e duração com semântica conhecida. RAG devolve texto parecido. Para paradas e deslocamento, Maps é a fonte. RAG fica para documentação do produto, se um dia existir.

## Conjunto mínimo recomendado

Quando a implementação for autorizada, o conjunto inicial é:

- Python 3.12, decidido em E1. O SDK `openai` 3.45.0, consultado em 4 de novembro de 2026, pede Python 3.10 ou superior. O texto de 19 de outubro citava 3.9. O FastAPI e o psycopg atuais pedem 3.10 ou superior
- `openai`
- Pydantic, também exigido pelo FastAPI
- FastAPI, quando houver API
- PostgreSQL, quando a modelagem for autorizada
- `httpx` para Places API (New) e Routes API

Fora desse conjunto até nova decisão: `langchain`, `langgraph`, `langgraph-checkpoint-postgres`, Agents SDK, cliente Google legado, framework de vetor e LangSmith.

FastAPI, Uvicorn e o driver psycopg 3 foram instalados na preparação do ambiente, pela decisão E1 e E2. O SQLAlchemy 2.1.6 entrou depois, pela decisão E3, só como infraestrutura de persistência. Em 4 de novembro de 2026, a etapa 107 instalou `openai` 3.45.0 para o cliente de verificação. O pacote passou a depender de `httpx2`, não do `httpx` citado em 19 de outubro. A etapa 114 instalou `httpx` 0.28.1 para o cliente em `app/mapas/`, sem chamada de Places ou Routes. LangChain, LangGraph e o Agents SDK continuam fora.
