# Assistente com contexto, histórico e ferramentas

O frontend já separa o assistente por roteiro. A mensagem inicial oferece reorganizar dias, incluir atrações, mudar o ritmo ou adaptar o orçamento. As sugestões prontas são incluir atrações, ritmo mais tranquilo e reduzir orçamento. A resposta real ainda é mockada.

## Papel do assistente

O assistente altera um roteiro já validado. Ele não é um chat genérico com acesso irrestrito à conta.

Cada turno deve carregar:

- o roteiro aprovado corrente, na forma estruturada
- as ressalvas vigentes
- o pedido novo do usuário
- um recorte do histórico daquele roteiro, o bastante para resolver “isso”, “o segundo dia” e “desfaz”

Preferências estáveis do perfil entram quando mudam a viagem: estilo, acomodação, interesses e destinos evitados. Dados de conta que não alteram o roteiro ficam de fora.

## Histórico fica na aplicação

Há quatro jeitos oficiais de continuar uma conversa, descritos no guia de execução de agentes da OpenAI e no guia da Responses API:

| Mecanismo | Onde o estado fica | Consequência para o ViaGen |
| --- | --- | --- |
| Reenviar o histórico a cada chamada | Na aplicação | Controle total do que é guardado e do que sai da retenção do provedor |
| `previous_response_id` | Na OpenAI, encadeando respostas | Depende de resposta armazenada. Com `store` falso, ou com Zero Data Retention, esse encadeamento deixa de ser a memória do produto |
| Conversations API | Na OpenAI até apagar | A tabela oficial de retenção marca `/v1/conversations` como não elegível a Zero Data Retention |
| Session do Agents SDK, como `SQLiteSession` | No armazenamento ligado pelo SDK | O exemplo oficial é local. Não é o banco do produto e não substitui o histórico exibido na interface |

A recomendação é a aplicação guardar as mensagens e o roteiro, e enviar ao modelo apenas a janela necessária, com `store` falso. Assim o histórico sobrevive à troca de modelo e não fica preso a uma resposta armazenada no provedor.

O tamanho da janela ainda não tem número aprovado. Enviar o histórico inteiro aumenta custo e pode estourar contexto em viagens muito editadas. A janela mínima segura é: roteiro corrente, últimas mensagens do par usuário-assistente e a lista de ressalvas.

## Ferramentas

Ferramenta é função da aplicação, com schema, que o modelo pede e o código executa. No guia de Structured Outputs, function calling é o caminho para consultar sistemas. A resposta final do roteiro continua sendo schema estrito, separada da chamada de ferramenta.

Conjunto inicial recomendado, todos somente leitura durante a conversa:

- resolver lugar por nome, cidade e país
- obter horário de um Place ID já resolvido
- estimar deslocamento entre Place IDs de um dia

O modelo não grava roteiro, não apaga conta e não escolhe o estado `aprovado`. Quem persiste a nova versão é a aplicação, depois da validação.

Limites necessários:

- a ferramenta não executa texto livre do usuário como consulta arbitrária a banco ou como código
- Place ID usado na ferramenta tem de ter sido resolvido nesta operação ou já pertencer ao roteiro
- quantidade máxima de chamadas por turno, para um pedido curto não disparar dezenas de consultas pagas ao Google
- resultado de ferramenta é dado não confiável no sentido de prompt injection: página ou nome de lugar não muda a política de validação

Busca na web hospedada pela OpenAI e interpretador de código não são necessários para ajustar um roteiro. Os dois ampliam retenção, custo e superfície de dado. Ficam de fora até um caso de uso aprovado.

## Loop do assistente

Um turno recomendado:

1. Classificar a intenção com as regras de [04-selecao-dinamica-de-modelos.md](04-selecao-dinamica-de-modelos.md).
2. Chamar o modelo com o roteiro corrente, a janela de histórico e as ferramentas de leitura.
3. Exigir um candidato completo do roteiro alterado, não um diff em texto solto.
4. Rodar a mesma validação de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).
5. Publicar a nova versão só em `aprovado` ou `aprovado_com_ressalvas`.
6. Guardar a mensagem do usuário e a resposta alinhada ao estado real. Se a validação bloquear, a mensagem do assistente diz que a alteração não foi aplicada.

A resposta mockada “Vou considerar essa alteração neste roteiro” afirma uma mudança que talvez não tenha passado. A resposta futura precisa dizer o que foi validado.

## Agente livre ou fluxo fechado

O Agents SDK oficial oferece um loop que chama ferramentas até uma resposta final, handoffs entre agentes e sessões. Isso serve para um assistente aberto. No ViaGen, o risco é o loop terminar com uma resposta convincente e pular a validação, se a validação for apenas mais uma ferramenta.

O desenho recomendado deixa o loop de ferramentas existir só para leitura de mapas. A saída do loop volta para o validador em código. Handoff para vários agentes especialistas não tem justificativa enquanto as tarefas forem gerar, ajustar e validar o mesmo objeto.

LangGraph expressaria esse turno como nós e uma aresta condicional depois da validação. A mesma fronteira pode ser uma função Python enquanto não houver checkpoint durável aprovado. Ver [03-estudo-langgraph.md](03-estudo-langgraph.md).

## Memória entre roteiros

O checkpointer do LangGraph lembra uma thread. Preferências de todas as viagens do usuário são outro dado: vivem no perfil e, no futuro, no banco da aplicação. Não devem ser inferidas em silêncio a partir de conversas antigas sem uma decisão de produto sobre o que pode ser reutilizado.

## Situação em 6 de novembro de 2026

A etapa 118 não abre o loop livre de ferramentas. O modelo declara, no campo `consulta`, no máximo uma leitura: pesquisar lugares, medir o deslocamento de um dia ou propor a ordem. O backend executa essa leitura com os serviços já existentes e grava só o texto verificado. Se o dia já tem distância e tempo no meio pedido, a medida não chama o Google. A geração de rascunho continua sem essa leitura. D14 e a questão 16 continuam sem aprovação, e a ordem sugerida não é gravada.
