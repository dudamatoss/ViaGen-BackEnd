# 14. Busca na web do assistente (Tarefa 16, decisão D1 da responsável, 26/11/2026)

**Estado: implementada, DESLIGADA por padrão** (`VIAGEN_BUSCA_WEB_ATIVA=false`). Nenhuma chamada real foi feita
(testes só com mocks). Ligar em produção e validar com o modelo real exige nova autorização e custo informado antes.

## Para que serve
Fatos práticos que o Google Places não traz: **preço de ingresso**, regras de entrada, como chegar, informação prática do
destino. O Places só devolve faixa de preço (`$`–`$$$$`), horário, nota e site. Sem a busca, o assistente responde com o
que tem, **diz que não confirmou** o dado e aponta o `site_oficial` do lugar (campo `websiteUri` do Places, `https`).

## Como funciona
1. O modelo chama a ferramenta de função `pesquisar_na_web(consulta)` (só oferecida com a flag ligada).
2. O servidor executa `app/ia/busca_web.py`: cache → cota → **chamada isolada** à Responses API com a ferramenta hospedada
   `web_search` (`search_context_size` = `VIAGEN_BUSCA_WEB_CONTEXTO`, padrão `low`), **sem nenhuma ferramenta de função**,
   `store=False`, `max_tool_calls=2`, prazo 40 s.
3. Volta ao turno principal só um **dado**: resumo (≤ 1200 caracteres), até 3 fontes `https` (`url_citation`) e a data da
   consulta (escrita pelo servidor). Sem fonte verificável, **não há resultado** (nada é entregue como confirmado).
4. O servidor acrescenta ao texto "Fonte: <domínio> (consultado em dd/mm/aaaa)." (fica no histórico) e devolve
   `fontes: [{titulo, url}]` e `consultado_em` na resposta do turno (aditivo; não são gravados em tabela: sem migration).

## Segurança (prompt injection)
- A página é texto de terceiros. A busca roda **isolada**: nem o conteúdo nem uma instrução dele alcançam
  `propor_alteracao`, `pesquisar_lugares` ou qualquer escrita. O resultado é marcado `fonte_externa_nao_confiavel`.
- O roteiro só muda por `propor_alteracao` com `lugar_ref` verificado e confirmação **pelo botão** (inalterado).
- URLs: só `https`, com domínio, sem credencial, sem espaço, ≤ 500 caracteres; vêm da pesquisa, nunca do texto do modelo.
- Nunca vai dado pessoal à busca: só assunto + lugar (instrução da ferramenta; o histórico não é enviado).

## Custo e limites (conferir a tabela oficial da OpenAI na data; valores aqui são ordem de grandeza)
- Cobrança: taxa por chamada da ferramenta `web_search` (ordem de **US$ 10 por 1.000 chamadas**) **mais** os tokens do modelo
  e do conteúdo recuperado. Uma busca = 1 chamada à ferramenta (até 2 com `max_tool_calls`) + 1 chamada ao modelo.
- **1 busca web por turno** (`MAXIMO_DE_BUSCAS_WEB_POR_TURNO`), **cache de 6 h** por (viagem, conta, consulta normalizada)
  e **cota diária por conta**: `VIAGEN_LIMITE_BUSCA_WEB_DIA` (padrão 15 em 24 h, contador em memória como os demais,
  `app/limitador.py`, categoria `busca_web`). Cota esgotada ou falha do provedor: o turno segue sem a busca e o assistente
  diz que não confirmou (aviso "Não consegui confirmar essa informação em fontes externas agora.").
- Estimativa de teto por conta/dia com os padrões: 15 buscas ⇒ ordem de US$ 0,15 em taxa de ferramenta + tokens.

## Resposta com fonte e reaproveitamento (Tarefa 16, rodada 3)
- **Nome não verificado com fonte válida:** a resposta NÃO é trocada inteira pela frase fixa. Saem só as frases com nome não verificado; ficam as que **atribuem a informação à fonte** ("segundo o site oficial…") e só usam nomes que constam do resumo da busca, sem elogio/qualidade. Se nada sobrar, ou sem fonte válida, vale a frase fixa (comportamento seguro anterior). Log: `texto redigido motivo=nomes_nao_verificados_com_fonte nomes=<n> frases_mantidas=<n> fontes=<n>`.
- **Última busca da conversa:** o resultado fica por (viagem, conta) com TTL de 6 h (3 últimos). Uma nova consulta o reaproveita, sem chamar a web nem gastar cota, quando o **núcleo** coincide (tokens sem ligações/tipos genéricos/ruído; preço = valor = custa; ingresso = entrada) ou um contém o outro e a sobra é só nome geográfico da viagem. Assunto diferente (preço × horário, Louvre × Orsay) não reaproveita. Some ao excluir a conversa/viagem.

## Cobrança da cota
A cota é cobrada **só quando a chamada ao provedor realmente sai** (resposta do cache não gasta). Falha do provedor depois de
cobrada consome a cota (conservador). Sem função de cobrança instalada (`cota_do_assistente`), a busca **não roda**
(fechada por padrão: job, script ou rota nova sem cota não fazem busca paga).

## Retenção e LGPD
Risco residual: a `consulta` é escrita pelo modelo e, se a pessoa digitar dado pessoal na pergunta, só a instrução da ferramenta o impede de ir à busca. A consulta (assunto + lugar) sai para a OpenAI e para os sites consultados pelo provedor. `store=false` não é garantia de
retenção zero (ver `docs/lgpd/mapeamento.md`, seção 7). Registrar na política de privacidade antes de ligar.

## Como ligar (somente com autorização)
`VIAGEN_BUSCA_WEB_ATIVA=true` (+ opcionais `VIAGEN_LIMITE_BUSCA_WEB_DIA`, `VIAGEN_BUSCA_WEB_CONTEXTO`). Validação real:
descrever o cenário e o custo estimado à responsável e aguardar autorização.

## Tarefa 20 (07/12/2026)
- **Oficial:** só o servidor marca (`app/ia/fonte_oficial.py`): host da fonte igual ao do `websiteUri` do lugar perguntado, ou subdomínio; plataformas e revendedores nunca. Oficiais primeiro, entre até 10 citações; saem no máximo 3. Sem fonte oficial, "site oficial" no texto vira "site consultado".
- **Busca garantida:** em pergunta de preço/ingresso, se o modelo for responder sem pesquisar, há uma rodada forçada (com a rodada de resposta depois). Continua 1 busca por turno e a mesma cota.
- **Site do lugar:** se ele não está em cache, o servidor faz **1 consulta ao Places** (cota do Google). Custa a mais que antes: uma Text Search e, no pior caso, até duas rodadas extras do modelo.
- **Sem valor confirmado:** o site informado pelo Google Maps vai em `fontes[]` mesmo sem `detalhes_do_lugar`.
- Resumo da fonte até 2000 caracteres e saída até 2000 tokens. **Não validado com o provedor real** (só dublês).
