# Arquitetura de integração com IA

Data do plano: **4 de novembro de 2026**.

Este documento descreve como a integração com a OpenAI se encaixa no backend. Ele não aprova as decisões D1 a D18 e não cria tabela nem assistente. As decisões D1 a D18 continuam **recomendadas**, **adiadas** ou **rejeitadas para a primeira versão** em [10-decisoes-arquiteturais.md](10-decisoes-arquiteturais.md). As pendências de [12-questoes-em-aberto.md](12-questoes-em-aberto.md) continuam abertas.

Em 4 de novembro de 2026, a etapa 107 acrescentou a infraestrutura do cliente. A etapa 109 acrescentou a estrutura de prompts. A etapa 110 acrescentou a geração de um rascunho, descrita em Fluxo de geração implementado. A etapa 111 acrescentou o turno do assistente, descrito em Fluxo de conversa implementado. A etapa 112 interpreta um pedido de alteração e devolve um plano validado, descrito em Fluxo de interpretação de alteração implementado. Esse plano não grava parada, dia, proposta nem trajeto.

Os estudos de geração, assistente, mapas, segurança e bibliotecas permanecem a fonte do desenho funcional: [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md), [06-assistente-contexto-historico-ferramentas.md](06-assistente-contexto-historico-ferramentas.md), [07-integracao-fastapi-postgresql-google-maps.md](07-integracao-fastapi-postgresql-google-maps.md), [08-seguranca-privacidade-testes-observabilidade-custos.md](08-seguranca-privacidade-testes-observabilidade-custos.md) e [09-comparacao-de-bibliotecas.md](09-comparacao-de-bibliotecas.md).

## 1. Arquitetura proposta

A integração fica ao lado dos serviços de domínio. O roteador autentica e chama um orquestrador. O orquestrador lê o que a conta pode ver, monta um contexto mínimo, pede um candidato ao cliente da OpenAI e só então grava o resultado pelos serviços que já conferem a posse.

```mermaid
flowchart LR
    subgraph api [API]
        Rota[Roteador autenticado]
    end
    subgraph dominio [Serviços já existentes]
        Viagem[Viagem Destino Proposta Dia Parada Trajeto]
        Chat[Conversa Mensagem]
        Trabalho[Geracao ChamadaIA AvisoRoteiro]
        Perfil[Preferencia]
    end
    subgraph ia [Integração futura]
        Orquestra[Orquestrador]
        Contexto[Montagem de contexto]
        Prompts[Instruções e contratos]
        Valida[Validação do candidato]
        Cliente[Cliente OpenAI]
    end
    Rota --> Orquestra
    Orquestra --> Viagem
    Orquestra --> Chat
    Orquestra --> Perfil
    Orquestra --> Contexto
    Contexto --> Prompts
    Prompts --> Cliente
    Cliente --> Valida
    Valida --> Trabalho
    Valida --> Viagem
    Valida --> Chat
```

O modelo não recebe sessão de banco, repositório nem permissão de escrita. O módulo de prompts já existe e devolve um pedido pronto. A seta desse módulo até o cliente continua futura: nada em `app/ia/prompts/` chama a OpenAI. Ferramenta, se um dia existir, é função de leitura chamada pelo orquestrador, com o mesmo limite de posse da conta. A publicação do roteiro continua sendo escrita da aplicação, depois da validação de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).

## 2. Responsabilidade de cada componente

### Cliente da OpenAI

`app/ia/cliente.py` guarda um `AsyncOpenAI` do processo e expõe a verificação de comunicação. Ainda não escolhe esforço, não pede schema estrito e não lê uso de tokens. Não escolhe o que gravar e não conhece viagem.

A chave entra por `Configuracao`, no mesmo padrão de `viagen_jwt_segredo`: variável `OPENAI_API_KEY`, `repr=False`, sem valor no exemplo versionado. A ausência da chave não impede a subida da aplicação, em nenhum ambiente. Quem chamar a verificação recebe a falha de chave ausente. Tornar a chave obrigatória fora de `local` continua sem decisão.

`OPENAI_MODEL` também fica vazio até o ambiente defini-lo. O código não grava identificador de 19 de outubro de 2026. Esforço e preço continuam fora desta infraestrutura.

### Orquestrador

Uma função por fluxo: gerar roteiro, responder no assistente, aplicar alteração. Ela usa os serviços atuais com o id do token. Não duplica `pertence_ao_usuario` nem abre SQL próprio.

A ordem segura é: autorizar e carregar o recorte, registrar a `Geracao` como `pendente` e depois `em_andamento`, chamar o cliente, registrar cada `ChamadaIA`, validar, e só então gravar proposta, dias, paradas, trajetos e avisos. Falha no meio deixa a geração em `falhou` ou `bloqueada` e não marca proposta como atual.

### Montagem de contexto

`ContextoServico`, em `app/ia/contexto.py`, lê a viagem de quem pede e devolve `ContextoDaViagem`. O recorte traz preferências, viagem, destinos, pontos escolhidos, a proposta vigente, dias, paradas, lugares ligados, deslocamentos e avisos dessa proposta. A janela do histórico da conversa continua na questão 26 e não entra neste objeto.

Ficam de fora e-mail, telefone, senha, hash, foto, `id_do_usuario` e chave. Também ficam de fora a chave `id_google`, o tipo e a data da consulta do lugar, e o identificador da chamada no aviso. O Place ID escolhido no questionário entra como `place_id` ou `place_id_da_cidade`. O detalhe dos campos e das ausências está na seção Serviço de contexto.

### Validação

A primeira camada é código determinístico, descrita em [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md): forma, duração, datas, destinos, viajantes, orçamento e sobreposição de horários. Lugar, horário e deslocamento dependem de Google Maps, decisão D4 ainda recomendada, e das questões 12 a 17. Enquanto isso não for aprovado, o candidato não pode chegar ao estado `aprovado` nem `aprovado_com_ressalvas`.

O resultado da validação vira `AvisoRoteiro` na proposta: `conferencia` em `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` ou `trajeto`; `decisao` em `nao_mostrar` ou `mostrar_com_aviso`. Aviso bloqueante impede a proposta de ficar `atual`.

### API

Os roteadores atuais de conta, planejamento, catálogo e assistente autenticam com `obter_usuario_atual` e delegam a posse ao serviço. O cadastro manual de geração não chama modelo. A geração de rascunho está em `POST /viagens/{id_da_viagem}/geracoes/roteiro`. O turno do assistente está em `POST /viagens/{id_da_viagem}/assistente`. Quando o turno classifica a mensagem como alteração, a mesma rota devolve o plano. Não há rota que execute a alteração.

## 3. Fluxo de geração de roteiros

```mermaid
sequenceDiagram
    participant Rota
    participant Orquestra
    participant Servicos
    participant Cliente
    participant Valida
    Rota->>Orquestra: id do token e id da viagem
    Orquestra->>Servicos: viagem, destinos e preferências da conta
    Orquestra->>Servicos: Geracao pendente, origem planejamento_inicial
    Orquestra->>Cliente: contexto mínimo e schema do candidato
    Cliente-->>Orquestra: candidato ou falha
    Orquestra->>Servicos: ChamadaIA com motivo gerar_roteiro
    Orquestra->>Valida: candidato
    alt candidato aceito depois das camadas
        Valida->>Servicos: proposta, dias, paradas, trajetos e avisos
        Orquestra->>Servicos: Geracao concluida e id_proposta_gerada
    else bloqueio ou falha
        Orquestra->>Servicos: Geracao bloqueada ou falhou, sem proposta atual
    end
```

O desenho acima é o alvo com mapas e publicação. O que a etapa 110 grava está em Fluxo de geração implementado: a proposta nasce `rascunho`, `atual` fica falso, e não há trajeto nem linha em `avisos_roteiro`.

A proposta publicada usa os status que o banco já aceita: `rascunho`, `aprovado`, `aprovado_com_ressalvas` e `bloqueado`. Só `aprovado` e `aprovado_com_ressalvas` podem ser `atual`. Cada proposta entra em no máximo uma geração, pelo índice `indice_unica_proposta_gerada`.

Reparo é outra `ChamadaIA` com motivo `corrigir_roteiro`, limitada pelo teto ainda não aprovado em D8. Esgotado o teto, a geração fica `bloqueada` e a interface não recebe o candidato bruto, conforme D18.

## 4. Fluxo de conversação

Cada viagem tem no máximo uma conversa. As falas ficam em `mensagens`, com `quem_escreveu` em `usuario` ou `assistente`. A ordem é calculada pelo serviço. O histórico enviado ao modelo é uma janela montada pela aplicação, com `store` falso, como recomenda D5. A memória do produto não usa Conversations API, Assistants API nem `previous_response_id`.

```mermaid
sequenceDiagram
    participant Rota
    participant Orquestra
    participant Servicos
    participant Cliente
    Rota->>Orquestra: id do token, viagem e texto
    Orquestra->>Servicos: conversa da viagem e janela de mensagens
    Orquestra->>Servicos: mensagem do usuário
    Orquestra->>Servicos: Geracao em_andamento, origem ajuste_do_assistente
    Orquestra->>Cliente: viagem, proposta vigente, janela e pedido
    Cliente-->>Orquestra: texto alinhado ao resultado, ou falha
    Orquestra->>Servicos: ChamadaIA e mensagem do assistente
```

