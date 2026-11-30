# Base de conhecimento de IA do ViaGen

Esta pasta é a fonte persistente sobre inteligência artificial do backend. Ela existe para que um agente novo continue o trabalho sem depender do histórico de uma conversa.

Pesquisa original: 19 de outubro de 2026. Consolidação dos estudos neste arquivo: 25 de novembro de 2026. Preços, identificadores de modelo e SKUs do Google mudam; reler as páginas oficiais antes de copiar qualquer número para configuração.

## Índice

| Documento | Conteúdo |
| --- | --- |
| Este README | Regras de uso, política de modelos, SDK da OpenAI, FastAPI, PostgreSQL e Google Maps, segurança, bibliotecas, referências e questões abertas |
| [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md) | Candidato do modelo, camadas de validação, ressalvas, reparo e estados do roteiro |
| [06-assistente-contexto-historico-ferramentas.md](06-assistente-contexto-historico-ferramentas.md) | Assistente: histórico na aplicação, ferramentas de leitura, turno único, plano composto, escopo |
| [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md) | Decisões D1 a D18 e E1 a E3, com status. Fonte única de status |
| [14-busca-web-do-assistente.md](14-busca-web-do-assistente.md) | Busca na web do assistente (Tarefa 16, D1): flag desligada, chamada isolada, fontes, custo e limites |
| [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md) | Como a OpenAI se encaixa no backend: cliente, contexto, prompts, geração, turno, alteração, execução |

Documentação vizinha: `docs/integracao-google-maps.md` (mapas), `docs/limites.md` (prazos e limites), `docs/integracao-frontend.md` (contrato com o frontend), `docs/database/` (banco) e `db/README.md` (scripts SQL).

## Regras de uso desta base

