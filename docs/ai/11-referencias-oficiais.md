# Referências oficiais

Consulta em 19 de outubro de 2026. As páginas foram lidas para esta base. Onde a página é longa, o arquivo de estudo indica qual trecho sustenta a afirmação. Não houve chamada às APIs nessa data.

Consulta complementar em 4 de novembro de 2026, só para o cliente: o pacote `openai` 3.45.0 no PyPI exige Python `>=3.10` e declara dependência de `httpx2`. A referência Python descreve a Responses API como primária, o prazo padrão de 10 minutos, `APITimeoutError`, `AuthenticationError` no 401, `RateLimitError` no 429, `InternalServerError` a partir do 500 e `APIConnectionError` quando não há resposta. O cliente instalado usa essa leitura. Não houve chamada real à API.

Preços, identificadores de modelo e SKUs mudam. Antes de implementar, reler as páginas de modelos, preços, reasoning e campos da Places API.

## OpenAI

- SDK Python: https://developers.openai.com/api/reference/python/
- Bibliotecas e quickstart: https://developers.openai.com/api/docs/libraries e https://developers.openai.com/api/docs/quickstart
- Repositório do SDK: https://github.com/openai/openai-python
- Auxiliares de parse: https://github.com/openai/openai-python/blob/main/helpers.md
- Migração para Responses: https://developers.openai.com/api/docs/guides/migrate-to-responses
- Structured Outputs: https://developers.openai.com/api/docs/guides/structured-outputs
- Modelos: https://developers.openai.com/api/docs/models
- Comparação de modelos: https://developers.openai.com/api/docs/models/compare
- Preços: https://developers.openai.com/api/docs/pricing
- Changelog: https://developers.openai.com/api/docs/changelog
- Reasoning: https://developers.openai.com/api/docs/guides/reasoning
- Prompt caching: https://developers.openai.com/api/docs/guides/prompt-caching
- Flex: https://developers.openai.com/api/docs/guides/flex-processing
- Fast mode: https://developers.openai.com/api/docs/guides/fast-mode
- Batch: https://developers.openai.com/api/docs/guides/batch
- Dados e retenção: https://developers.openai.com/api/docs/guides/your-data
- Ferramentas: https://developers.openai.com/api/docs/guides/tools
- Agents SDK: https://developers.openai.com/api/docs/guides/agents/sdk
- Quickstart de agentes: https://developers.openai.com/api/docs/guides/agents/quickstart
- Execução de agentes: https://developers.openai.com/api/docs/guides/agents/running-agents
- Orquestração e handoffs: https://developers.openai.com/api/docs/guides/agents/orchestration
- Uso e custos, central de ajuda: https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs
- Uso de dados para treino, central de ajuda: https://help.openai.com/en/articles/5722486-api-data-usage-policies

## LangChain e LangGraph

- Ferramentas: https://docs.langchain.com/oss/python/langchain/tools
- Saída estruturada: https://docs.langchain.com/oss/python/langchain/structured-output
- Retrieval e RAG: https://docs.langchain.com/oss/python/langchain/retrieval
- Graph API: https://docs.langchain.com/oss/python/langgraph/graph-api
- Uso do Graph API: https://docs.langchain.com/oss/python/langgraph/use-graph-api
- RAG com LangGraph: https://docs.langchain.com/oss/python/langgraph/agentic-rag
- Checkpointers: https://docs.langchain.com/oss/python/langgraph/checkpointers
- Memória: https://docs.langchain.com/oss/python/langgraph/add-memory
- `add_conditional_edges`: https://reference.langchain.com/python/langgraph/graph/state/StateGraph/add_conditional_edges
- `StateGraph`: https://reference.langchain.com/python/langgraph/graph/StateGraph

## Google Maps Platform

- Visão da plataforma: https://developers.google.com/maps/documentation
- Places API (New): https://developers.google.com/maps/documentation/places/web-service/overview
- Place Autocomplete (New): https://developers.google.com/maps/documentation/places/web-service/place-autocomplete
- Place Details (New): https://developers.google.com/maps/documentation/places/web-service/place-details
- Escolha de campos: https://developers.google.com/maps/documentation/places/web-service/choose-fields
- Campos e SKUs: https://developers.google.com/maps/documentation/places/web-service/data-fields
- Recurso REST `places`: https://developers.google.com/maps/documentation/places/web-service/reference/rest/v1/places
- Geocoding: https://developers.google.com/maps/documentation/geocoding/overview
- Routes: https://developers.google.com/maps/documentation/routes/overview
- Como informar localização na rota: https://developers.google.com/maps/documentation/routes/specify_location
- Waypoints intermediários: https://developers.google.com/maps/documentation/routes/intermed_waypoints

## FastAPI

Consulta de 21 de outubro de 2026 para a versão de Python: FastAPI 0.159.1 exige `>=3.10`. O suporte a 3.9 terminou na 0.129.0.

- Visão geral e dependências opcionais: https://fastapi.tiangolo.com/
- Notas de versão: https://fastapi.tiangolo.com/release-notes/
- Pacote: https://pypi.org/project/fastapi/
- Lifespan: https://fastapi.tiangolo.com/advanced/events/
- `Depends`: https://fastapi.tiangolo.com/reference/dependencies/
- Dependências com `yield` e tarefas em segundo plano: https://fastapi.tiangolo.com/advanced/advanced-dependencies/
- Background tasks: https://fastapi.tiangolo.com/tutorial/background-tasks/

## PostgreSQL no Python

Consulta de 21 de outubro de 2026: psycopg 3.3.6 exige Python `>=3.10` e cobre PostgreSQL 10 a 18.

- Instalação: https://www.psycopg.org/psycopg3/docs/basic/install.html
- Pacote: https://pypi.org/project/psycopg/

## SQLAlchemy

Consulta de 24 de outubro de 2026: SQLAlchemy 2.1.6 exige Python `>=3.11`. A série atual é a 2.1; a 2.0.55 está em manutenção. O extra `asyncio` fornece o `greenlet`. O dialeto assíncrono do psycopg 3 é `postgresql+psycopg`.

- Download e séries: https://www.sqlalchemy.org/download.html
- Pacote: https://pypi.org/project/SQLAlchemy/
- Asyncio: https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html
- Dialeto psycopg: https://docs.sqlalchemy.org/en/21/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg

## O que não foi consultado até uma conclusão utilizável

- Termos de atribuição e o prazo permitido para cache de conteúdo do Google Maps. A existência de termos foi considerada; o número de retenção não foi extraído.
- Tabela numérica atual de preços do Google Maps Platform.
- Versões publicadas no PyPI de `openai`, `langchain` e `langgraph` no dia da pesquisa. As capacidades descritas vieram das documentações, não de um `pip index`.
- Conteúdo do repositório remoto `ViaGen-BackEnd`, porque `git fetch` não autenticou.
- Especificação interna adicional do ViaGen além do código do frontend irmão.