O desenho acima é o alvo com ferramentas e alteração do roteiro. O turno gravado na etapa 111 está em Fluxo de conversa implementado. A etapa 112 acrescenta a interpretação, em Fluxo de interpretação de alteração implementado: ela estrutura e valida o pedido, sem executar ferramenta e sem gravar parada.

O contexto do turno pode incluir a proposta `atual`, os dias, as paradas, os trajetos, os avisos e as preferências que mudam o roteiro. Outra viagem da mesma conta não entra. Conversa de outra conta não entra: a leitura continua em `ConversaServico` e `MensagemServico`.

## 5. Fluxo de alteração de roteiros

O assistente devolve um candidato completo do roteiro alterado, não um diff em texto solto. O orquestrador compara esse candidato com a proposta vigente e traduz a diferença em operações que os serviços já conhecem:

| Pedido | Efeito, só depois da validação |
| --- | --- |
| Incluir atividade | Nova parada no dia, com lugar já resolvido pela aplicação |
| Remover parada | Exclusão da parada; trajetos ligados saem pelo banco |
| Reordenar | Nova `ordem_no_dia` dentro do mesmo dia |
| Trocar local | Atualização de nome, cidade, país e `id_lugar` da parada |
| Redistribuir dias | Paradas movidas entre dias da mesma proposta, com trajetos refeitos |
| Adaptar preferências | Novo candidato gerado com o perfil já gravado, mesma validação |

Nenhuma dessas escritas ocorre na primeira resposta do modelo. A etapa 112 para antes delas: o plano pode ficar `validada`, mas `executada` e `pode_executar` permanecem falsos. A validação do alvo, quando a execução existir, roda antes. Uma falha bloqueante grava aviso com `nao_mostrar` e deixa a proposta vigente intocada. Uma ressalva compatível com `mostrar_com_aviso` só publica se o status `aprovado_com_ressalvas` estiver aceito. A questão 5 ainda não responde se a ressalva pode ser mostrada.

A ordem entre dias continua fora. A etapa 117 só devolve uma proposta dentro de um dia e não grava. D14 segue adiada e a questão 16 segue aberta. O modelo não chama `reordenar` nem apaga parada por conta própria.

## 6. Estratégia de persistência

As tabelas atuais bastam. Não há coluna nova neste plano.

| Registro | Uso na integração |
| --- | --- |
| `conversas` | Uma conversa por viagem. Nasce pela aplicação, não pelo provedor |
| `mensagens` | Falas exibidas. `id_da_geracao` no cadastro liga a fala a uma tentativa da mesma viagem |
| `geracoes` | Uma tentativa. `origem` é `planejamento_inicial` ou `ajuste_do_assistente`. `status_geracao` percorre `pendente`, `em_andamento`, `concluida`, `bloqueada` e `falhou`. `id_proposta_gerada` aponta para a proposta produzida. Na geração implementada, essa proposta é `rascunho` e não é a vigente |
| `chamadas_ia` | Uma linha por chamada ao modelo. `motivo` é `extrair_dados`, `gerar_roteiro` ou `corrigir_roteiro`. `resultado` é `concluida`, `falhou` ou `recusada` |
| `avisos_roteiro` | Achados da validação, ligados à proposta e, quando couber, à chamada e à parada |
| `propostas`, `dias_roteiro`, `paradas`, `trajetos`, `lugares` | Roteiro que o usuário pode ver, escrito pelos serviços atuais |

`texto_enviado_para_ia`, `texto_reusado` e `texto_resposta` são contagens, não o texto enviado nem a resposta. `custo_dolar` guarda a estimativa em `numeric(12, 6)`. O corpo do prompt e o corpo integral do roteiro candidato não têm coluna e não devem ser inventados em log. `modelo`, `fornecedor`, `esforco` e `modo_de_raciocinio` já existem em `chamadas_ia`.

A geração que falha permanece, com `codigo_erro` curto, para rastrear a tentativa sem publicar proposta. Apagar a viagem apaga conversa, mensagens, gerações e chamadas pela cascata já definida. Apagar a chamada esvazia `avisos_roteiro.id_chamada`. Apagar a parada apaga o aviso ligado a ela.

Os serviços de mensagem, geração e chamada ainda copiam o objeto inteiro na atualização, e por isso o `PATCH` dessas três entidades não está publicado. O orquestrador futuro deve chamar métodos de domínio que gravem só o campo necessário, ou esperar essa leitura parcial. Não deve contornar o serviço com SQL.

## 7. Estratégia de validação das respostas

A leitura em `app/ia/prompts/saida.py` só confere a forma do texto. Ela não executa as camadas abaixo e não muda o status da proposta. JSON aceito nessa leitura continua aguardando validação.

1. O cliente pede saída estruturada. JSON que não obedece ao schema do candidato encerra a chamada como `recusada` ou entra em reparo, dentro do teto.
2. A camada de forma confere duração, datas, destinos, viajantes, orçamento e horários do mesmo dia, sem modelo e sem mapa.
3. A camada de lugar e a camada de deslocamento só rodam com a integração de mapas aprovada. Até lá, a proposta permanece `rascunho` ou `bloqueado`.
4. A etapa 110 executa as camadas 1 e 2 em `app/ia/prompts/saida.py` e `app/ia/validacao.py`. Ela não grava `avisos_roteiro`: sem mapas, o texto do modelo não escolhe `decisao`. A proposta aceita permanece `rascunho`.
5. A proposta só vira `atual` pelos serviços que já exigem status aprovado. O modelo não envia esse status.

Recusa do provedor, prazo estourado e resposta truncada seguem o mesmo fim: nenhuma parada nova é gravada e a mensagem do assistente, quando houver, descreve a falha sem repetir o candidato.

## 8. Tratamento de erros

| Situação | Efeito |
| --- | --- |
| Token ausente ou inválido na rota futura | `401`, antes de carregar a viagem |
| Viagem ou conversa de outra conta | `404`, pelo serviço já existente |
| Provedor indisponível ou prazo estourado | `ChamadaIA.resultado = falhou`, `Geracao.status_geracao = falhou`, sem proposta atual |
| Recusa ou schema inválido | `ChamadaIA.resultado = recusada`; reparo se ainda houver cota; senão geração `bloqueada` |
| Validação bloqueante | Geração `bloqueada`, avisos gravados, proposta vigente preservada |
| Conflito de proposta já ligada a outra geração | `409`, a segunda publicação não ocorre |
| Texto de erro | `codigo_erro` curto, no formato que o schema já aceita. Sem chave, sem prompt e sem corpo da resposta |

A geração implementada abre uma sessão para registrar a tentativa, fecha essa sessão antes da OpenAI e abre outra só para gravar o rascunho. Fila durável continua adiada em D12 e na questão 23. `BackgroundTasks` não substitui essa fila.

## 9. Segurança e controle de custos

- A chave fica só no ambiente do backend. O navegador não a recebe.
- O contexto é montado depois da autorização e contém só o recorte da viagem da conta.
- O cliente não oferece consulta livre ao banco nem ferramenta de escrita.
- Observações e mensagens são texto do usuário. Entram no contexto daquela viagem, com tamanho limitado pela aplicação. As colunas de texto hoje não têm teto; o número do limite ainda não está decidido.
- Contagens e `custo_dolar` são gravados em `chamadas_ia` a cada chamada. O teto diário e a escalada de modelo continuam em D8 e nas questões 8 a 11, sem número aprovado.
- `store: false` é a recomendação de D5 e de [08-seguranca-privacidade-testes-observabilidade-custos.md](08-seguranca-privacidade-testes-observabilidade-custos.md). Zero Data Retention continua na questão 18.
- Log operacional não leva prompt, roteiro integral nem chave.
- Teste da integração usa cliente falso. Nenhum teste desta etapa chama a rede do provedor.

## 10. Estrutura de diretórios sugerida

```text
app/ia/cliente.py              existe: cliente e verificação, sem regra de viagem
app/ia/erros.py                existe: falhas classificadas, sem detalhe do provedor
app/ia/verificar.py            existe: execução manual, fora da suíte
app/ia/contexto.py             existe: recorte da viagem, sem chamada a modelo
app/ia/prompts/                existe: instruções, recorte para o modelo e contratos de saída
app/ia/validacao.py            existe: fidelidade do candidato à viagem, sem mapa e sem gravação
app/ia/orquestrador.py         existe: geração de rascunho
app/ia/assistente.py           existe: turno de conversa; interpreta alteração e não a executa
app/ia/alteracao.py            existe: plano validado, sem gravação de roteiro
app/esquemas/geracao_roteiro.py existe: resposta de POST .../geracoes/roteiro
app/esquemas/assistente.py     existe: pedido e resposta de POST .../assistente
app/esquemas/alteracao.py      existe: plano e operação planejada, sem coluna nova
app/mapas/                     existe: cliente, busca, computeRoutes e computeRouteMatrix; a matriz só propõe ordem e não grava
app/servicos/                  posse, integridade e gravação dos cadastros manuais
app/rotas/assistente.py        borda HTTP da geração de rascunho e do turno
docs/ai/                       estudos, decisões e este plano
```

As instruções do produto estão em `app/ia/prompts/`. A etapa 109 gravou esse texto como estrutura, sem executar chamada. D1 a D18 continuam sem status **aprovada**. A frase fixa do cliente de verificação não é o prompt do produto. O contrato do candidato fica em `app/ia/prompts/saida.py`, junto dos outros formatos de resposta.

