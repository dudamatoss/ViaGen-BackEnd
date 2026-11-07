# Base de conhecimento de IA — ViaGen

Esta pasta é a fonte persistente sobre inteligência artificial do backend ViaGen. Ela existe para que um agente novo consiga continuar o trabalho sem depender do histórico de uma conversa.

Data da pesquisa: **19 de outubro de 2026**.

Nada nesta pasta está aprovado para implementação, exceto quando uma decisão for marcada explicitamente como **aprovada**. O estado atual das decisões está em [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md). O cliente de verificação instalado em 4 de novembro de 2026 não muda esse status.

## Como usar

1. Leia [00-contexto-do-repositorio.md](00-contexto-do-repositorio.md) para separar o que o código já faz do que esta pesquisa apenas recomenda.
2. Leia o estudo do tema antes de propor código.
3. Siga somente decisões com status **aprovada**.
4. Se uma escolha ainda estiver em [12-questoes-em-aberto.md](12-questoes-em-aberto.md), pare e peça aprovação.
5. Ao alterar uma decisão, atualize o documento correspondente e a data.

## Índice

| Documento | Conteúdo |
| --- | --- |
| [00-contexto-do-repositorio.md](00-contexto-do-repositorio.md) | O que existe hoje no backend e o que o frontend já expressa sobre roteiros e assistente |
| [01-estudo-llms-e-openai.md](01-estudo-llms-e-openai.md) | LLMs em Python e SDK oficial da OpenAI |
| [02-estudo-langchain.md](02-estudo-langchain.md) | Componentes, ferramentas, saída estruturada e RAG |
| [03-estudo-langgraph.md](03-estudo-langgraph.md) | Grafos, estado, fluxo condicional, checkpoints e agentes |
| [04-selecao-dinamica-de-modelos.md](04-selecao-dinamica-de-modelos.md) | Como escolher modelo, esforço e nível de serviço por solicitação |
| [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md) | Geração do roteiro e validação obrigatória antes de exibir |
| [06-assistente-contexto-historico-ferramentas.md](06-assistente-contexto-historico-ferramentas.md) | Assistente com contexto, histórico e ferramentas |
| [07-integracao-fastapi-postgresql-google-maps.md](07-integracao-fastapi-postgresql-google-maps.md) | Encaixe previsto com FastAPI, PostgreSQL e Google Maps Platform |
| [08-seguranca-privacidade-testes-observabilidade-custos.md](08-seguranca-privacidade-testes-observabilidade-custos.md) | Segurança, privacidade, testes, observabilidade e custo |
| [09-comparacao-de-bibliotecas.md](09-comparacao-de-bibliotecas.md) | Comparação aplicável ao ViaGen |
| [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md) | Recomendações e o que ainda precisa de aprovação |
| [11-referencias-oficiais.md](11-referencias-oficiais.md) | Páginas oficiais consultadas |
| [12-questoes-em-aberto.md](12-questoes-em-aberto.md) | Pendências que bloqueiam a implementação |
| [13-arquitetura-de-integracao.md](13-arquitetura-de-integracao.md) | Plano de encaixe, cliente da OpenAI, contexto, prompts, geração de rascunho, turno do assistente e plano de alteração |

## Fora de escopo desta base

Esta documentação não autoriza tabelas de negócio, alterações de banco nem mudanças no frontend. O ambiente Python, o FastAPI, o Uvicorn e o psycopg 3 estão aceitos em E1 e E2 de [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md). A infraestrutura do SQLAlchemy está aceita em E3. O SDK `openai` 3.45.0 atende o cliente de verificação, a geração de rascunho e o turno do assistente. A estrutura de prompts organiza instruções e contratos. O rascunho não publica a proposta. O assistente pode devolver um plano de alteração e não o executa. A etapa 114 deixou o cliente de mapas em `app/mapas/`. A etapa 115 pesquisa lugares. A etapa 116 mede o deslocamento consecutivo, sem reordenar paradas e sem aprovar D4. A etapa 117 propõe a ordem de um dia e não a grava. A etapa 118 deixa o assistente pedir uma leitura de mapas e não grava o resultado. D14 e a questão 16 continuam sem aprovação. LangChain, LangGraph e o Agents SDK continuam de fora.
