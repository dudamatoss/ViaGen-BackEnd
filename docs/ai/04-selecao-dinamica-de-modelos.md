# Seleção dinâmica de modelos

Este documento define a política recomendada para escolher modelo, esforço de raciocínio e nível de serviço conforme a solicitação. Ela usa somente controles que a documentação da OpenAI descreve. Não existe, nas páginas consultadas, um roteador oficial que faça essa escolha pelo ViaGen.

Preços e identificadores abaixo são o recorte de 19 de outubro de 2026. Devem ser relidos antes de entrarem em configuração.

## Três alavancas, não uma

Trocar só o nome do modelo mistura decisões diferentes.

| Alavanca | Efeito documentado | Uso recomendado no ViaGen |
| --- | --- | --- |
| Identificador do modelo | Maior salto de custo e de capacidade. Astra, Sol e Luna são a faixa atual indicada pelo catálogo | Escolher a família conforme a tarefa |
| `reasoning.effort` | Dentro do mesmo modelo, mais esforço usa mais tokens e latência. Omissão em Sol e Luna cai em `medium` | Fixar o esforço em toda chamada. Não herdar o padrão sem querer |
| `reasoning.mode` | `standard` é o padrão. `pro` gasta mais trabalho para tarefas difíceis | Permanecer em `standard` até uma avaliação mostrar ganho |
| `service_tier` e Batch | Flex reduz custo e aumenta espera. Fast prioriza latência. Batch custa cerca da metade e leva até 24 horas | Assistente e geração interativa em processamento síncrono normal. Batch só para avaliação offline |

Subir de Luna para Sol, ou de Sol para Astra, custa mais do que subir um degrau de esforço dentro do modelo barato. A política tenta o degrau menor primeiro.

## Por que a classificação não deve ser outro modelo

O formulário de planejamento já traz campos estruturados: quantidade de destinos, dias, viajantes, data, faixa de orçamento, atrações e observações. O assistente já oferece intenções explícitas: incluir atrações, acalmar o ritmo e reduzir orçamento.

Uma chamada extra só para classificar a complexidade adiciona latência, custo e um ponto de falha. A recomendação é classificar com regras sobre esses campos. Um classificador por modelo só vale a pena se, depois de medido, as observações livres esconderem complexidade que as regras não veem.

## Sinais

Calcular os sinais a partir do pedido, sem chamar modelo:

- `destinos`: quantidade de destinos distintos no texto, separando por vírgula como a própria dica da interface sugere. Texto ambíguo conta como complexo.
- `dias`: duração informada.
- `restricoes`: presença de orçamento definido, lista de atrações, destinos evitados do perfil e observações não vazias.
- `tamanho_observacao`: tamanho do texto livre.
- `reparo`: quantas vezes a validação deste candidato já falhou.
- `intencao_assistente`: uma das sugestões pontuais, ou texto livre que pede reconstrução.

Estes limiares são proposta de produto, não constante de biblioteca. Precisam de aprovação e depois de medição:

- duração acima de 10 dias
- mais de um destino
- observação acima de 800 caracteres
- duas ou mais restrições simultâneas além de destino e duração
- qualquer falha anterior de validação geográfica ou temporal

## Política recomendada

### Tarefas de apoio

Extração de destinos do texto, resumo curto da alteração e classificação de intenção do assistente.

- Modelo: `gpt-6-luna`
- Esforço: o menor que a página daquele modelo aceitar. Confirmar antes de usar `none` ou `low`, porque o suporte varia.
- Saída: schema pequeno
- Não gera o roteiro que o usuário vê

### Geração padrão

Um destino, até 10 dias, observação curta e no máximo uma restrição adicional.

- Modelo: `gpt-6.1-sol`
- Esforço: `low` na primeira geração
- Modo: `standard`
- Se a validação falhar uma vez, repetir em `medium` no mesmo modelo

Sol é o padrão porque o roteiro é o resultado visível do produto. Luna permanece nas tarefas de apoio até uma avaliação mostrar que a qualidade da geração é aceitável.

### Geração complexa

Vários destinos, viagem longa, várias restrições, observação grande ou segunda falha de validação.

- Modelo: `gpt-6-astra`
- Esforço: `medium`
- Modo: `standard`
- `high` somente no reparo depois que `medium` falhou a validação
- `xhigh`, `max` e `reasoning.mode = pro` ficam fora da primeira versão. O guia pede avaliação que justifique a latência e o custo

Astra não aceita esforço `none`.

### Assistente

| Pedido | Rota |
| --- | --- |
| Sugestão pontual já conhecida, ou pedido que altera um trecho sem reordenar a viagem | `gpt-6.1-sol`, esforço `low` |
| Replanejar dias, trocar destino, conciliar orçamento com várias atrações, ou texto ambíguo | Mesma rota da geração complexa |
| Depois de falha de validação | Subir o esforço e, na segunda falha, subir o modelo, respeitando o teto abaixo |

Toda alteração de roteiro, mesmo a pontual, passa pela validação antes de substituir a versão mostrada ao usuário.

## Tetos

Estes limites protegem custo e loop. Também são proposta, pendente de aprovação:

- no máximo duas regenerações por solicitação do usuário
- no máximo uma escalada de modelo por solicitação, de Sol para Astra
- interromper e devolver estado bloqueado quando o teto acabar
- não usar Astra como padrão da conta
- não usar Batch nem Flex na resposta que o usuário está esperando
- registrar modelo, esforço, modo, tokens e resultado da validação em toda chamada

## Prefixo estável e cache

A documentação de prompt caching reaproveita um prefixo idêntico. Na prática:

- instruções fixas e schema vão no começo
- dados da viagem vão depois
- o histórico cresce no fim

Cache não é garantia. Respostas iguais não são prometidas. O planejamento de custo deve usar o preço cheio como pior caso e o preço em cache como economia possível.

## O que a política não faz

- Não escolhe modelo por sentimento de “qualidade” sem regra.
- Não baixa para Luna no meio de um reparo. Reparos sobem ou permanecem.
- Não trata preço de 19 de outubro de 2026 como tarifa permanente.
- Não envia a mesma geração a dois modelos para comparar, salvo avaliação offline. Duas gerações dobram o custo e ainda exigem validação.

## Como evoluir a regra

Quando existir um conjunto de roteiros avaliados, medir por faixa:

- taxa de aprovação na primeira tentativa
- quantidade de reparos
- latência até o estado final
- custo mediano e o pior caso
- erros que passaram da validação automática e foram vistos por uma pessoa

Só então mover um tipo de pedido para um modelo mais barato, ou liberar `high` e `pro`.
