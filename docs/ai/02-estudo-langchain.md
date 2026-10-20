# LangChain

Fonte principal: documentação OSS em `https://docs.langchain.com/oss/python/langchain/`, consultada em 19 de outubro de 2026. Páginas usadas: tools, structured output, retrieval e o tutorial de RAG com LangGraph.

## O que a biblioteca organiza

LangChain agrupa integrações e abstrações em torno de modelos de chat: ferramentas, saída estruturada, carregamento de documentos, divisão de texto, embeddings, vetores e retrievers. O agente de alto nível documentado é `create_agent`, em `langchain.agents`. Uma ferramenta é criada com o decorador `@tool`; anotações de tipo formam o schema e a docstring explica quando usá-la.

Para saída estruturada, `create_agent` aceita `response_format`. Se o chamador passa só o tipo do schema, a biblioteca escolhe:

- `ProviderStrategy`, quando o provedor tem saída estruturada nativa. A documentação cita OpenAI, Anthropic e xAI.
- `ToolStrategy`, usando tool calling, nos demais casos.

O resultado estruturado aparece em `structured_response`. A partir de `langchain` 1.1, o suporte nativo pode ser lido do perfil do modelo. Dicionário JSON Schema precisa de estratégia explícita.

Isso é útil quando o mesmo código precisa trocar de provedor. No ViaGen, o provedor estudado é a OpenAI, e o SDK oficial já converte Pydantic em schema estrito. Uma segunda abstração por cima do `responses.parse` só se paga se a troca de provedor for um requisito.

## RAG

A documentação define RAG como busca de conhecimento externo na hora da pergunta, para compensar contexto finito e conhecimento estático do modelo.

A pipeline clássica é: fontes, loaders, documentos, divisão, embeddings, vector store e retriever. Há três arquiteturas descritas:

| Arquitetura | Controle | Flexibilidade | Latência | Quando a documentação a indica |
| --- | --- | --- | --- | --- |
| 2-Step RAG | Alto: a busca sempre ocorre antes da geração | Baixa | Mais previsível | Perguntas frequentes e bots de documentação |
| Agentic RAG | Menor: o modelo decide quando buscar | Alta | Variável | Assistente de pesquisa com várias ferramentas |
| Híbrida | Médio, com validação | Média | Variável | Domínio que precisa checar qualidade |

A própria documentação diz que uma base já existente, como SQL, não precisa ser reindexada: pode virar ferramenta ou contexto da geração.

## Aplicabilidade ao ViaGen

O fato que o roteiro não pode inventar é geográfico e temporal: o lugar existe, fica no destino pedido e o deslocamento cabe no dia. A fonte adequada para isso é a Google Maps Platform, consultada por ferramenta, não um índice vetorial de páginas de viagem.

Um índice vetorial de blogs e guias teria estas limitações para a primeira versão:

- O texto recuperado pode estar desatualizado e o modelo pode tratá-lo como verdade.
- Embeddings não verificam se dois pontos cabem na mesma manhã.
- A base precisa de ingestão, atualização, avaliação de recuperação e custo de embedding.
- O conteúdo de terceiros traz problema de direito autoral e de atribuição que esta pesquisa não resolveu.

RAG continua adequado, mais adiante, para material que o ViaGen controle: ajuda do produto, preferências longas do usuário ou anotações já salvas. Esse uso não é necessário para gerar o primeiro roteiro verificável.

## Limitações da adoção agora

- `create_agent` esconde o grafo. A validação do ViaGen precisa ser uma etapa obrigatória, executada pelo código, e não uma ferramenta que o modelo pode deixar de chamar.
- A camada extra acompanha a evolução rápida da API do LangChain. O perfil de structured output e as estratégias `ProviderStrategy` e `ToolStrategy` são detalhes que o SDK da OpenAI já resolve para um único provedor.
- Observabilidade recomendada nos guias é LangSmith, outro serviço, com envio de traços para fora da aplicação. Isso é uma decisão de privacidade, não um padrão automático.
- Adicionar `langchain`, integrações de vetor e um banco vetorial aumentaria a superfície de dependências antes de existir código de negócio.

## Conclusão do estudo

LangChain é uma opção válida se o ViaGen passar a ter vários provedores ou um corpus documental próprio. Para a geração e a validação de roteiros, as peças necessárias estão no SDK da OpenAI, em Pydantic e em chamadas HTTP ao Google Maps. A recomendação é não incluir LangChain na primeira implementação. A decisão permanece pendente em [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md).
