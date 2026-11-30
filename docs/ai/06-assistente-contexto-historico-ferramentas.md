# Assistente com contexto, histórico e ferramentas

O frontend já separa o assistente por roteiro. A mensagem inicial oferece reorganizar dias, incluir atrações, mudar o ritmo ou adaptar o orçamento. As sugestões prontas são incluir atrações, ritmo mais tranquilo e reduzir orçamento. O assistente real está implementado em `app/ia/assistente.py` e `POST /viagens/{id}/assistente` (ver as seções de situação abaixo; o mock do frontend foi substituído). As seções de desenho a seguir são o raciocínio original: onde uma seção de situação posterior as contradiz, vale a posterior.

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

Interpretador de código não é necessário para ajustar um roteiro e fica de fora. A **busca na web hospedada pela OpenAI** foi aprovada pela responsável em 26/11/2026 (Tarefa 16, D1) para fatos práticos de viagem (preço de ingresso etc.), **atrás de flag desligada por padrão**, em chamada isolada e com custo limitado: ver `docs/ai/14-busca-web-do-assistente.md`. O roteiro continua sem ser alterado por ela.

## Loop do assistente

Um turno recomendado:

1. Classificar a intenção com as regras de [política de modelos](README.md#política-de-modelos).
2. Chamar o modelo com o roteiro corrente, a janela de histórico e as ferramentas de leitura.
3. Exigir um candidato completo do roteiro alterado, não um diff em texto solto.
4. Rodar a mesma validação de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).
5. Publicar a nova versão só em `aprovado` ou `aprovado_com_ressalvas`.
6. Guardar a mensagem do usuário e a resposta alinhada ao estado real. Se a validação bloquear, a mensagem do assistente diz que a alteração não foi aplicada.

A resposta mockada “Vou considerar essa alteração neste roteiro” afirma uma mudança que talvez não tenha passado. A resposta futura precisa dizer o que foi validado.

## Agente livre ou fluxo fechado

O Agents SDK oficial oferece um loop que chama ferramentas até uma resposta final, handoffs entre agentes e sessões. Isso serve para um assistente aberto. No ViaGen, o risco é o loop terminar com uma resposta convincente e pular a validação, se a validação for apenas mais uma ferramenta.

O desenho recomendado deixa o loop de ferramentas existir só para leitura de mapas. A saída do loop volta para o validador em código. Handoff para vários agentes especialistas não tem justificativa enquanto as tarefas forem gerar, ajustar e validar o mesmo objeto.

