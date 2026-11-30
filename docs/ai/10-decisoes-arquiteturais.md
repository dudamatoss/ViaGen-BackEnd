# Decisões arquiteturais

Status usados:

- **aprovada**: pode orientar implementação
- **recomendada**: proposta desta pesquisa, ainda bloqueada
- **adiada**: não entra na primeira versão
- **rejeitada para a primeira versão**: não adotar agora, mesmo que a biblioteca seja válida

As decisões D1 a D18 continuam sem aprovação. Os estudos que as sustentam (SDK, política de modelos, bibliotecas, segurança, referências) estão consolidados no [README](README.md); as questões numeradas citadas aqui estão em [questões em aberto](README.md#questões-em-aberto). A implementação dos fluxos de IA deve esperar a mudança explícita desse status. O plano de 4 de novembro de 2026, em [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md), organiza o encaixe e não altera estes status. Na mesma data, a etapa 107 instalou o SDK `openai` 3.45.0 e o cliente de verificação. A etapa 109 gravou a estrutura de prompts em `app/ia/prompts/`. A etapa 110 grava um rascunho de roteiro, com `atual` falso, sem mapas e sem aprovar D1 a D18. A etapa 111 responde um turno de conversa, sem ferramenta e sem alterar o roteiro. A etapa 112 interpreta um pedido de alteração, valida o plano e não o executa. A etapa 113 não executou o plano. Em 15 de novembro de 2026 a questão 30 foi respondida: a execução usa `confirmacoes`, sem prazo, e só grava depois da confirmação. A etapa 114 prepara o cliente de mapas e o componente de exibição. A etapa 115 pesquisa lugares com Text Search e grava só o lugar escolhido, por Place Details. A etapa 116 calcula o deslocamento na ordem atual e não otimiza as paradas. A etapa 117 devolve uma proposta de ordem para um único dia, sem gravar parada nem trajeto e sem aprovar D14. A etapa 118 acrescenta uma leitura geográfica ao turno do assistente e não grava o resultado. Não chama Geocoding. Isso não autoriza a alteração automática, a seleção de modelo, a publicação do roteiro nem a decisão D4.

As decisões de ambiente E1 e E2 foram aceitas em 21 de outubro de 2026, na tarefa de preparar o Python. Elas autorizam o ambiente virtual e as dependências listadas nessa data. Não autorizam endpoint, migração nem chamada de modelo. A infraestrutura do ORM, sem modelo de entidade, foi aceita em 24 de outubro de 2026 na decisão E3.

## Recomendadas

### D1. Provedor e API

Usar a API da OpenAI pelo SDK oficial `openai`, pela Responses API. Chat Completions fica de fora porque o guia de reasoning informa que ela não faz function calling com GPT-6 Astra nem com GPT-6.1 Sol.

### D2. Seleção de modelo por regras

Selecionar modelo e `reasoning.effort` com as regras de [política de modelos](README.md#política-de-modelos). Não criar uma chamada de modelo só para escolher outro modelo. Não usar `reasoning.mode = pro` na primeira versão. Não usar Astra como padrão.

### D3. Candidato separado do roteiro publicado

O modelo devolve um candidato em Structured Outputs. O usuário só recebe estado `aprovado` ou `aprovado_com_ressalvas`, depois das camadas de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).

### D4. Mapas como fonte geográfica

Resolver paradas com Places API (New), usando Geocoding para endereço estático, e estimar deslocamento com Routes API `computeRoutes` por dia, preferindo Place ID. Pedir field mask mínima. Não tratar horário ausente como estabelecimento fechado. A etapa 115 executa a busca textual e o detalhe do lugar escolhido. A etapa 116 mede o deslocamento consecutivo com `computeRoutes` e não reordena paradas. A etapa 117 lê `computeRouteMatrix` para comparar ordens de um dia e não grava o resultado. Não executa Geocoding e não altera este status. Em 12 de novembro de 2026, `POST /cidades/pesquisa` passou a chamar `places:autocomplete` para sugerir cidades de um país, e `POST /paises/pesquisa` lê uma lista local ISO. Em 14 de novembro de 2026, `POST /pontos-turisticos/pesquisa` passou a chamar o mesmo autocomplete para pontos turísticos, restrito ao viewport da cidade já escolhida. As três não gravam e não mudam este status.

### D5. Histórico na aplicação

Guardar mensagens e versões do roteiro no ViaGen. Enviar ao modelo uma janela, com `store: false`. Não usar Conversations API, Assistants API nem `previous_response_id` como memória do produto.

### D6. Orquestração explícita e pequena

Implementar gerar, validar e reparar como pipeline Python. O validador é código, não ferramenta opcional.

### D7. Dados mínimos no prompt

Enviar dados da viagem e preferências que alterem o roteiro. Não enviar e-mail, telefone nem segredo. Chaves só em ambiente.

### D8. Custo com teto

Limitar reparos, escalada de modelo, chamadas de ferramenta e orçamento diário. Registrar uso de tokens. Orçar pelo preço cheio e tratar cache como economia eventual.

### D19. Busca na web do assistente (aprovada pela responsável em 26/11/2026, Tarefa 16)

Busca hospedada da OpenAI (`web_search`) em **chamada isolada**, atrás de flag desligada por padrão, 1 por turno, cache e cota diária por conta. Texto da web é dado, nunca instrução. Detalhes, custo e limites: `docs/ai/14-busca-web-do-assistente.md`.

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

A Routes API documenta otimizar a ordem. Usar isso altera a proposta do modelo e fica para uma decisão de produto. A etapa 117, em 6 de novembro de 2026, devolve uma proposta dentro de um dia. Ela usa a matriz de rotas e uma busca local, sem `optimizeWaypointOrder`, sem gravar parada e sem gravar trajeto. D14 permanece **adiada**. A questão 16 continua aberta. Em 23/11/2026 (Tarefa 12, etapa 3) o endpoint `POST .../otimizacao`, `OtimizacaoServico` e `PropostaDeOrdem` foram removidos (o único consumidor era o botão "Propor ordem do dia", também removido); `mapas/ordem.py`, `mapas/matriz.py` e a consulta `propor_ordem` do assistente continuam.

## Rejeitadas para a primeira versão

### D15. LangChain como camada obrigatória

O ganho documentado é portabilidade e RAG. Nenhum dos dois é requisito atual. O SDK oficial já cobre schema e ferramentas.

### D16. Crítico por segundo modelo

Um segundo LLM não verifica Place ID nem duração. A validação bloqueante é regra mais Google Maps.

### D17. Modelo único para todas as tarefas

A tabela de preços torna Astra inadequado para extração simples e Luna arriscado como gerador padrão antes de uma avaliação.

### D18. Exibir o candidato bruto

Inclui a resposta no estilo do mock atual, que confirma a alteração sem validar.

## Ambiente do backend

Aceitas em 21 de outubro de 2026. Fontes conferidas nessa data: FastAPI 0.159.1 exige Python `>=3.10` e deixou de aceitar 3.9 na versão 0.129.0. O psycopg 3.3.6 exige Python `>=3.10` e declara suporte de PostgreSQL 10 a 18. A instalação do psycopg está em <https://www.psycopg.org/psycopg3/docs/basic/install.html>.

### E1. Python 3.12

O projeto usa Python 3.12, no patch 3.12.15 instalado só para este ambiente. O `python3` do sistema é o 3.9.6 das Command Line Tools. Ele fica abaixo do mínimo atual do FastAPI e do psycopg 3.3, então não é o interpretador do backend. O 3.12 está na faixa que as duas bibliotecas testam, de 3.10 a 3.14 no FastAPI e de 3.10 a 3.15 no psycopg, e não é a linha mais nova, a 3.14.

O ambiente virtual fica em `.venv`, ignorado pelo Git. O arquivo `.python-version` registra `3.12`.

### E2. Driver psycopg 3

O driver inicial é o psycopg 3, pacote `psycopg`, extra `binary`, versão 3.3.6.

| Opção | Leitura |
| --- | --- |
| psycopg 3 | Geração atual. API síncrona e asyncio nativa. Compatível com PostgreSQL 18. O extra `binary` traz a biblioteca cliente pronta, sem compilação |
| psycopg 2 | Ainda suportado e só síncrono. Uma chamada síncrona dentro de endpoint `async` segura o laço de eventos |
| asyncpg | Só asyncio e com API própria. Um script simples precisaria de outro caminho |

A forma de migração continua em aberto na questão 25. Esta decisão não instala Alembic nem cria migração. O extra `pool` do psycopg também não foi instalado.

O código em `app/banco.py` usa a API assíncrona do psycopg. Cada uso abre uma conexão e a fecha ao terminar. Não há pool. A infraestrutura do SQLAlchemy entrou depois, na decisão E3, e mantém essa ausência de pool.

### E3. Infraestrutura do SQLAlchemy

Aceita em 24 de outubro de 2026, na tarefa de preparar o ORM. Fonte conferida nessa data: o SQLAlchemy 2.1.6 é a série atual, exige Python `>=3.11` e declara suporte a 3.12. O extra `asyncio` instala o `greenlet`; nesta instalação veio o greenlet 3.5.6. O dialeto `postgresql+psycopg`, criado com `create_async_engine`, usa o psycopg 3 já aceito em E2. A série 2.0.55 permanece em manutenção. Referências: <https://www.sqlalchemy.org/download.html> e <https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html>.

O backend usa só a API assíncrona. Não há `create_engine` síncrono.

O motor sai de `Configuracao`, a mesma de `app/banco.py`. Não há segunda leitura de ambiente. `NullPool` desliga o pool do SQLAlchemy, então cada uso abre uma conexão e a fecha. O extra `pool` do psycopg continua de fora.

`Base.metadata.create_all()` não é chamado. O banco `viagen` já foi criado por `db/esquema.sql`. Esta decisão não cria modelo de entidade e não gera migração. A ferramenta de migração continua em aberto na questão 25.

A base declarativa e o registro dos modelos ficam em `app/persistencia.py` (`Base`, `registrar_modelos`); as entidades estão em `app/modelos/`.

## Condição para virar aprovada

Uma decisão passa a **aprovada** quando houver aceite explícito nesta lista, com a data. Agentes não devem marcar aprovação por conta própria.