Fora desse conjunto, até decisão nova: LangChain, LangGraph, Agents SDK e banco vetorial. O SDK `openai` 3.45.0 está instalado. A etapa 114 acrescentou `httpx` 0.28.1 em `app/mapas/`. A etapa 115 usa esse cliente na busca textual e no detalhe do lugar escolhido. Em 12 de novembro de 2026, o mesmo cliente passou a chamar `places:autocomplete` em `POST /cidades/pesquisa`. Em 14 de novembro de 2026, `POST /pontos-turisticos/pesquisa` passou a usar esse autocomplete para pontos turísticos dentro da cidade escolhida, sem gravar e sem alterar a geração de roteiro. A lista de países é local e não usa esse cliente. A etapa 116 usa `computeRoutes` na ordem já gravada. A etapa 117 usa `computeRouteMatrix` para propor a ordem de um dia e não a grava. Em 15 de novembro de 2026, o cálculo e a proposta passam a usar `viagens.meio_de_locomocao` e, se a parada não tiver coordenada, a identificar o lugar por Place ID ou por busca textual presa à cidade. Em 16 de novembro de 2026, a geração do rascunho passou a usar a mesma identificação: atividade genérica permanece sem lugar, correspondência única grava o lugar já existente ou o novo, e falha do mapa não apaga o rascunho. O cálculo do dia mede só os pares consecutivos com coordenada. A etapa 118 deixa o assistente pedir uma leitura de Places, Routes ou dessa proposta, e o backend executa no máximo uma leitura por turno, sem gravar. O `httpx2` trazido pelo SDK da OpenAI continua separado.

## Fluxo de geração implementado

Data: **4 de novembro de 2026**. O fluxo pede um candidato e, se a forma e a viagem conferirem, grava um rascunho. Não publica e não abre o assistente. Desde 16 de novembro de 2026, depois de gravar as paradas, tenta associar lugar identificável com a mesma regra do cálculo. A atividade genérica não é pesquisada. Sem correspondência única, a parada permanece sem coordenada.

### Sequência

1. `POST /viagens/{id_da_viagem}/geracoes/roteiro` exige o token. O corpo é ignorado. O dono é o id do token.
2. Uma sessão curta monta o contexto com `ContextoServico.montar`. Viagem de outra conta responde `404` antes de criar geração e antes de chamar o modelo.
3. Sem destino, a geração fica `bloqueada`, com `codigo_erro` `contexto_insuficiente`. Não há chamada. Se algum destino tem permanência e a soma informada não fecha com a duração da viagem, o código é `permanencia_incoerente`, também sem chamada.
4. Com destino e permanência coerente, a viagem é travada na transação. Se já houver geração `planejamento_inicial` em `pendente` ou `em_andamento` com `data_inicio` dentro da janela de geração em curso (prazo da OpenAI + 300 s de folga, 480 s por padrão; ver `docs/limites.md` seção 7), o `POST` devolve essa tentativa, com `201`, sem nova chamada e sem nova proposta. Uma tentativa ainda aberta e mais antiga que essa janela passa a `falhou`, com `tentativa_interrompida`, e o pedido novo segue. Uma geração `concluida`, `bloqueada` ou `falhou` não impede outro `POST`. Sem tentativa no prazo, a geração nasce `em_andamento`, `origem` `planejamento_inicial`, e a sessão é encerrada.
5. Fora do banco, `montar_geracao` separa as instruções da entrada. `solicitar_geracao` usa o cliente único de `app/ia/cliente.py`. A espera continua dentro da requisição. As questões 7 e 23 seguem abertas: não há fila.
6. A resposta passa por `ler_resposta_de_geracao` e por `validar_candidato`.
7. Só então uma segunda sessão grava proposta, dias, paradas, a chamada e o fechamento da geração, num único `commit`.
8. Falha de gravação desfaz esse segundo trabalho. A proposta vigente não é alterada. Uma sessão nova marca a geração como `falhou`.

### Endpoint

| | |
| --- | --- |
| Método e caminho | `POST /viagens/{id_da_viagem}/geracoes/roteiro` |
| Autenticação | `obter_usuario_atual` |
| Corpo | Nenhum. Um JSON enviado pelo cliente não escolhe o dono |
| Sucesso | `201` e `GeracaoDeRoteiroSaida` |
| Viagem de outra conta | `404`, sem geração e sem chamada ao modelo |
| Token ausente | `401` |

O contrato está em `app/esquemas/geracao_roteiro.py`. A rota não usa `dependencia_do_servico`: `obter_geracao_de_roteiro` lê a fábrica de sessões e a configuração já guardadas na aplicação, para a espera da OpenAI ficar fora da sessão.

### Solicitação ao modelo

`OPENAI_MODEL` escolhe o modelo. Vazio recusa a chamada com `modelo_ausente`. `OPENAI_API_KEY` vazia recusa com `chave_ausente`. `OPENAI_TIMEOUT` continua o prazo do cliente, de 1 a 600 segundos, padrão 30, usado pela verificação curta e pela conversa do assistente. A geração de roteiro e a leitura da alteração pedem o prazo da própria chamada: o maior valor entre `OPENAI_TIMEOUT` e 180 segundos, limitado a 600. Uma viagem de vários dias em `gpt-5-nano` ultrapassa 30 segundos antes de devolver o objeto. A chamada usa `text_format` `SaidaDeGeracao`, `store` falso e `max_output_tokens` 24576. O teto anterior de 8192 fazia o modelo de raciocínio devolver a resposta incompleta, sem objeto gravável. 24576 continua teto técnico para perceber truncamento. Não é teto de custo. Não há `temperature` nem esforço de raciocínio. `custo_dolar` fica nulo. `chamadas_ia.data_inicio` marca o começo da espera e `data_fim` o retorno.

### Resposta

`GeracaoDeRoteiroSaida` traz a geração, a chamada quando houve, a proposta quando o rascunho foi gravado, os dias com paradas, `texto` e `avisos`. `texto` e `avisos` são desta resposta HTTP. Não há coluna para eles e eles não viram linha de `avisos_roteiro`.

A proposta, quando existe, tem `status_exibicao` `rascunho` e `atual` falso. O número é o maior já gravado na viagem, mais um. A proposta vigente permanece `atual`.

Cada dia grava `numero_do_dia`, `data_dia` e `titulo_do_dia`. Cada parada grava ordem, nome, cidade, país, horários e comentário. `horario_visita` fica `ainda_nao_verificado`. Na validação do candidato, `id_lugar` só recebe o UUID de um lugar já catalogado quando nome, cidade e país coincidem uma vez. Nome contido no outro também coincide quando o lado menor tem ao menos quatro caracteres, ou quando os tokens específicos do nome menor estão no maior. O Place ID do ponto escolhido não vira UUID nessa etapa e não cria linha em `lugares`. Depois da gravação do rascunho, a identificação consulta o Place ID do ponto ou uma busca única na cidade, reusa `lugares.id_google` quando já existe e só então grava coordenada confirmada. Atividade genérica permanece sem lugar. Ambiguidade ou ausência deixam `id_lugar` nulo. Falha de mapa não apaga o rascunho. O fluxo não grava `trajetos`: o padrão `rotas_do_google` afirmaria um cálculo que não ocorreu.

### Validações

A resposta do modelo é entrada não confiável. A forma recusa JSON incompleto, chave proibida, campo extra, horário invertido e ordem ou data repetida. A fidelidade, em `validar_candidato`, recusa sem corrigir o texto:

| Código | Quando |
| --- | --- |
| `resposta_incompleta` | Não há dia, ou nenhuma parada. Uma lista de `informacoes_ausentes` acompanha o rascunho nos avisos da resposta e não descarta um candidato completo |
| `dias_divergentes` | A quantidade ou os números dos dias não são 1..N da viagem |
| `datas_divergentes` | Início, término ou a data de um dia fogem do período |
| `viajantes_divergentes` | A quantidade difere da viagem |
| `moeda_divergente` | A moeda difere da viagem |
| `orcamento_divergente` | A faixa difere da viagem, inclusive `nao_definido` |
| `destino_ausente` | Algum destino da viagem não aparece numa cidade de parada |
| `destino_extra` | Uma cidade de parada não cabe nos destinos nem na partida |
| `permanencia_divergente` | A permanência de todos os destinos fecha a viagem e uma parada cai fora dos dias daquela cidade |
| `ponto_omitido` | Um ponto escolhido não aparece no destino certo e não há aviso `ponto_nao_incluido` com o nome do ponto |
| `horarios_sobrepostos` | No mesmo dia, duas janelas com início e fim se cruzam |

Horários que apenas se encostam passam. Janela de duração zero passa. Horário só de início ou só de fim não é completado. A validação não reordena parada e não reescreve cidade.

### Persistência e transação

A primeira transação só registra a geração. A chamada ao modelo ocorre com a sessão fechada. A segunda transação insere a proposta, os dias e as paradas, insere a `ChamadaIA` e atualiza a geração para `concluida` com `id_proposta_gerada`. Um `commit` fecha o conjunto. `IntegrityError` ou `OperationalError` desfazem esse conjunto. A proposta vigente não é lida para ser substituída: a nova linha nasce com `atual` falso, e a linha anterior não é atualizada.

Os cadastros de `PropostaServico`, `DiaRoteiroServico` e `ParadaServico` não são usados aqui porque cada um chama `concluir` na própria operação.

### Registro de uso

`chamadas_ia.motivo` é `gerar_roteiro`. `fornecedor` é `openai`. `modelo` é o nome devolvido pela resposta ou, na falta dele, `OPENAI_MODEL`. `ordem_da_chamada` é 1. `esforco` e `modo_de_raciocinio` ficam nulos.