LangGraph expressaria esse turno como nós e uma aresta condicional depois da validação. A mesma fronteira pode ser uma função Python enquanto não houver checkpoint durável aprovado. Ver [decisão sobre bibliotecas](README.md#decisão-sobre-bibliotecas).

## Memória entre roteiros

O checkpointer do LangGraph lembra uma thread. Preferências de todas as viagens do usuário são outro dado: vivem no perfil e, no futuro, no banco da aplicação. Não devem ser inferidas em silêncio a partir de conversas antigas sem uma decisão de produto sobre o que pode ser reutilizado.

## Situação em 6 de novembro de 2026 (etapa 118; superada pela etapa B2 abaixo)

A etapa 118 não abre o loop livre de ferramentas. O modelo declara, no campo `consulta`, no máximo uma leitura: pesquisar lugares, medir o deslocamento de um dia ou propor a ordem. O backend executa essa leitura com os serviços já existentes e grava só o texto verificado. Se o dia já tem distância e tempo no meio pedido, a medida não chama o Google. A geração de rascunho continua sem essa leitura. D14 e a questão 16 continuam sem aprovação, e a ordem sugerida não é gravada.


## Situação em 18 de novembro de 2026 (Tarefa 10, etapa B1)

Sem ferramentas livres e sem migration. O fluxo continua com a classificação prévia; a etapa B2 a substitui por um turno único com ferramentas. Mudou:

- **Esclarecimento.** O backend monta uma pergunta objetiva a partir do código de recusa e do roteiro (`app/ia/esclarecimento.py`), com as alternativas reais. O texto do modelo não é usado nesses turnos.
- **Recomendação.** Categorias de busca ampliadas (bar, balada, museu, parque, compras, outros) filtradas no servidor por família de tipos do Places (B4.4: o `includedType` deixou de ser enviado, ver `docs/integracao-google-maps.md`). A busca considera a cidade citada, a cidade do dia e a vizinhança das atividades do dia. Os candidatos (com `place_id`) ficam no servidor (`app/servicos/recomendacoes.py`, memória do processo, 30 minutos); o modelo só vê número, nome, endereço e categoria. A máscara paga não foi ampliada.
- **Sem estabelecimento de memória.** `app/ia/verificacao.py`: o texto livre do modelo só é publicado se todo estabelecimento citado constar do contexto ou de uma pesquisa desta conversa.
- **Memória.** A fala com cartão traz o resumo da alteração. O bloco `estado_da_conversa` leva ao modelo as últimas alterações (situação e resumo) e as recomendações numeradas.
- **Meia-noite.** Fim antes do início recusa só a operação, com pergunta; a resposta inteira do modelo não é mais descartada.
- **Cidade.** Plano e execução usam `cidade_da_viagem` (`app/servicos/lugar_da_viagem.py`).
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

- **Plano de N operações** (pacote `app/ia/composto/`: `planejamento.py` planeja, `expansoes.py` expande as instruções, `contexto_em_memoria.py` aplica cada operação ao estado, `horarios.py`, `hospedagem.py`, `linguagem.py`, `escopo.py` e `tipos.py` completam): a ferramenta `propor_alteracao` passa a receber `operacoes[]` (1 a 8). Cada operação é planejada por `planejar_alteracao` sobre o **estado resultante da anterior** (contexto em memória atualizado com a mesma regra da execução (`aplicar_ao_contexto`)). Uma recusa derruba o plano inteiro, com a pergunta certa. Um pedido simples isolado continua sendo o plano de sempre.
- **Instruções expandidas pelo servidor** em operações simples: `ajustar_chegada`, `deslocar_a_partir_de`, `ajustar_ritmo` (tranquilo/movimentado). O movimentado só inclui lugares de candidatos verificados do Places. O motivo de cada mudança vai no texto do cartão; nada é apagado fora dele.
- **Persistência:** coluna JSONB `confirmacoes.operacoes` (uma linha por plano; migration `2026-11-18-confirmacoes-plano-composto.sql`). A execução aplica as operações em ordem sobre cópias (`aplicar_varias`), confere o dia final (cronologia e sobreposição) e faz **uma** sincronização e **um** commit. Hash de estado, `FOR UPDATE`, validade e `409` não mudaram. A parada incluída tem o id fixado no plano (`id_da_nova_parada`).
- `adaptar_preferencias` foi substituída por `ajustar_ritmo`.
- **Limites conhecidos:** a política de `ajustar_chegada` e a prioridade de retirada do ritmo tranquilo são regras determinísticas e simples (documentadas no cartão), não preferência aprendida; não há remarcação inteligente entre dias além de "mesmo horário no dia seguinte"; o formato das chamadas de ferramenta com a API real segue sem validação (bateria B).


## Situação em 20 de novembro de 2026 (Tarefa 11, etapa B1)

- **D1:** `ajustar_chegada` reorganiza só o dia citado; atividade que não cabe gera a pergunta `chegada_atividade_nao_cabe` (retirar / passar para o dia N / manter e ajustar). O item ganha `se_nao_couber` (`retirar` ou `passar_para_dia`, com `numero_do_dia_destino`). `transferir_entre_dias` automático foi removido da expansão.
- **D2:** `guarda_de_escopo` (`app/ia/composto/escopo.py`) pergunta quando o plano altera dia que a mensagem não citou ou retira/troca atividade não citada (`escopo_nao_pedido`); `guarda_de_troca` deixou de ser desligada por pedido de chegada/ritmo. Escopo amplo ("tudo", "do zero") libera.
- **D3:** `app/servicos/resumo_da_alteracao.py` monta o resumo estruturado; `plano.resumo` e a fala com cartão ficam curtos (≤ 480 / ≤ 600 caracteres, sem lista numerada). A prosa sem cartão passa por `limitar_fala` (600 caracteres, 6 linhas, 4 itens); máximo de 4 lugares recomendados.
- **D4:** `app/ia/viabilidade.py` recusa com `inviavel_geografico` a atividade em cidade fora da viagem e do dia; cidade da viagem mas fora do dia vira aviso. Sem medida de tempo entre cidades: nada é inventado. Nenhuma chamada paga.
- **Prompt:** `INSTRUCOES_DO_TURNO` ganhou as regras de escopo, de realidade da viagem e de formato do texto.
- **Limites:** a detecção de dia citado é por padrões de texto (dia N, ordinal + dia, último dia); sem aprendizado. Validação com o modelo real não foi feita (sem chamadas pagas).

### Correções da revisão (Tarefa 11, etapa B3)

- Resposta à pergunta da guarda de escopo autoriza o escopo oferecido; origem de atividade nomeada não precisa ser citada; ritmo sem dia com dia citado pergunta; verbo genérico ("muda o") não licencia remoção; datas ("dia 15/12") e números fora da viagem não viram dia; ordinais coordenados ("primeiro e segundo dia") valem.
- `ajustar_chegada`: `se_nao_couber` aceita `manter` (diz até que horas chegar e pergunta o novo horário); destino inválido vira pergunta `dia_inexistente`.
- Cartão: notas técnicas em `plano.detalhes`; retirada só em `afetadas`; `motivo` sem nomes.
- D12: lugar verificado até 100 km das paradas da viagem é aceito com aviso (plano e execução usam `servicos/lugar_da_viagem.py:lugar_proximo_da_viagem`, importada por `ia/validacao.py`); acima disso e fora dos destinos, `inviavel_geografico`.
- `limitar_fala` nunca corta a pergunta final. `ia/verificacao.py`: pergunta que começa com palavra de ligação ("Diferente em quê…?") não é tratada como nome próprio.
- Disponibilidade: erro de serviço do Google não vira "identificação falhou" (`IdentificacaoDeParada.nao_consultadas`); falhas da geração também contam; memória com limite de 5000 e premissa de um único processo (D13).

### Ajustes B12 (Tarefa 11)

- Verificação de nomes: "Em Roma, …"/"Para Roma, …" com a dica do servidor passa (abertura comum + cidade da dica); "Cantina Roma" segue barrado. Sinal fraco de refeição barra "Aprazível no centro para jantar?" sem reabrir "Diferente em quê…?", "Ideias para jantar?", "Sábado para jantar?".
- Guarda de escopo: retirada negada com nome citado ("não tira o mosteiro, tira a torre", com ou sem separador) só licencia a outra atividade.
- "sim" digitado com pergunta pendente responde à pergunta (a pergunta pendente é sempre mais recente que qualquer cartão).