1. Separe o que o código já faz do que o texto apenas recomenda. Em caso de conflito, o código vence: confira `app/ia/`, `app/mapas/`, `app/servicos/` e `app/configuracao.py`.
2. Siga somente decisões com status **aprovada** em [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md). Hoje só E1, E2 e E3 estão aprovadas. D1 a D18 continuam recomendadas, adiadas ou rejeitadas, e as etapas implementadas nunca mudaram esse status. Agentes não marcam aprovação por conta própria.
3. Se a escolha depende de uma questão da seção [Questões em aberto](#questões-em-aberto), pare e peça aprovação.
4. Ao alterar uma decisão, atualize o documento correspondente e a data.
5. Esta documentação não autoriza, por si, mudança de banco nem de frontend.

## Política de modelos

### Em vigor no código

Há um único modelo, definido pela variável `OPENAI_MODEL` (sem valor no repositório). Não há seleção por complexidade, nem `reasoning.effort`, `reasoning.mode` ou `service_tier` no código (nenhuma ocorrência em `app/`). Modelo vazio recusa a chamada com `modelo_ausente`. O prazo é `OPENAI_TIMEOUT` (1 a 600 s, padrão 30); a geração do roteiro e a leitura da alteração usam o maior valor entre esse e 180 s (`app/configuracao.py`, `PRAZO_MINIMO_DA_GERACAO`). Todas as chamadas usam `store=False` e `max_retries=0` (`app/ia/cliente.py`). Tetos técnicos de saída: 24576 tokens na geração, no assistente e na alteração; 6144 no turno com ferramentas. São teto para perceber truncamento, não de custo. `custo_dolar` fica nulo: não há tabela de preços confiável no projeto. `chamadas_ia` grava contagens de tokens.

### Política recomendada, não implementada (D2, D8, D17)

Três alavancas independentes: identificador do modelo (maior salto de custo), `reasoning.effort` (fixar em toda chamada, porque omitir cai em `medium`) e `reasoning.mode` (`standard`; `pro` só depois de avaliação). Flex e Batch ficam fora de resposta interativa; Batch só serve avaliação offline. Subir de modelo custa mais do que subir um degrau de esforço, então a política tenta o degrau menor primeiro.

A classificação de complexidade deve ser por regras sobre campos que o formulário já traz, não por outra chamada de modelo. Sinais: quantidade de destinos, dias, restrições, tamanho da observação, número de reparos já feitos e intenção do assistente. Limiares propostos (dependem das questões 8 a 11): duração acima de 10 dias, mais de um destino, observação acima de 800 caracteres, duas ou mais restrições, qualquer falha anterior de validação.

| Tarefa | Modelo da faixa | Esforço |
| --- | --- | --- |
| Apoio (extrair destinos, resumir, classificar intenção) | `gpt-6-luna` | O menor que o modelo aceitar, confirmando antes |
| Geração padrão (um destino, até 10 dias, uma restrição) | `gpt-6.1-sol` | `low`; `medium` se a validação falhar uma vez |
| Geração complexa e segunda falha | `gpt-6-astra` | `medium`; `high` só no reparo depois de `medium` falhar |
| Assistente, pedido pontual | `gpt-6.1-sol` | `low` |
| Assistente, replanejar ou texto ambíguo | Mesma rota da geração complexa | idem |

Fora da primeira versão: `xhigh`, `max` e `reasoning.mode = pro`. Astra não aceita `none`; Sol não aceita `none` nem `minimal`; Sol e Luna usam `medium` quando o esforço é omitido.

Tetos propostos: no máximo duas regenerações por solicitação, uma escalada de Sol para Astra, interromper com estado bloqueado quando o teto acabar, nunca Astra como padrão da conta, nunca Batch ou Flex na resposta que o usuário espera, registrar modelo, esforço, modo, tokens e resultado da validação em toda chamada. Reparos sobem ou permanecem; nunca descem para Luna. Não enviar a mesma geração a dois modelos, salvo avaliação offline. Para evoluir a regra, medir por faixa: aprovação na primeira tentativa, reparos, latência, custo mediano e pior caso, e erros que passaram da validação automática.

Preços de 19 de outubro de 2026, por 1 milhão de tokens, contexto curto: Astra US$ 10,00 de entrada, US$ 1,00 em cache e US$ 50,00 de saída; Sol US$ 2,00, US$ 0,10 e US$ 10,00; Luna US$ 0,10, US$ 0,01 e US$ 0,50. Astra custa cerca de cinco vezes Sol e cem vezes Luna na entrada. Não são tarifa permanente; releia a tabela oficial.

## SDK da OpenAI e saída estruturada

- O modelo gera a continuação plausível de um contexto: serve para organizar preferências, redigir descrições e propor ajustes, não como fonte de verdade sobre existência de lugar, horário, deslocamento ou preço. Tem data de corte de treino, pode citar lugar verossímil que não existe ou que está em outra cidade, e saída estruturada garante forma, não fato. Por isso geração e validação são etapas separadas ([05](05-geracao-e-validacao-de-roteiros.md)).
- Pacote `openai==3.45.0` (`requirements.txt`), Python 3.10 ou superior, cliente assíncrono `AsyncOpenAI`. A instalação puxou `httpx2`; o `httpx` 0.28.1 do projeto é separado e serve ao cliente de mapas.
- **Responses API** é a escolha (D1). Chat Completions fica de fora porque o guia de reasoning informa que ela não faz function calling com GPT-6 Astra nem com GPT-6.1 Sol. Ferramentas, saída estruturada e continuidade estão na Responses.
- Saída estruturada usa `text.format` com JSON Schema estrito. `responses.parse(..., text_format=ModeloPydantic)` devolve `output_parsed`. O assistente usa `responses.with_raw_response.create` com `type_to_text_format_param` (símbolo privado do SDK, travado em `openai==3.45.0`) para acessar a resposta crua. Schema estrito garante forma, não fato. Recusa e texto fora do schema não viram roteiro.
- Subconjunto de schema: string, number, boolean, integer, object, array, enum e `anyOf`; objeto raiz precisa ser objeto; em modo estrito, `additionalProperties: false` e todos os campos em `required`; campo opcional como união com `null`. Limites de tamanho de texto ficam no backend, não no schema enviado, para não descartar a resposta inteira por poucos caracteres.
- Function calling e `text.format` têm papéis distintos: ferramentas consultam sistemas; o resultado final tem forma fixa.
- Erros do SDK mapeados em `app/ia/erros.py` (401 e 403, prazo, 429, 500 ou mais, sem conexão, resposta inesperada). A mensagem é fixa; o log registra tipo, status e id do pedido, nunca chave nem corpo.
- Retenção: dados da API não treinam modelo sem opt-in. Logs de abuso podem guardar conteúdo por até 30 dias. Em `/v1/responses`, o estado fica 30 dias quando `store` é o padrão. Zero Data Retention, se aprovado, força `store=false`. Conversations API não é elegível a ZDR. Prompt caching pode guardar tensores criptografados em GPU por até 24 horas. O ViaGen usa `store=False` e histórico próprio (D5). A variável `OPENAI_RACIOCINIO_CIFRADO` (padrão ligada) pede `reasoning.encrypted_content` no turno com ferramentas, para devolver o raciocínio ao modelo com `store=false`; desligue só para modelo que não raciocina.
- Prompt caching reaproveita prefixo idêntico: instruções fixas e schema primeiro, dados da viagem depois, histórico no fim. Não é garantia; orçar pelo preço cheio.
- O SDK não escolhe modelo sozinho. A política fica na aplicação.

## FastAPI, PostgreSQL e Google Maps

### FastAPI

- Sobre Pydantic e Starlette: o mesmo modelo valida o pedido HTTP e serve de schema para `responses.parse`.
- `lifespan` prepara o motor assíncrono (`app/main.py`) e o descarta no desligamento. `Depends` injeta sessão e configuração. A geração de roteiro usa uma fábrica própria para que a espera da OpenAI fique fora da sessão de banco.
- `BackgroundTasks` não é fila durável (processo morre, tarefa some). A geração hoje espera dentro da requisição; fila durável continua adiada em D12 e nas questões 7 e 23.
- Um endpoint `async` que chama cliente síncrono bloqueia o laço de eventos; use clientes assíncronos.
- Configuração sensível entra por ambiente com `pydantic-settings` (`app/configuracao.py`).

### PostgreSQL

- Driver `psycopg` 3 (E2) e SQLAlchemy 2.1 assíncrono (E3), com `NullPool`: cada uso abre e fecha uma conexão (`app/persistencia.py`). `Base.metadata.create_all()` não é chamado; o esquema está em `db/esquema.sql`, com scripts incrementais em `db/migracoes/`. A ferramenta de migração segue em aberto (questão 25).
- O roteiro exibido, as mensagens e as validações vivem em tabelas da aplicação, nunca no estado interno de um orquestrador de terceiros. Excluir a conta apaga roteiros, mensagens e gerações pela cascata.
- pgvector e RAG documental não são requisito (D11).

### Google Maps Platform

Detalhes de implementação em `docs/integracao-google-maps.md`. Resumo técnico:

| API | Função | Limite que molda o desenho |
| --- | --- | --- |
| Places API (New), Text Search, Details e Autocomplete | Resolver nome de parada, cidade ou ponto para Place ID | Sem field mask a chamada falha. Cada campo tem SKU. Horário regular e corrente estão em Enterprise. Curinga `*` é desencorajado |
| Geocoding | Endereço estático para coordenada | Não é busca ambígua de estabelecimento. O backend não o chama hoje |
| Routes `computeRoutes` | Duração e distância entre paradas consecutivas | Place ID é preferível. Até 25 waypoints intermediários; acima de 10 o preço sobe |
| Routes `computeRouteMatrix` | Comparar ordens de um dia | Até 625 elementos (origem vezes destino) |

Cliente HTTP único em `app/mapas/` (`cliente.py`, `pesquisa.py`, `pontos.py`, `cidades.py`, `deslocamento.py`, `matriz.py`, `ordem.py`, `identificacao.py`), sempre com `X-Goog-FieldMask` mínimo. A chave fica só no backend. Cada requisição real ao Google passa por `app/mapas/uso.py` (cota por usuário). Deslocamentos são sempre de carro desde 18 de novembro de 2026. Atribuição e prazo de cache de Place ID seguem os termos do Google; o prazo não foi verificado (questão 17).

### Como os três se encontram

```text
FastAPI recebe o pedido validado por Pydantic
  -> OpenAI devolve o candidato
  -> aplicação consulta Places e Routes
  -> PostgreSQL guarda; o rascunho nunca vira vigente sem validação
  -> FastAPI devolve o estado ao frontend
```

## Segurança, privacidade, testes, observabilidade e custos

**Dados no prompt.** Cada chamada recebe o menor conjunto que a tarefa usa. E-mail, telefone, senha, hash, `id_do_usuario`, `id_google` e UUID internos não entram. O Place ID do questionário entra como `place_id` e `place_id_da_cidade`. Chaves só em ambiente ou cofre; nenhum exemplo, teste ou documento contém chave real. A chave do Google não vai ao navegador. Google Maps é terceiro: nome do lugar e região saem do ViaGen.

**Injeção e abuso.** Observações, atrações, mensagens do assistente e nomes devolvidos pelo Google são texto externo: não viram instrução de sistema, não escolhem o estado `aprovado`, e ferramentas não aceitam SQL, caminho nem código. Há teto de ferramentas (6 por turno, 2 pesquisas), de rodadas (4 por turno) e de reparos. O modelo nunca recebe identificador do banco nem `place_id` nas ferramentas: refere candidatos por `ref`. Recusa do modelo é resultado normal, não erro a contornar com prompt mais agressivo, e roteiro bloqueado não é embelezado por outro modelo.

**Testes.** Três níveis: unidade (seleção, schema, fidelidade, estado de validação, sem rede), contrato dos clientes (serialização do schema e da máscara de campos contra exemplos fixados) e avaliação offline (conjunto pequeno com resultado esperado). Teste que chama modelo pago não entra na suíte padrão; o assert é sobre estado de validação, Place ID esperado e tetos, nunca snapshot de texto livre. A suíte usa cliente falso. Validação com a API real gasta crédito, fica fora da suíte e exige autorização; `python -m app.ia.verificar` é só o teste barato de comunicação. Ainda não há conjunto de avaliação com casos de um destino, vários destinos, lugar inexistente, horário fechado e deslocamento impossível (questões 28 e 29).

**Observabilidade.** Registrar por operação: ids, modelo, esforço, tokens (entrada, cache, saída), latência, chamadas ao Google sem a chave, estado final e códigos de falha. Não registrar por padrão prompt completo, observações nem corpo do roteiro; corpo para depuração é opt-in local, fora de produção. Hoje: `chamadas_ia` guarda contagens de tokens, não texto; logs estruturados da API; sem tracing externo (D13).

**Custos.** Fontes: tokens (preço muito diferente entre modelos), esforço omitido, `reasoning.mode=pro`, reparos e escalada, Places por campo, Routes acima de 10 waypoints, cache como economia possível. Controles: política de modelos acima, field mask mínima, validação por dia, tetos, cota por usuário no Google, Batch só para avaliação. Falta aprovar tetos e orçamento diário (questão 10) e calcular custo por roteiro.

## Decisão sobre bibliotecas

Conjunto mínimo em uso: Python 3.12 (E1), `openai`, Pydantic, FastAPI, Uvicorn, `psycopg`, SQLAlchemy, `pydantic-settings` e `httpx` para os mapas. A pipeline de gerar, validar e reparar é código Python explícito. O validador é código, não ferramenta opcional (D6).

| Opção | Situação | Por quê |
| --- | --- | --- |
| SDK `openai` | Em uso | Responses, schema estrito, ferramentas, uso de tokens, clientes síncrono e assíncrono |
| LangChain | Não adotado (D15, rejeitada para a primeira versão) | `create_agent` esconde o fluxo; RAG não verifica mapa; o ganho (portabilidade de provedor, loaders, retrievers) não é requisito, e o SDK já converte Pydantic em schema estrito; LangSmith enviaria traços a outro processador |
| LangGraph | Não adotado (D9, adiada) | Só valeria com retomada durável após queda, aprovação humana no meio da geração ou bifurcação de checkpoint. Exigiria `langgraph` e checkpointer (`langgraph-checkpoint-postgres`, com `setup()` e tabelas próprias que não se misturam ao esquema do ViaGen). O estado serializado teria dados pessoais |
| Agents SDK da OpenAI | Não adotado (D10, adiada) | O loop termina quando o modelo responde; a validação só seria obrigatória fora do loop. Sessões de exemplo não são o banco do produto |
| Cliente Python legado do Google Maps | Não adotado | Places (New) e Routes são HTTP JSON; `httpx` alcança |
| pgvector ou vector store | Adiado (D11) | Busca semântica não prova existência de lugar nem duração. Reavaliar para ajuda do produto ou notas do usuário |
| Crítico por segundo LLM | Rejeitado (D16) | Tem a mesma alucinação do gerador; a validação bloqueante é regra mais Maps |

RAG (busca de conhecimento externo na hora da pergunta; 2-Step, agentic ou híbrido) não prova que um lugar existe nem que dois pontos cabem na mesma manhã, traz ingestão, atualização, custo de embedding e questões de direito autoral, e uma base já existente em SQL pode virar ferramenta sem reindexar. LangGraph oferece checkpoints por `thread_id` e modos de durabilidade (`exit`, `async`, `sync`); `InMemorySaver` perde o estado ao reiniciar e o estado serializado cresce se guardar o roteiro inteiro a cada passo.

Distinções que se confundem: saída estruturada (o SDK e o LangChain chegam ao mesmo objeto Pydantic; com um provedor só, `responses.parse` basta); agente (adequado a pesquisa aberta; o roteiro tem checagem obrigatória que um `if` no código expressa melhor que uma ferramenta `validar`); memória (thread de LangGraph, `previous_response_id`, Conversations API e tabela da aplicação resolvem problemas diferentes; só a tabela atende exclusão de conta, troca de modelo e `store=false`); RAG e Maps (Maps devolve Place ID, horário e duração com semântica conhecida; RAG devolve texto parecido).

Reabrir esta decisão apenas com requisito aprovado: vários provedores (LangChain), retomada durável (LangGraph ou fila própria), assistente aberto com muitos especialistas (Agents SDK).

## Referências oficiais

Consultadas em outubro e novembro de 2026; reler antes de implementar, porque modelos, preços e SKUs mudam.

- OpenAI: [SDK Python](https://developers.openai.com/api/reference/python/), [quickstart](https://developers.openai.com/api/docs/quickstart), [migração para Responses](https://developers.openai.com/api/docs/guides/migrate-to-responses), [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), [modelos](https://developers.openai.com/api/docs/models), [preços](https://developers.openai.com/api/docs/pricing), [reasoning](https://developers.openai.com/api/docs/guides/reasoning), [prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching), [Flex](https://developers.openai.com/api/docs/guides/flex-processing), [Batch](https://developers.openai.com/api/docs/guides/batch), [dados e retenção](https://developers.openai.com/api/docs/guides/your-data), [ferramentas](https://developers.openai.com/api/docs/guides/tools), [Agents SDK](https://developers.openai.com/api/docs/guides/agents/sdk), [repositório do SDK](https://github.com/openai/openai-python).
- LangChain e LangGraph (estudados, não adotados): [Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers), [saída estruturada](https://docs.langchain.com/oss/python/langchain/structured-output), [retrieval](https://docs.langchain.com/oss/python/langchain/retrieval).
- Google Maps Platform: [Places API (New)](https://developers.google.com/maps/documentation/places/web-service/overview), [Place Details](https://developers.google.com/maps/documentation/places/web-service/place-details), [Autocomplete](https://developers.google.com/maps/documentation/places/web-service/place-autocomplete), [campos e SKUs](https://developers.google.com/maps/documentation/places/web-service/data-fields), [Geocoding](https://developers.google.com/maps/documentation/geocoding/overview), [Routes](https://developers.google.com/maps/documentation/routes/overview), [waypoints intermediários](https://developers.google.com/maps/documentation/routes/intermed_waypoints).
- FastAPI: [visão geral](https://fastapi.tiangolo.com/), [lifespan](https://fastapi.tiangolo.com/advanced/events/), [`Depends`](https://fastapi.tiangolo.com/reference/dependencies/), [BackgroundTasks](https://fastapi.tiangolo.com/tutorial/background-tasks/). FastAPI 0.159.1 exige Python 3.10 ou superior.
- PostgreSQL e ORM: [psycopg 3](https://www.psycopg.org/psycopg3/docs/basic/install.html) (3.3.6, Python 3.10 ou superior, PostgreSQL 10 a 18); [SQLAlchemy 2.1](https://www.sqlalchemy.org/download.html) (Python 3.11 ou superior, [asyncio](https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html), dialeto `postgresql+psycopg`).

Nunca consultado até uma conclusão utilizável: prazo de cache e termos de atribuição do Google, tabela numérica de preços do Google, e preço real por roteiro.

## Questões em aberto

O número é estável; 10 e 13 citam estas questões por número. **Decidida** significa que há resposta registrada no texto ou decisão em [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md).

### Decididas ou superadas

| Questão | Resposta |
| --- | --- |
| 3. Moeda e abrangência do orçamento | Decidida em 14/11/2026: moeda `BRL`; `orcamento_por_pessoa` é valor por pessoa; faixa predefinida é código; total não é calculado. DB-14 em `docs/database/architecture-decisions.md` |
| 15. Modo de transporte padrão | Decidida em 18/11/2026: deslocamento sempre de carro. Colunas `meio_de_locomocao` e `evitar_pedagios` obsoletas (`db/README.md`, [05](05-geracao-e-validacao-de-roteiros.md)) |
| 24. Versão do Python | Decidida em 21/10/2026: Python 3.12. E1 em [10](10-decisoes-arquiteturais.md) |
| 25. Driver | Decidida: psycopg 3 (E2) e SQLAlchemy sem `create_all` (E3). **A ferramenta de migração segue aberta**: hoje há scripts SQL incrementais em `db/migracoes/` |
| 27. Remoto do repositório pode ter conteúdo | Superada: o backend existe e é o repositório de trabalho |
| 30. Tabela de confirmação de uso único | Decidida em 15/11/2026: tabela `confirmacoes`, execução só depois da confirmação. DB-16 e [13](13-arquitetura-de-integracao.md#execução-da-alteração) |

### Decididas na prática, sem aprovação formal em D1 a D18

- 1. Contrato do roteiro: o backend já devolve dias, paradas, deslocamentos e avisos (`app/esquemas/roteiro_completo.py`; contrato em `docs/integracao-frontend.md`).
- 2. Vários destinos: um único roteiro cobre todos os destinos, com permanência por destino (ver [05](05-geracao-e-validacao-de-roteiros.md), camada 1).
- 14. Horário desconhecido: publica com ressalva; horário presente e visita fora da janela bloqueia (regra em [05](05-geracao-e-validacao-de-roteiros.md), camada 3).
- 26. Histórico do assistente: janela das últimas 20 falas, sem resumo (`JANELA_DE_MENSAGENS` em `app/ia/assistente.py`). O tamanho aprovado e uma sumarização continuam sem decisão.

### Realmente abertas

- 4. O assistente pode alterar destino e datas, ou só o miolo do roteiro? Hoje as operações não incluem destino nem datas.
- 5. `aprovado_com_ressalvas` é aceitável ao usuário, ou qualquer ressalva impede a publicação?
- 6. Qual mensagem a interface mostra quando a validação bloqueia?
- 7 e 23. A geração pode ser assíncrona ou usar fila (D12)? Hoje espera dentro da requisição.
- 8 a 11. Limiares da política de modelos, Luna como geradora visível, teto diário de custo, `reasoning.mode=pro` (política recomendada acima, sem código).
- 12 e 13. Projeto Google Cloud, APIs habilitadas e restrição de chave; confiança mínima de um Place ID ambíguo.
- 16. Otimizar a ordem das paradas pela Routes API (D14, adiada). Existe só proposta dentro de um dia por busca local, sem gravar e sem `optimizeWaypointOrder`. O endpoint `POST .../otimizacao` foi removido em 23/11/2026; ficam `mapas/ordem.py`, `mapas/matriz.py` e a consulta `propor_ordem` do assistente.
- 17. Quanto tempo reutilizar Place ID e horário sem nova consulta, dentro dos termos do Google.
- 18. A conta OpenAI pedirá Zero Data Retention ou Modified Abuse Monitoring? Decidir antes de produção.
- 19. Categorias de dado sensível que o produto se recusa a processar.
- 20. Preferências de roteiro antigo podem influenciar o próximo sem pedido?
- 21. Excluir a conta apaga logs operacionais de custo ou os agrega sem conteúdo?
- 22. A orquestração permanece na pipeline Python, ou retomada durável vira requisito (D9)?
- 25 (parcial). Ferramenta de migração.
- 28. Nenhum schema foi validado no modo estrito contra a API real; exige chave e autorização para gastar crédito. A bateria real do assistente (B) segue pendente de autorização.
- 29. Não houve medição de latência nem de custo de um roteiro real.