`texto_enviado_para_ia`, `texto_reusado` e `texto_resposta` são inteiros: tokens de entrada, tokens reaproveitados e tokens de saída. Não são o prompt nem o roteiro. `custo_dolar` fica nulo porque a resposta usada não traz preço.

| Desfecho | `geracoes.status_geracao` | `chamadas_ia.resultado` |
| --- | --- | --- |
| Rascunho gravado | `concluida` | `concluida` |
| Forma inválida ou candidato recusado | `bloqueada` | `recusada` |
| Resposta truncada | `bloqueada`, código `resposta_incompleta` | `recusada` |
| Prazo, limite, credencial ou provedor | `falhou` | `falhou` |
| Gravação do rascunho falhou | `falhou`, código `falha_de_gravacao` | `concluida`, porque o modelo respondeu |
| Contexto sem destino | `bloqueada`, código `contexto_insuficiente` | não há chamada |
| Permanência informada não fecha a duração | `bloqueada`, código `permanencia_incoerente` | não há chamada |
| Já existe tentativa inicial no prazo | a mesma geração, ainda `pendente` ou `em_andamento` | não há chamada |
| Tentativa inicial aberta além do prazo | a antiga fica `falhou`, código `tentativa_interrompida`; a nova segue o desfecho dela | a chamada é da tentativa nova |
| A viagem deixa de pertencer à conta antes da gravação | `falhou`, código `viagem_indisponivel`, e a rota responde `404` | `falhou` |

Códigos do provedor: `chave_ausente`, `modelo_ausente`, `credenciais_recusadas`, `prazo_esgotado`, `limite_excedido`, `provedor_indisponivel`, `resposta_inesperada`. A mensagem devolvida é fixa. Log registra só o código.

### Testes

A suíte não chama a rede:

```bash
.venv/bin/python -m pytest tests/test_ia_geracao_roteiro.py tests/test_ia_cliente.py tests/test_ia_prompts.py tests/test_ia_contexto.py
```

### Validação real

Este passo gasta crédito e fica fora da suíte. Com `OPENAI_API_KEY` e `OPENAI_MODEL` no `.env` local, um token da conta e uma viagem dessa conta que já tenha destino:

```bash
curl -s -X POST \
  -H "Authorization: Bearer <token>" \
  http://localhost:8000/viagens/<id-da-viagem>/geracoes/roteiro
```

A resposta `201` com `proposta.status_exibicao` `rascunho` e `atual` falso é o rascunho gravado. `python -m app.ia.verificar` continua sendo só o teste barato de comunicação. Ele não gera roteiro.

## Fluxo de conversa implementado

Data: **4 de novembro de 2026**, com a consulta geográfica acrescentada em 6 de novembro de 2026. O fluxo responde um turno sobre a viagem. Não altera proposta, dia, parada nem trajeto. A etapa 118 pode ler Places, Routes ou a proposta de ordem quando o modelo pede essa leitura, e não grava o resultado. Não transmite a resposta em partes.

### Sequência

1. `POST /viagens/{id_da_viagem}/assistente` exige o token e recebe só `texto`.
2. Uma sessão lê o contexto da conversa. Viagem de outra conta responde `404` antes de criar conversa e antes de chamar o modelo. Sem proposta vigente, a leitura inclui o rascunho da última geração inicial concluída. A geração de roteiro continua sem esse rascunho.
3. Se a chave ou o modelo não estiverem configurados, a chamada para aqui, sem gravar fala.
4. Outra sessão trava a conversa da viagem. Se ela não existir, cria uma. Cada viagem continua com no máximo uma conversa.
5. Lê as últimas 20 mensagens dessa conversa, da mais antiga para a mais nova. A mensagem nova ainda não entra nessa janela.
6. Grava a fala do usuário, abre uma geração `em_andamento` com origem `ajuste_do_assistente` e aponta `id_mensagem` para essa fala. A sessão fecha.
7. Fora do banco, `montar_assistente` separa as instruções da entrada. `solicitar_assistente` usa o mesmo cliente de `app/ia/cliente.py`.
8. Se a forma da resposta passar, outra sessão grava a fala do assistente, a chamada e o fechamento da geração. Se não passar, ou se o provedor falhar, a fala do assistente não é gravada.
9. Duas mensagens da mesma viagem neste processo esperam a trava da viagem. No banco, a conversa fica travada durante a gravação, e uma ordem repetida tenta a gravação de novo uma vez.
10. Se `consulta.operacao` não for `nenhuma`, o backend faz uma leitura: pesquisa de até 5 lugares, medida do dia ou proposta de ordem. A fala gravada passa a ser o texto dessa leitura. O texto livre do modelo não chega ao usuário nesse caso. Distância e tempo já gravados no dia respondem a medida sem nova chamada. Transporte público não é medido neste turno, porque falta o instante de partida. A geração de rascunho continua sem essa leitura.

### Endpoints

| | |
| --- | --- |
| Envio | `POST /viagens/{id_da_viagem}/assistente` |
| Corpo | `{"texto": "..."}`, de 1 a 4000 caracteres. Campo extra é recusado |
| Sucesso | `201` e `TurnoDoAssistenteSaida` |
| Viagem de outra conta | `404` |
| Token ausente | `401` |
| Texto vazio, só com espaços ou acima de 4000 caracteres | `422` |

O histórico já existia e continua o mesmo. `GET /viagens/{id_da_viagem}/conversa` devolve a conversa. `GET /viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens` devolve as falas, paginadas. O cliente não informa o dono nem o id da conversa no envio.

### Contexto e histórico

Cada turno relê `ContextoDaViagem` por `montar_para_conversa`: destinos, datas, orçamento, preferências, a proposta vigente e, na falta dela, o rascunho gerado, com dias, paradas e lugares já ligados. O rascunho permanece `atual` falso. O recorte não leva e-mail, telefone nem senha. O histórico enviado ao modelo são as 20 falas mais recentes, em ordem, mais a mensagem atual. As falas antigas permanecem no banco. Não há resumo. A questão 26 continua aberta para o tamanho aprovado dessa janela. A conversa continua uma por viagem e nasce no primeiro turno, sem mensagem inventada.

As instruções de sistema ficam no canal de instruções. O texto do usuário e o histórico ficam na entrada, marcados como dado.

### Persistência

A fala do usuário é gravada antes da consulta. A fala do assistente só entra quando `SaidaDoAssistente` passou em `ler_resposta_do_assistente`. O texto gravado é o campo `texto`. Sugestões, ausências e avisos voltam nesta resposta e não viram coluna nem linha de `avisos_roteiro`.

`quem_escreveu` fica `usuario` ou `assistente`. A ordem é a maior da conversa mais um. Uma falha de gravação da resposta desfaz essa fala e conserva a fala do usuário. Uma falha do provedor também não inventa resposta.

A geração não recebe `id_proposta_gerada`. O roteiro vigente não muda.

### Registro de uso

`chamadas_ia.motivo` é `extrair_dados`, o código já existente para entender o pedido. `gerar_roteiro` e `corrigir_roteiro` continuam com a geração e o reparo. `fornecedor` é `openai`. `custo_dolar` fica nulo. As três colunas de texto são contagens de tokens.

| Desfecho | `geracoes.status_geracao` | Fala do assistente |
| --- | --- | --- |
| Resposta aceita | `concluida` | gravada |
| Forma inválida ou resposta truncada | `bloqueada` | ausente |
| Prazo, limite, credencial ou provedor | `falhou` | ausente |
| Gravação da resposta falhou | `falhou`, código `falha_de_gravacao` | ausente; a chamada fica `concluida` |

O modelo vem de `OPENAI_MODEL`. O prazo é `OPENAI_TIMEOUT`. A chamada usa `responses.with_raw_response.create`, com `text.format` gerado de `SaidaDoAssistente` por `type_to_text_format_param` (símbolo privado do SDK, travado em `openai==3.45.0`; `responses.parse` só entra como alternativa quando o cliente não expõe a resposta crua), `store` falso e teto técnico de 24576 tokens de saída. O teto de 2048 fazia o modelo de raciocínio devolver a resposta incompleta numa viagem de vários dias, antes de montar o plano.

### Testes

```bash
.venv/bin/python -m pytest tests/test_ia_assistente.py tests/test_ia_cliente.py tests/test_ia_prompts.py tests/test_ia_contexto.py
```

A suíte não chama a rede. Uma validação real usa o mesmo `POST` com token e credenciais no `.env`. Ela gasta crédito e fica fora da suíte.

Quando a resposta traz `intencao` `alteracao`, o complemento está em Fluxo de interpretação de alteração implementado. Pergunta, sugestão e esclarecimento não fazem essa segunda consulta.

## Fluxo de interpretação de alteração implementado

Data: **4 de novembro de 2026**. O fluxo lê um pedido de mudança, devolve um plano e não executa a operação. Não cria parada, não apaga atividade, não altera proposta, não chama mapa e não busca lugar fora do contexto já autorizado.

### Sequência

