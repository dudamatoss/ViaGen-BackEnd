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


## Situação em 18 de novembro de 2026 (Tarefa 10, etapa B1)

Sem ferramentas livres e sem migration. O fluxo continua com a classificação prévia; a etapa B2 a substitui por um turno único com ferramentas. Mudou:

- **Esclarecimento.** O backend monta uma pergunta objetiva a partir do código de recusa e do roteiro (`app/ia/esclarecimento.py`), com as alternativas reais. O texto do modelo não é usado nesses turnos.
- **Recomendação.** Categorias de busca ampliadas (bar, balada, museu, parque, compras, outros) filtradas no servidor por família de tipos do Places (B4.4: o `includedType` deixou de ser enviado, ver `docs/integracao-google-maps.md`). A busca considera a cidade citada, a cidade do dia e a vizinhança das atividades do dia. Os candidatos (com `place_id`) ficam no servidor (`app/ia/recomendacoes.py`, memória do processo, 30 minutos); o modelo só vê número, nome, endereço e categoria. A máscara paga não foi ampliada.
- **Sem estabelecimento de memória.** `app/ia/verificacao.py`: o texto livre do modelo só é publicado se todo estabelecimento citado constar do contexto ou de uma pesquisa desta conversa.
- **Memória.** A fala com cartão traz o resumo da alteração. O bloco `estado_da_conversa` leva ao modelo as últimas alterações (situação e resumo) e as recomendações numeradas.
- **Meia-noite.** Fim antes do início recusa só a operação, com pergunta; a resposta inteira do modelo não é mais descartada.
- **Cidade.** Plano e execução usam `cidade_da_viagem` (`app/ia/validacao.py`).
- **Instrução.** A mensagem atual do usuário não é rotulada como "dado, não instrução". O rótulo de dado fica nos dados de terceiros (contexto, histórico).
- **Custo.** Tokens por chamada em `chamadas_ia` e no log; `custo_dolar` segue nulo por falta de tabela de preços confiável.

Limites conhecidos, para B2/B3: o `place_id` não sobrevive a reinício nem a outro processo (a persistência durável exige migration); a verificação de nomes depende de o modelo declará-los; uma operação por plano; sem `ajustar_chegada`, cascata de horários nem `ajustar_ritmo` executáveis.


## Situação em 18 de novembro de 2026 (Tarefa 10, etapa B2): turno único com ferramentas

A classificação prévia em duas chamadas foi substituída por um turno único com function tools (Responses API), validado pelo backend. Isto altera o que as seções anteriores descreviam como "loop livre" e "uma leitura por turno": o laço continua **fechado e curto**.

- **Ferramentas** (`app/ia/ferramentas.py`): `pesquisar_lugares` (Google Places, candidatos com `ref`), `detalhes_do_lugar` (dados já pesquisados, sem nova consulta) e `propor_alteracao` (chama `planejar_alteracao` e devolve a validação ao modelo para reparar ou perguntar). Nenhuma grava roteiro, parada, trajeto, confirmação ou lugar. O modelo não recebe nem escolhe identificador do banco nem `place_id`: refere candidatos por `ref` (`b*` da busca do turno, `r*` da última lista mostrada).
- **Limites:** 4 chamadas ao modelo por turno (a última com `tool_choice="none"`), 6 ferramentas e 2 pesquisas. Uma alteração preparada por turno.
- **Intenção tipada** na saída final: `pergunta`, `recomendacao`, `alteracao`, `informacao_nova`, `esclarecimento`. O servidor corrige a intenção quando o fato a contradiz.
- **O que o servidor escreve.** Nome, endereço, nota, preço e horário de cada lugar recomendado (`app/ia/turno.py`), a pergunta de esclarecimento (`app/ia/esclarecimento.py`) e a fala de um turno com cartão. O texto livre do modelo passa por checagem de nome próprio (`app/ia/verificacao.py`) e por um detector de "afirmou que fez".
- **Publicação e confirmação** continuam como antes: a IA só propõe, o cartão é a confirmação, a execução é o endpoint com botão, idempotente (409) e com posse.
- **Chave de retorno:** `VIAGEN_ASSISTENTE_MODO=legado` volta à classificação em duas chamadas e às regex de apoio (horário inequívoco, cancelar pendente, chips). Ficam até a bateria B com o modelo real; depois da bateria, o caminho legado e as regex podem ser removidos.
- **Não verificado com a API real:** o formato dos itens de ferramenta devolvidos ao modelo com `store=false` (`function_call` sem `id` e `function_call_output`) foi implementado conforme a documentação, mas só foi exercitado com cliente falso. A bateria B (autorização pendente) é quem confirma.


## Situação em 18 de novembro de 2026 (Tarefa 10, etapa B3): plano composto

- **Plano de N operações** (`app/ia/composto.py`): a ferramenta `propor_alteracao` passa a receber `operacoes[]` (1 a 8). Cada operação é planejada por `planejar_alteracao` sobre o **estado resultante da anterior** (contexto em memória atualizado com a mesma `aplicar` da execução). Uma recusa derruba o plano inteiro, com a pergunta certa. Um pedido simples isolado continua sendo o plano de sempre.
- **Instruções expandidas pelo servidor** em operações simples: `ajustar_chegada`, `deslocar_a_partir_de`, `ajustar_ritmo` (tranquilo/movimentado). O movimentado só inclui lugares de candidatos verificados do Places. O motivo de cada mudança vai no texto do cartão; nada é apagado fora dele.
- **Persistência:** coluna JSONB `confirmacoes.operacoes` (uma linha por plano; migration `2026-11-18-confirmacoes-plano-composto.sql`). A execução aplica as operações em ordem sobre cópias (`aplicar_varias`), confere o dia final (cronologia e sobreposição) e faz **uma** sincronização e **um** commit. Hash de estado, `FOR UPDATE`, validade e `409` não mudaram. A parada incluída tem o id fixado no plano (`id_da_nova_parada`).
- `adaptar_preferencias` foi substituída por `ajustar_ritmo`.
- **Limites conhecidos:** a política de `ajustar_chegada` e a prioridade de retirada do ritmo tranquilo são regras determinísticas e simples (documentadas no cartão), não preferência aprendida; não há remarcação inteligente entre dias além de "mesmo horário no dia seguinte"; o formato das chamadas de ferramenta com a API real segue sem validação (bateria B).
