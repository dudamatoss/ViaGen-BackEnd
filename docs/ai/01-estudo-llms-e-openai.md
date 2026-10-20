# LLMs em Python e SDK oficial da OpenAI

Fontes principais: [SDK Python](https://developers.openai.com/api/reference/python/), [quickstart](https://developers.openai.com/api/docs/quickstart), [Responses](https://developers.openai.com/api/docs/guides/migrate-to-responses), [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), [modelos](https://developers.openai.com/api/docs/models), [reasoning](https://developers.openai.com/api/docs/guides/reasoning) e [dados](https://developers.openai.com/api/docs/guides/your-data). Consulta em 19 de outubro de 2026.

## O que um LLM faz e o que ele não garante

Um modelo de linguagem gera a continuação mais plausível para um contexto. No ViaGen, isso serve para organizar preferências em um roteiro, redigir descrições e propor ajustes. Não serve como fonte de verdade sobre a existência de um lugar, o horário de funcionamento, a duração de um deslocamento ou um preço.

Três limites importam para roteiros:

- Conhecimento de treino tem data de corte. Na página de modelos consultada, GPT-6 Astra e GPT-6.1 Sol indicam corte em 30 de abril de 2026; GPT-6 Luna indica 18 de maio de 2026.
- O modelo pode citar um lugar verossímil que não existe, ou existir em outra cidade.
- Saída estruturada garante forma, não fato. A documentação de Structured Outputs descreve adesão ao JSON Schema, recusas detectáveis e tipos confiáveis. Ela não afirma que o conteúdo seja verdadeiro.

Por isso a geração e a validação são etapas separadas. A validação factual usa regras e Google Maps Platform, descritas em [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).

## SDK oficial

O pacote oficial é `openai`, instalado com `pip install openai`. A biblioteca exige Python 3.9 ou superior, é gerada a partir da especificação OpenAPI e oferece cliente síncrono e assíncrono via `httpx`. A chave é lida de `OPENAI_API_KEY`. A referência recomenda não gravar a chave no código e usar um arquivo de ambiente fora do controle de versão.

O quickstart e o guia de migração indicam a **Responses API** como a API primária para projetos novos. Chat Completions continua existindo. Para o ViaGen, Responses é a escolha adequada por três motivos documentados:

- Ferramentas, busca e continuidade de conversa estão nessa API.
- Saída estruturada usa `text.format`, com auxiliar `client.responses.parse(..., text_format=ModeloPydantic)`.
- O guia de reasoning afirma que Chat Completions não suporta function calling com GPT-6 Astra nem com GPT-6.1 Sol.

`responses.parse` devolve o objeto em `output_parsed`. Texto inválido para o schema continua gerando erro de validação. Uma recusa não deve ser tratada como roteiro.

O objeto de resposta também expõe uso de tokens. Esse campo é a base do controle de custo por solicitação, junto com a tabela oficial de preços.

## Modelos vistos no catálogo

A página de modelos, na data da consulta, orienta:

- `gpt-6-astra` para o trabalho mais exigente
- `gpt-6.1-sol` para equilibrar capacidade e custo
- `gpt-6-luna` para volume com custo baixo

Também aparecem `gpt-6-sol` e a família GPT-5.6 e anteriores. Os identificadores não são intercambiáveis: `gpt-6-sol` e `gpt-6.1-sol` têm preços de cache diferentes na tabela oficial. Nenhum identificador deve ser copiado para código sem reler o catálogo, porque a página muda.

Preços padrão por 1 milhão de tokens, contexto curto, na tabela consultada:

| Modelo | Entrada | Entrada em cache | Saída |
| --- | --- | --- | --- |
| `gpt-6-astra` | US$ 10,00 | US$ 1,00 | US$ 50,00 |
| `gpt-6.1-sol` | US$ 2,00 | US$ 0,10 | US$ 10,00 |
| `gpt-6-luna` | US$ 0,10 | US$ 0,01 | US$ 0,50 |

A mesma tabela separa contexto longo, escrita de cache e os modos Batch e outros níveis. Astra em contexto curto custa cerca de cem vezes a entrada de Luna e cinco vezes a de Sol. Essa diferença justifica seleção por complexidade, não um modelo único.

## Esforço, modo e nível de serviço

`reasoning.effort` controla quanto o modelo raciocina. Os valores possíveis dependem do modelo e incluem `none`, `minimal`, `low`, `medium`, `high`, `xhigh` e `max`.

Limites confirmados no guia:

- GPT-6 Astra não aceita `none`. O valor gera HTTP 400.
- GPT-6.1 Sol não aceita `none` nem `minimal` e, se o esforço for omitido, usa `medium`.
- GPT-6 Sol e GPT-6 Luna também usam `medium` quando o esforço é omitido.

Omitir o esforço em uma tarefa simples, portanto, não seleciona o modo mais barato.

`reasoning.mode` aceita `standard`, o padrão, e `pro`. `pro` aumenta trabalho, latência e tokens. Esforço e modo são independentes.

Outros controles oficiais de custo e latência:

- **Prompt caching**, ligado por padrão nos modelos suportados. Reaproveita prefixo idêntico, reduz preço da entrada em cache e pode reduzir latência. Não garante resposta idêntica nem hit de cache. Tokens em cache continuam contando no limite de tokens por minuto.
- **Flex processing**: menor custo em troca de resposta mais lenta e possível indisponibilidade.
- **Fast mode**: processamento mais rápido no modelo pay-as-you-go. Em modelos GPT-5.6 e anteriores a resposta pode informar o nível `priority`.
- **Batch API**: cerca de 50% do preço síncrono, com conclusão em até 24 horas. Serve avaliação e classificação em lote, não o assistente interativo.

## Structured Outputs

Há dois usos documentados:

- **Function calling**, quando o modelo aciona uma ferramenta da aplicação.
- **`text.format` com JSON Schema estrito**, quando a resposta ao usuário precisa ter forma fixa.

No ViaGen, ferramentas consultam mapas e dados do usuário. O roteiro final usa schema estrito. Misturar os dois papéis no mesmo formato dificulta distinguir uma chamada de ferramenta de um roteiro pronto.

O subconjunto de schema suportado inclui string, number, boolean, integer, object, array, enum e `anyOf`. Dá para restringir padrão, formatos como `date` e `uuid`, faixas numéricas e tamanho de array. O objeto raiz precisa ser um objeto, não um `anyOf`. Em modo estrito, os exemplos oficiais marcam `additionalProperties: false` e listam os campos em `required`. Há suporte a recursão dentro desse subconjunto. Restrições de string, número e array não valem, segundo o guia, para modelos fine-tuned.

Campos opcionais podem ser representados como união com `null`, como no exemplo oficial de unidade de temperatura. Isso importa para horário desconhecido e orçamento não definido.

## Retenção

Desde 1º de março de 2023, dados enviados à API não são usados para treinar modelos, salvo opt-in explícito.

Ainda assim há retenção operacional:

- Logs de abuso podem guardar conteúdo por até 30 dias, salvo controle aprovado de Zero Data Retention ou Modified Abuse Monitoring.
- Em `/v1/responses`, o estado de aplicação fica retido por 30 dias quando `store` fica no padrão ou `true`.
- Zero Data Retention, quando aprovado para a organização, força `store` como `false` em Responses e Chat Completions.
- `/v1/conversations` retém estado até ser apagado e não é elegível a Zero Data Retention.

Para um roteiro que contém origem, datas, orçamento e preferências pessoais, o histórico deve pertencer ao ViaGen. A chamada ao modelo deve evitar armazenamento desnecessário no provedor. Detalhes em [08-seguranca-privacidade-testes-observabilidade-custos.md](08-seguranca-privacidade-testes-observabilidade-custos.md).

## Aplicabilidade

O SDK oficial cobre geração, schema, ferramentas, uso e a escolha entre modelos. Ele não oferece, na documentação consultada, um roteador que leia a complexidade de uma viagem e escolha o modelo sozinho. Essa política fica na aplicação e está proposta em [04-selecao-dinamica-de-modelos.md](04-selecao-dinamica-de-modelos.md).

Nenhum pacote foi instalado e nenhuma chamada real à API foi feita nesta pesquisa.