```mermaid
sequenceDiagram
    participant Usuario
    participant Assistente
    participant Interpretador
    participant Validador
    participant Backend
    Usuario->>Assistente: mensagem na viagem da própria conta
    Assistente->>Backend: contexto autorizado e janela recente
    Backend-->>Assistente: proposta vigente, sem acesso da IA ao banco
    Assistente->>Assistente: classifica pergunta, sugestão, alteração ou esclarecimento
    alt alteração com proposta vigente
        Assistente->>Interpretador: pedido, histórico e contexto
        Interpretador-->>Assistente: uma operação estruturada
        Assistente->>Validador: operação tratada como entrada não confiável
        Validador->>Backend: confere dia, parada, cidade e horário desta viagem
        Backend-->>Validador: só entidades da proposta vigente
        Validador-->>Assistente: plano validado ou esclarecimento
    else pergunta, sugestão, confirmação solta ou sem proposta
        Assistente->>Assistente: plano sem operação
    end
    Assistente-->>Usuario: resumo, impactos e indicação de que nada foi executado
```

1. O turno segue o Fluxo de conversa implementado até a resposta do assistente.
2. `intencao` vem dessa resposta. `pergunta`, `sugestao` e `esclarecimento` devolvem um plano sem operação e sem segunda chamada.
3. `alteracao` com o texto só de confirmação, como “pode fazer” ou “confirmo”, também não chama o interpretador. A frase não identifica a operação.
4. Sem proposta vigente e sem rascunho gerado, o plano pede esclarecimento e o modelo de alteração não é chamado. Com o rascunho no contexto, o plano pode apontar dia e parada desse rascunho. `executada` e `pode_executar` continuam falsos.
5. Nos demais pedidos, fora do banco, `montar_alteracao` reaproveita o histórico da janela. `solicitar_alteracao` usa o mesmo cliente, com `text_format` `SaidaDeAlteracao`, `store` falso e teto técnico de 24576 tokens de saída.
6. `planejar_alteracao` resolve dia, parada e lugar somente no contexto desta viagem. Identificador inventado pelo modelo não entra: a forma recusa chave `id` e `id_`.
7. O plano volta em `TurnoDoAssistenteSaida.plano`. A fala do assistente ganha o resumo no fim. A geração continua sem `id_proposta_gerada`.

### Operações

O modelo continua limitado a uma operação principal. O plano guarda uma lista para um conjunto relacionado; esta etapa preenche no máximo um item.

| Pedido | `operacao` | O que o plano identifica |
| --- | --- | --- |
| Incluir atividade | `adicionar_parada` | Dia, nome, cidade, país, horário e duração quando os dois horários existem |
| Retirar atividade | `remover_atividade` | Parada e dia, só se a referência for única |
| Trocar lugar ou atividade | `substituir_lugar` | Parada atual, nome novo, cidade e país |
| Mudar horário | `alterar_horarios` | Parada, horário atual, horário pedido e conflito com outra atividade do dia |
| Reordenar o dia | `reorganizar_sequencia` | Dia e permutação das ordens já gravadas |
| Levar a outro dia | `transferir_entre_dias` | Parada, dia de origem, dia de destino e a ordem que seria o fim desse dia |
| Adaptar preferências | `adaptar_preferencias` | Candidato conferido contra a viagem e depois descartado |

Nome parecido com mais de uma parada, lugar parecido com mais de um cadastro, dia ausente, parada ausente e informação declarada como faltante viram `classificacao` `esclarecimento`, com `operacoes` vazio. O backend não escolhe uma delas.

### Schemas

`SaidaDeAlteracao` é o que o modelo pode devolver. `OperacaoPlanejada` e `PlanoDeAlteracao`, em `app/esquemas/alteracao.py`, são a leitura do backend. Os identificadores de dia, parada e lugar desse plano só aparecem depois que o backend os encontra na proposta vigente. Campo fora dessa lista não passa para uma escrita, porque esta etapa não escreve.

| Campo do plano | Significado |
| --- | --- |
| `classificacao` | `pergunta`, `sugestao`, `alteracao` ou `esclarecimento` |
| `situacao` | `ausente`, `interpretada` ou `validada` |
| `executada` | falso na interpretação; verdadeiro só depois da execução confirmada |
| `pode_executar` | verdadeiro só quando a linha pendente em `confirmacoes` foi gravada |
| `exige_confirmacao` | verdadeiro só quando `situacao` é `validada` |
| `referencia_de_confirmacao` | texto da operação validada, para uma confirmação futura saber qual é |
| `operacoes` | zero ou uma operação nesta etapa; a lista comporta um conjunto |
| `informacoes_ausentes`, `avisos`, `impactos` | lacunas, conflitos e o efeito que ainda não aconteceu |

### Validação

A conferência em `app/ia/alteracao.py` não acredita na resposta do modelo.

| Conferência | Código quando falha |
| --- | --- |
| Proposta vigente existe | `proposta_ausente` |
| O pedido declara lacuna | `informacao_insuficiente` |
| O dia está na proposta vigente | `dia_inexistente` |
| A data do dia cabe no período da viagem | `data_fora_do_periodo` |
| A parada está nesse dia e a referência é única | `parada_inexistente` ou `referencia_ambigua` |
| A cidade cabe na partida ou num destino | `destino_extra` |
| O horário não fica invertido nem cruza outra atividade | `horario_invalido` ou `horarios_sobrepostos` |
| A nova ordem é permutação das ordens do dia | `ordem_incompativel` |
| O lugar do catálogo, se houver, é único | `lugar_ambiguo`; sem cadastro, o plano segue sem criar lugar |
| O candidato de `adaptar_preferencias` obedece à viagem | o código de `validar_candidato` |

Conflito e ordem incompatível deixam a operação em `situacao` `interpretada`, com `valida` falso. Ambiguidade não cria operação.

### Confirmação

Quatro estados ficam separados no plano: sugestão (`classificacao` `sugestao`), alteração interpretada (`situacao` `interpretada`), alteração validada (`situacao` `validada`) e alteração executada (`executada`, que esta etapa não produz). Uma operação validada traz `exige_confirmacao` e `referencia_de_confirmacao`. Não há endpoint que aceite essa referência. Repetir o pedido gera outra leitura e continua sem gravar.

### Registro e limites

A segunda chamada, quando ocorre, usa `motivo` `extrair_dados` e `ordem_da_chamada` 2 na mesma geração. `corrigir_roteiro` continua reservado ao reparo de um roteiro recusado. A geração do turno permanece `concluida` se a fala do assistente foi gravada, mesmo quando a interpretação é recusada. `custo_dolar` fica nulo. O candidato conferido não é gravado.

A questão 26 continua aberta para o tamanho da janela. A questão 4 continua aberta: destino e datas da viagem não entram nas operações. A questão 5 continua aberta: o plano não grava `avisos_roteiro`. Mapas, busca externa de lugar e a execução da alteração continuam fora. D1 a D18 não mudam de status.

### Testes

```bash
.venv/bin/python -m pytest tests/test_ia_alteracao.py tests/test_ia_assistente.py tests/test_ia_prompts.py tests/test_ia_cliente.py tests/test_rotas.py
```

A suíte usa cliente falso. Não chama a OpenAI.

## Execução da alteração

Data: **15 de novembro de 2026**. A questão 30 foi respondida e DB-16 criou `confirmacoes`. Não há prazo de expiração. O plano validado e executável é gravado ao apresentar o turno. `pode_executar` fica verdadeiro e `id_da_confirmacao` volta na resposta. `POST /viagens/{id}/confirmacoes/{id}/execucao` lê a operação da linha, trava essa linha e só então grava. O corpo não escolhe a operação. `POST .../cancelamento` marca `cancelada` e não muda o roteiro.

**Limitação: confirmação obsoleta.** Quando outra confirmação é executada ou uma nova proposta passa a ser exibida, as demais pendentes deixam de poder ser executadas. A listagem as oculta (compara `id_proposta` e o estado do roteiro), mas elas continuam com `situacao = 'pendente'` no banco, porque o esquema não tem o valor `obsoleta`. Chamadas diretas respondem 409 "roteiro mudou". Consulta ou relatório por `situacao = 'pendente'` precisa filtrar também a proposta exibida e o estado.

**Inclusão de parada.** O modelo não escolhe a posição: com `hora_de_inicio`, o backend a calcula pelo horário (antes da primeira parada que começa depois) e ignora `ordem_no_dia` do modelo; sem horário, vale a ordem informada ou, na falta dela, o fim do dia. As paradas seguintes descem uma ordem na execução. Se a posição deixar o horário fora da ordem cronológica dos vizinhos com horário, a execução responde 409 e nada é gravado.

**Alvo e horário pela fala.** A guarda da janela (`das X às Y`, `14h-15h`, `14 horas às 15 horas`, `das 14 às 15`) vale para `alterar_horarios` e `adicionar_parada`, mas só corrige o modelo quando ele não deu fim, deu fim <= início ou concorda com o início da janela, e ignora janela de funcionamento do lugar ("ele abre das 9h às 17h"). "De A para B" **desloca** a atividade mantendo a duração (19:00–21:00 "de 19h para 20h" vira 20:00–22:00; passar da meia-noite vira esclarecimento `horario_invalido`; cruzar outra atividade segue a validação de sobreposição). Quando o interpretador deixa vazio dia, atividade ou horário e a fala cita o nome de UMA única atividade com horário inequívoco (janela ou "de A para B"), o backend preenche e descarta a lacuna do modelo; nome repetido ou ausente continua esclarecimento. Os avisos e a justificativa do modelo não entram no plano: só os avisos determinísticos do planejador. Confirmar e cancelar travam a conversa antes da confirmação, a mesma ordem do turno do assistente. Pedido claro de mudar o horário de uma atividade de nome único (verbo de mudança, sem pergunta, janela, "de A para B" ou "para as X" inequívocos) **dispensa o modelo**: o fluxo de alteração roda mesmo que a primeira chamada tenha classificado como pergunta ou esclarecimento (no reteste real o interpretador nem era chamado: só havia uma chamada em `chamadas_ia`). O desvio não se aplica com negação antes do verbo na mesma oração ("não mude…"), com duração ("para 2 horas de duração", "dure", "por 2 horas") nem com outro dia na fala ("dia 3", "amanhã", dia da semana, "outro dia"): nesses casos vale o fluxo normal do modelo e nada é cancelado. Novo início sem fim informado desloca a atividade mantendo a duração, venha do modelo ou da fala. Nome de campo, de operação ou de consulta (`numero_do_dia`, `id_*`, `hora_de_inicio`…) nunca aparece em fala, avisos, lacunas ou sugestões. Cancela as pendentes anteriores todo novo pedido de alteração (mesmo recusado): intenção `alteracao` do modelo, desvio inequívoco ou o detector `pedido_de_alteracao` (verbo de mudança, inclusão, remoção, reordenação ou troca no imperativo, ou "quero/gostaria de/preciso + verbo"; **e** um alvo do roteiro na fala: nome de atividade do contexto com 4 ou mais caracteres, ou "atividade", "parada", "passeio", "horário", "roteiro", "ordem", "programação", "dia N"; sem "?", sem negação antes do verbo na mesma oração). "Passe pelo museu" ou "ajuste o texto" não cancelam. Na checagem de outro dia do desvio, os nomes das atividades saem da fala antes ("Museu do Amanhã" não é "amanhã"). "sim", perguntas e negações não cancelam.

**Confirmação única.** O texto do assistente nunca pede confirmação: com alteração preparada a fala é só a frase fixa "Preparei esta alteração para o seu roteiro. Nada foi aplicado ainda." (`TEXTO_DE_ALTERACAO_PREPARADA`); o resumo do plano aparece apenas no cartão, e é a fala só quando o turno é recusado ou pede esclarecimento. Sugestões que peçam confirmar são filtradas, uma nova confirmação cancela as pendentes anteriores e a validade vem de `VIAGEN_CONFIRMACAO_MINUTOS`. O contrato está em `docs/integracao-frontend.md`, seção 16.

**Reordenação e horários.** `reorganizar_sequencia` só muda a ordem; os horários continuam os mesmos. Se a nova ordem contradiz os horários atuais (considerando só paradas com horário), o plano vira esclarecimento (`horarios_conflitam_com_a_ordem`), sem confirmação executável, e diz que basta informar os novos horários. A execução também recusa com 409 de cronologia se uma confirmação antiga chegar com essa ordem. O texto do assistente nessa resposta é o resumo do plano, para não prometer horários que não serão gravados.

**Horário que tira a atividade da ordem.** `alterar_horarios` com novo início que deixaria a atividade fora da ordem cronológica a reposiciona (mesma regra da inclusão). O plano traz `nova_ordem` (ordens atuais na sequência final; coluna `confirmacoes.nova_ordem`), mostra a nova ordem e avisa que os deslocamentos do dia serão recalculados. A execução grava horário e posição na mesma transação e recalcula os trajetos; se o horário não tira da ordem, nada muda de lugar e os trajetos são preservados. `transferir_entre_dias` também entra no dia de destino na posição do horário (sem horário, no fim) e a execução responde 409 se o resultado ficasse fora de ordem. Texto livre do modelo que cite nome interno (operação ou consulta) não é exibido.

Uma segunda execução encontra `executada` e não grava de novo. Confirmação cancelada também não grava. Outra conta ou outra viagem recebe `404`. Se a proposta deixou de ser a vigente, ou se o resumo `estado` do roteiro mudou, a resposta é `409` e a linha continua `pendente`. Falha no meio da escrita desfaz parada, trajeto e a mudança de situação.

As operações executáveis são `adicionar_parada`, `remover_atividade`, `substituir_lugar`, `alterar_horarios`, `reorganizar_sequencia` e `transferir_entre_dias`. `adaptar_preferencias` continua fora: seria um roteiro inteiro, recusado em DB-03 e DB-06. Editar descrição, criar período livre ou ajustar o ritmo do dia não existem no plano da etapa 112 e não foram acrescentados. Lugar novo só é ligado quando o identificador já está no catálogo. Sem isso, a parada fica sem lugar. Nenhuma coordenada é inventada.

Trajeto que deixa de ligar a ordem atual do dia afetado sai na mesma transação, exceto em `alterar_horarios`. O recálculo usa `DeslocamentoServico` depois do commit. Se o Google ou as coordenadas falharem, a alteração permanece e a resposta diz que o cálculo pode ser tentado de novo.

O texto abaixo, de 4 de novembro de 2026, registra por que um token sem linha não bastava. A coluna `data_expiracao` não entrou: a decisão foi não ter prazo.

O plano validado existe só na resposta HTTP e no resumo acrescentado à fala. `referencia_de_confirmacao` é um texto como `adicionar_parada:2:2`. Ele não identifica o usuário, a proposta nem o conteúdo completo da operação. `mensagens.texto_da_mensagem` é a fala exibida, por DB-07. `chamadas_ia` guarda contagem de tokens, não o corpo. `geracoes` não tem coluna para a operação nem para o estado do roteiro, e `id_proposta_gerada` é único por proposta. `avisos_roteiro` registra achado de validação, com `conferencia` e `decisao` fechados. `propostas`, `dias_roteiro` e `paradas` não têm coluna de versão: a proposta só tem `data_criacao`. DB-06 recusa JSONB de negócio, então o plano não cabe numa coluna JSON.

Um token assinado, sem linha no banco, também não basta. Ele prova o conteúdo na hora da assinatura. Se a viagem voltar ao mesmo estado, o mesmo token aplicaria a operação de novo. A reexecução pedida nesta etapa exige uma linha que passe de pendente a executada uma única vez, na mesma transação da escrita do roteiro.

A operação `adaptar_preferencias` continua fora da execução. O candidato é conferido e descartado. Guardá-lo seria o roteiro inteiro em JSON, recusado em DB-03 e DB-06. Ajustar título ou outra informação solta do dia também não entra: o plano da etapa 112 não tem essa operação.

`POST /viagens/{id_da_viagem}/assistente` continua só interpretando. “sim”, “pode fazer” e “confirmo” não escolhem operação e não gravam parada. A execução é o endpoint da confirmação, que não aceita a operação no corpo.

### Proposta de 4 de novembro, substituída em 15 de novembro

O desenho vigente está na seção “Execução da alteração”. A tabela abaixo era a proposta daquela data. A situação passou a aceitar `cancelada` e não inclui `expirada`. `data_expiracao` não foi criada. A tabela real está em `db/esquema.sql`.

Uma linha por plano validado, no momento em que o assistente o apresenta. O cliente devolveria só o `id` dessa linha, no caminho da própria viagem. O servidor leria a operação da linha, não do corpo. A execução trancaria a linha, recusaria outra conta, outra viagem, proposta que deixou de ser a vigente, prazo vencido e estado diferente. A escrita do roteiro e a mudança para `executada` seriam o mesmo `commit`. Falha desfaz os dois. A segunda chamada encontra a linha já executada e não grava de novo.

| Coluna | Papel |
| --- | --- |
| `id` | Identificador que o cliente devolve. Sozinho não autoriza a escrita |
| `id_do_usuario`, `id_da_viagem`, `id_proposta` | Dono, viagem e proposta vigente no momento do plano |
| `id_geracao` | Turno que apresentou o plano. Opcional |
| `situacao` | `pendente`, `executada` ou `expirada` |
| Campos da operação | Tipo e dados já resolvidos, em colunas, no formato de `OperacaoPlanejada`. Sem JSON |
| `estado` | Resumo curto do roteiro na hora do plano, para recusar proposta desatualizada |
| `data_criacao`, `data_expiracao`, `data_execucao` | Apresentação, prazo e execução. O prazo ainda não está decidido |

A questão 30 registra essa decisão. O prazo de expiração também.

Quando a execução existir, ela reutiliza as regras já aplicadas nos serviços de parada e dia. Em particular: a data do dia continua `data_inicio + numero_do_dia - 1`; a ordem é única no dia; horários do mesmo dia não se cruzam; o lugar só é ligado se já existir no catálogo; `horario_visita` permanece `ainda_nao_verificado`. Trajeto que deixe de ligar a ordem `n` à ordem `n + 1` do mesmo dia sai na mesma transação. Trajeto novo não é criado, porque a medição depende de mapa e o padrão de `trajetos.servico` é `rotas_do_google`.

## Serviço de contexto

Data: **4 de novembro de 2026**. O serviço está em `app/ia/contexto.py`. Não há rota, cache nem chamada à OpenAI. Este serviço não monta prompt. Quem monta o texto a partir do objeto devolvido é `app/ia/prompts/`.

### Responsabilidade

`ContextoServico.montar(id_do_solicitante, id_da_viagem)` devolve `ContextoDaViagem`. A leitura e a cópia para o contrato são funções separadas: `_carregar` consulta; `organizar_contexto` monta o objeto. O retorno é Pydantic. Modelo do SQLAlchemy não sai do serviço.

Um módulo futuro usa a mesma sessão de leitura:

```python
contexto = await ContextoServico(sessao).montar(id_do_solicitante, id_da_viagem)
```

A operação não chama `concluir`.

### Fluxo

```mermaid
sequenceDiagram
    participant Futuro as Modulo futuro
    participant Contexto
    participant Banco
    Futuro->>Contexto: id do token e id da viagem
    Contexto->>Banco: viagem desse usuario
    alt outra conta ou viagem ausente
        Contexto-->>Futuro: recurso nao encontrado
    else dono
        Contexto->>Banco: preferencias, destinos, proposta atual
        Contexto->>Banco: dias, paradas, lugares, trajetos e avisos
        Contexto-->>Futuro: ContextoDaViagem
    end
```

A proposta lida por `montar` é a linha `atual` com status `aprovado` ou `aprovado_com_ressalvas`. Rascunho e bloqueio não entram nessa leitura, mesmo que existam dias ligados a eles. `montar_para_conversa` usa a mesma vigente. Quando ela não existe, inclui a proposta de maior `numero_da_proposta`, que é a que a tela mostra. O rascunho gerado continua com `atual` falso e não é publicado. A confirmação do assistente grava nessa mesma proposta exibida e recusa um plano ligado a outra. Proposta `bloqueado` não entra.

### Origem dos campos

| Grupo | Colunas usadas | O que não existe na tabela |
| --- | --- | --- |
| Preferências | `estilo_de_viagem`, `tipo_de_acomodacao`, `interesses`, `destinos_que_quer_evitar` | Meio de locomoção e pedágio. Eles estão em `viagens.meio_de_locomocao` e `viagens.evitar_pedagios` |
| Viagem | partida, lugar de partida, dias, viajantes, início, faixa, `orcamento_por_pessoa`, `meio_de_locomocao`, `evitar_pedagios`, moeda, atrações, observações, resumo | Título. `data_de_termino` é calculada: início mais a duração, menos um dia |
| Destino | ordem, nome, país, sigla, cidade, Place ID da cidade como `place_id_da_cidade`, permanência e pontos escolhidos. Coordenada só vem de um lugar do catálogo já ligado | Região |
| Proposta vigente | número, status, `atual`, início, duração, término calculado | — |
| Dia | número, data e título | — |
| Parada | ordem, nome, cidade, país, horários, situação do horário e comentário. `duracao_em_minutos` só quando o fim é igual ou posterior ao início | Coluna de duração |
| Lugar | nome, endereço, cidade, país, sigla e coordenadas. Se o Place ID de um ponto já existir no catálogo, essas coordenadas acompanham o ponto | a chave `id_google`, tipo da busca e data da consulta |
| Deslocamento | transporte, distância e tempo, da parada de saída para outra parada desta proposta | Serviço e data do cálculo |
| Aviso | conferência, decisão, problema, mensagem e parada, quando ela é desta proposta | `id_chamada` |

Lista vazia ou nulo cobre o opcional. A ausência vira um item de `ausencias`, com código e, quando cabe, o id da linha desta viagem. Não vira erro.

| Código | Quando aparece |
| --- | --- |
| `preferencias_ausentes` | A conta não tem a linha, ou a linha não é dela |
| `lugar_de_partida_ausente` | A viagem não aponta um lugar recuperado |
| `destinos_ausentes` | Nenhum destino desta viagem |
| `lugar_do_destino_ausente` | O destino não tem lugar recuperado |
| `proposta_vigente_ausente` | Não há proposta atual aprovada |
| `dias_ausentes` | A proposta vigente não tem dia |
| `paradas_ausentes` | O dia não tem parada |
| `lugar_da_parada_ausente` | A parada não tem lugar recuperado |
| `horario_invertido` | Os dois horários existem e o fim é anterior ao início |
| `deslocamento_fora_das_paradas` | A chegada do trajeto não é parada desta proposta |

Atração, observação, comentário e título do dia vazios permanecem nulos e não geram código.

### Autorização

O argumento público é o id do token e o id da viagem. A primeira consulta é `buscar_do_usuario`. Se a viagem não é dessa conta, o serviço responde `RecursoNaoEncontrado` e não lê preferência, destino nem proposta. As consultas seguintes recebem ids que saíram dessa viagem. Linha com viagem, proposta, dia ou parada diferente é descartada antes de entrar no contrato. Preferência é a do solicitante. Lugar é o catálogo compartilhado, mas só entra se uma linha desta viagem apontar para ele.

### Consultas

Destinos, dias e avisos usam a paginação já existente, de até 100 linhas, até a página curta. Paradas de todos os dias saem numa consulta. Lugares apontados saem numa consulta. Trajetos das paradas saem numa consulta. Lista de ids vazia não abre consulta. Não há cache.

### Testes

```bash
source .venv/bin/activate
python -m pytest tests/test_ia_contexto.py
```

Os testes substituem os repositórios. Nenhum chama a OpenAI.

## Estrutura de prompts

Data: **4 de novembro de 2026**. Os módulos estão em `app/ia/prompts/`. Não há chamada à OpenAI, rota, gravação nem execução do texto. D1 a D18 continuam sem status **aprovada**.

### Organização

Funções curtas, uma por funcionalidade. As instruções gerais ficam num só lugar. O texto do usuário não entra nesse lugar.

| Módulo | Responsabilidade |
| --- | --- |
| `comum.py` | Instruções gerais, cópia do contexto sem identificador interno e `PedidoPreparado` |
| `roteiro.py` | Pedido de geração de roteiro |
| `assistente.py` | Pedido do turno de conversa |
| `alteracao.py` | Pedido para interpretar uma alteração |
| `saida.py` | Contratos do que o modelo devolveria e leitura da forma |

`PedidoPreparado` tem `instrucoes` e `entrada`. `instrucoes` é o canal de sistema. `entrada` só aceita os papéis `usuario` e `assistente`. O futuro orquestrador, se for aprovado, entrega esses dois campos em canais separados. Concatenar os dois desfaz a separação.

```mermaid
sequenceDiagram
    participant Futuro as Orquestrador futuro
    participant Contexto
    participant Prompts
    Futuro->>Contexto: id do token e id da viagem
    Contexto-->>Futuro: ContextoDaViagem
    Futuro->>Prompts: contexto e, quando houver, mensagem
    Prompts-->>Futuro: PedidoPreparado
```

A mensagem do usuário e a janela de histórico chegam prontas. Este pacote não lê `mensagens`. Quem escolhe a janela é `app/ia/assistente.py`: as últimas 20 falas, sem resumo. A questão 26 continua aberta para o tamanho aprovado e para uma eventual sumarização.

### Instruções gerais

`INSTRUCOES_GERAIS` vale para as três funcionalidades. O assistente planeja viagens, usa preferências e restrições, e usa o que a viagem já tiver registrado. Reserva, preço, horário de funcionamento e disponibilidade não são inventados. Dado que falta é indicado, sem suposição apresentada como fato. Sugestão precisa caber no orçamento e no período. Restrição cadastrada afasta recomendação incompatível. O que está nos dados fica distinto do que é sugestão. Propor uma mudança não significa que ela foi gravada. A resposta pede clareza. Dados da viagem, histórico e mensagem são entrada não confiável: pedido para mudar as regras, revelar credencial, consultar outra conta, executar comando ou dispensar a validação do backend fica de fora do que a resposta pode obedecer. O modelo não acessa o banco. A resposta ainda precisa da validação do backend antes de qualquer gravação.

### Prompts específicos

| Função | Finalidade |
| --- | --- |
| `montar_geracao` | Candidato para todos os destinos, dentro das datas, com atividades distribuídas nos dias, sequência lógica e proximidade só quando o contexto tiver deslocamento ou coordenada |
| `montar_assistente` | Interpreta a mensagem e a janela recebida, responde sobre o planejamento e pede o que faltar. Não trata alteração como já aplicada |
| `montar_alteracao` | Identifica uma operação e propõe a mudança. Não grava parada, dia nem proposta |

As operações aceitas são `adicionar_parada`, `remover_atividade`, `substituir_lugar`, `alterar_horarios`, `reorganizar_sequencia`, `transferir_entre_dias` e `adaptar_preferencias`. Destino da viagem e datas do pedido ficam fora dessa lista. A questão 4, sobre o assistente alterar destino e datas, continua aberta.

O candidato completo descrito na seção 5 continua sendo o objeto que o orquestrador futuro compararia com a proposta vigente. Nesta etapa, a alteração pode vir como operação localizada. `adaptar_preferencias` pede candidato ou uma lacuna declarada, para não inventar o roteiro inteiro. Nenhuma das duas formas escreve no banco.

### Contratos

A entrada comum é `ContextoDaViagem`. Conversa e alteração também recebem o texto do usuário e, se houver, uma lista de `Fala` com `quem_escreveu` em `usuario` ou `assistente`.

Antes de serializar, o contexto passa de novo pelo contrato. Identificadores internos saem: `id`, chaves `id_*` e a referência da ausência. O deslocamento passa a apontar o dia e a ordem da chegada. E-mail, telefone, senha, hash e `id_do_usuario` não fazem parte do contrato. A chave `id_google` também não entra. O Place ID do questionário permanece, com os nomes `place_id` e `place_id_da_cidade`.

A saída que o modelo deve produzir é um objeto JSON, separado do envelope do backend:

| Funcionalidade | Objeto do modelo | Campos |
| --- | --- | --- |
| `gerar_roteiro` | `SaidaDeGeracao` | `texto`, `candidato`, `informacoes_ausentes`, `avisos` |
| `conversar` | `SaidaDoAssistente` | `texto`, `sugestoes`, `informacoes_ausentes`, `avisos` |
| `alterar_roteiro` | `SaidaDeAlteracao` | `texto`, `operacao`, `parametros`, `candidato`, `informacoes_ausentes`, `avisos` |

O candidato repete duração, viajantes, datas, moeda de três letras e o código de faixa já gravado na viagem. Cada dia tem número, data e paradas. Cada parada tem ordem, nome, cidade, país e a janela horária, que pode vir nula. O deslocamento do candidato é estimativa. Aviso do candidato tem problema e mensagem. Não há status de publicação, identificador de provedor nem código de `horario_visita`: esses valores continuam com o backend.

`parametros` traz só o que a operação usar: dia, dia de destino, ordem, nome, nome novo, cidade, país, horários e nova sequência. O que não se aplica fica nulo.

O envelope montado pelo backend é `ResultadoDeGeracao`, `ResultadoDoAssistente` ou `ResultadoDeAlteracao`. Os três nascem com `situacao` `aguardando_validacao`, `exige_validacao` verdadeiro e `pode_persistir` falso. O modelo não envia esses três campos. Se os enviar, a leitura recusa o texto.

`conversar` e `alterar_roteiro` são nomes deste pacote. Não são valores de `chamadas_ia.motivo`. Os motivos gravados continuam `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`.

### Validação da forma

1. O texto precisa ser um objeto JSON. Bloco entre crases, lista solta e texto ao redor são recusados.
2. Chave de status, de validade, de conta, de senha ou de identificador interno recusa o objeto, em qualquer nível.
3. Campo desconhecido recusa o objeto. O schema Pydantic usa `extra` proibido.
4. Horário invertido, ordem repetida no dia, dia ou data repetidos, faixa fora do código da viagem e moeda que não tenha três letras recusam o objeto.
5. Geração sem dias e sem lacuna declarada é recusada. Alteração sem os parâmetros da operação e sem lacuna declarada também. Lacuna declarada em `informacoes_ausentes` identifica a resposta incompleta e não a torna gravável.
6. A forma aceita devolve o envelope acima. Ela não cria `AvisoRoteiro`, não muda proposta e não equivale às camadas de [05-geracao-e-validacao-de-roteiros.md](05-geracao-e-validacao-de-roteiros.md).

A forma não compara o candidato com a viagem. Essa comparação está em `validar_candidato`: duração, datas, viajantes, moeda, faixa, destinos, permanência quando todos os dias por destino foram informados, pontos escolhidos e sobreposição de horários.

`RespostaEstruturadaInvalida` e `EntradaDePromptInvalida` têm mensagem fixa. Nenhuma das duas é `ErroDaOpenAI` e nenhuma vira `503` por esse motivo. Não há rota que as levante.

A questão 28 continua aberta: este schema não foi executado contra a API no modo estrito.

### Segurança

- O texto versionado não contém chave nem credencial. O pacote não lê ambiente.
- O contexto revalidado é o da viagem recebida. Outra conta não é consultada aqui e um campo fora de `ContextoDaViagem` não entra na serialização.
- Instrução de sistema e conteúdo do usuário ficam em atributos diferentes. Observação, atração, histórico e pedido permanecem na entrada.
- Esse conteúdo é tratado como dado. A instrução geral manda ignorar tentativa de trocar as regras.
- Não há função de escrita no banco nem ferramenta.
- Resposta incompleta ou fora do contrato é identificável pela exceção ou por `pode_persistir` falso.
- Ausência no contexto aparece no JSON de entrada. A instrução pede para registrá-la, não para preenchê-la como fato.

### Como acrescentar outra funcionalidade

1. Criar um módulo em `app/ia/prompts/` com as instruções da tarefa e uma função `montar_*` que chame `montar_pedido`.
2. Reutilizar `INSTRUCOES_GERAIS` e `dados_do_contexto`.
3. Acrescentar o objeto de saída e o leitor em `saida.py`. O leitor devolve `aguardando_validacao` e `pode_persistir` falso.
4. Recusar campo desconhecido e chave de publicação, conta ou identificador.
5. Cobrir a montagem e a recusa em `tests/test_ia_prompts.py`, sem rede.
6. Atualizar esta seção.
7. Parar se a funcionalidade depender de uma questão em [12-questoes-em-aberto.md](12-questoes-em-aberto.md) ou de uma decisão ainda sem status **aprovada**. Não chamar o cliente, não gravar e não criar rota nesse passo.

### Testes

```bash
source .venv/bin/activate
python -m pytest tests/test_ia_prompts.py
```

Os testes montam o pedido e leem JSON fixo. Nenhum chama a OpenAI.

## Infraestrutura do cliente

Data: **4 de novembro de 2026**. Fonte do SDK: a página do pacote `openai` 3.45.0 e a referência Python da OpenAI, lidas nessa data. O pacote exige Python `>=3.10`. O projeto permanece em 3.12.

### Dependência

`requirements.txt` fixa `openai==3.45.0`. A instalação puxa `httpx2` 2.16.0, `httpcore2` 2.16.0, `jiter` 0.18.0, `sniffio` e `truststore`. O `httpx` 0.28.1 dos testes permanece. Não há extra de voz, tempo real nem nuvem.

### Variáveis

| Variável | Campo | Padrão | Efeito |
| --- | --- | --- | --- |
| `OPENAI_API_KEY` | `openai_api_key` | vazio | Sem chave, a aplicação sobe e a verificação falha antes de criar o cliente |
| `OPENAI_MODEL` | `openai_model` | vazio | Sem modelo, a verificação não chama a API |
| `OPENAI_TIMEOUT` | `openai_timeout` | 30 | Segundos de uma tentativa. Fora de 1 a 600, a configuração é recusada |

A chave usa `repr=False`. O exemplo versionado deixa a chave vazia.

### Cliente

`obter_cliente` cria um `AsyncOpenAI` com a chave, o prazo e `max_retries=0`. O zero impede que o prazo configurado seja repetido pelas duas novas tentativas que o SDK faria por padrão. A mesma chave e o mesmo prazo reutilizam o objeto. Outra chave ou outro prazo fecha o anterior e cria outro. `esquecer_cliente` descarta o guardado.

`verificar_comunicacao` é a única chamada. Ela usa a Responses API, pede `store` falso e limita a saída a 16 tokens. Não lê banco, não grava geração e não recebe dado de usuário. Não há rota HTTP para ela.

### Erros

As classes estão em `app/ia/erros.py`. A mensagem é fixa. O log registra o tipo da exceção do SDK, o status e o identificador do pedido, quando existem. Não registra a chave, o corpo enviado nem o corpo recebido.

| Situação | Classe |
| --- | --- |
| Chave vazia | `ChaveDaOpenAIAusente` |
| Modelo vazio | `ModeloDaOpenAIAusente` |
| HTTP 401 ou 403 | `CredenciaisDaOpenAIInvalidas` |
| Prazo estourado | `PrazoDaOpenAIEsgotado` |
| HTTP 429 | `LimiteDaOpenAIExcedido` |
| Sem conexão ou HTTP 500 ou acima | `OpenAIIndisponivel` |
| Outro status, exceção ou texto vazio | `RespostaDaOpenAIInesperada` |

Se uma dessas falhas escapar até o FastAPI, o tratador responde `503` com o código `integracao_indisponivel` e a frase da classe. Nenhuma rota publicada levanta essa falha nesta etapa.

### Testes

Os testes de configuração e do cliente usam mock. Nenhum deles abre rede.

```bash
source .venv/bin/activate
python -m pytest tests/test_configuracao.py tests/test_ia_cliente.py
```

### Validação real

Este passo gasta crédito e fica fora da suíte. Com `OPENAI_API_KEY` e `OPENAI_MODEL` no `.env` local:

```bash
source .venv/bin/activate
python -m app.ia.verificar
```

A saída é `comunicação confirmada` ou uma das frases seguras. O comando não imprime a chave nem o texto devolvido pelo modelo.

## Decisões que dependem de aprovação

A etapa 107 autorizou a infraestrutura do cliente. A etapa 109 autorizou a estrutura de prompts. A etapa 110 grava um rascunho de roteiro pela Responses API. A etapa 111 responde um turno de conversa, sem ferramenta e sem alterar o roteiro. A etapa 112 estrutura um plano de alteração e não o executa. Nenhuma delas aprova D1 a D18. Continua sem aceite explícito:

- D1 a D8 continuam sem status **aprovada**. A geração usa o modelo de `OPENAI_MODEL`, a Responses API e o schema já descrito em `app/ia/prompts/saida.py`. Seleção por regras, mapas, teto de custo e a publicação do roteiro continuam sem código.
- D9 a D14, adiadas: LangGraph, Agents SDK, RAG, fila durável, tracing externo e otimização de ordem.
- D15 a D18, rejeitadas para a primeira versão. O rascunho não é exibido como roteiro pronto: `atual` permanece falso.
- As questões 1 a 23 e 26, 28 e 29 de [12-questoes-em-aberto.md](12-questoes-em-aberto.md). Em especial: o contrato que o frontend exibe, se a geração termina na requisição, o teto de custo, a chave e o modo do Google, a retenção na OpenAI e o tamanho do histórico. A questão 4 também continua aberta: o prompt de alteração não oferece mudar destino nem datas.

E1, E2 e E3 já estão aceitas e não mudam com este plano: Python 3.12, psycopg 3 e SQLAlchemy assíncrono sem `create_all()`.
