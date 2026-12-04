# Limites de uso, de tamanho e de negócio

Lote D da tarefa 8 (AUD-02, AUD-09, AUD-10, AUD-15, AUD-17, AUD-18, AUD-23, AUD-35, AUD-39). Este arquivo descreve o que a API limita, como ajustar e o que **não** está coberto pelo código.

## 1. O que está limitado

### 1.1 Variáveis de ambiente

Todas têm padrão seguro e ficam em `app/configuracao.py`, classe `Limites` (herdada por `Configuracao`). Sobrescreva pela variável de mesmo nome em maiúsculas, no ambiente ou no `.env`. Valor fora da faixa permitida impede a subida. Os contratos de `app/esquemas/` leem estes valores **uma vez, na importação**: mudar a variável exige reiniciar o processo.

| Variável | Padrão | O que limita |
| --- | --- | --- |
| `VIAGEN_LIMITE_DIAS_MAXIMO` | 30 | `quantidade_de_dias` da viagem, da proposta e de cada destino (1 até o máximo) |
| `VIAGEN_LIMITE_VIAJANTES_MAXIMO` | 50 | `quantidade_de_viajantes` (1 até o máximo) |
| `VIAGEN_LIMITE_DESTINOS_POR_VIAGEM` | 10 | destinos de uma viagem (o 11º recebe 422 `limite_de_negocio`) |
| `VIAGEN_LIMITE_PONTOS_POR_DESTINO` | 20 | pontos turísticos por destino |
| `VIAGEN_LIMITE_DATA_ANOS_A_FRENTE` | 2 | a data de início vai até hoje + N anos de calendário, **na criação e na alteração** (a criação aceita também ontem, por fuso; a alteração tem piso 2000-01-01). A data de um **dia** do roteiro pode passar disso em até a duração máxima (30 dias) |
| `VIAGEN_LIMITE_CORPO_BYTES` | 65536 | corpo de `POST`/`PUT`/`PATCH`/`DELETE`; acima disso, 413 |
| `VIAGEN_LIMITE_HISTORICO_MENSAGENS` | 20 | últimas mensagens da conversa enviadas à IA |
| `VIAGEN_LIMITE_HISTORICO_CARACTERES` | 12000 | orçamento de caracteres do histórico enviado à IA (cada fala até 4000) |
| `VIAGEN_LIMITE_LOGIN_FALHAS` | 5 | falhas por **e-mail + IP do cliente**, na janela, antes do atraso |
| `VIAGEN_LIMITE_LOGIN_FALHAS_POR_EMAIL` | 20 | falhas por e-mail, de **qualquer IP**, na janela, antes do atraso (contém ataque distribuído) |
| `VIAGEN_PROXIES_CONFIAVEIS` | `127.0.0.1,::1` | IPs ou redes (CIDR) dos proxies de quem a API aceita o IP do cliente em `X-Viagen-IP-Cliente`; vazio = ninguém; item inválido impede a subida |
| `VIAGEN_LIMITE_LOGIN_JANELA_MINUTOS` | 15 | janela em que as falhas contam |
| `VIAGEN_LIMITE_LOGIN_ATRASO_INICIAL_SEGUNDOS` | 30 | atraso depois da 5ª falha; dobra a cada falha seguinte |
| `VIAGEN_LIMITE_LOGIN_ATRASO_MAXIMO_SEGUNDOS` | 900 | teto do atraso (não há bloqueio permanente) |
| `VIAGEN_LIMITE_CADASTRO_POR_IP_HORA` | 20 | tentativas de cadastro por IP do cliente, por hora |
| `VIAGEN_LIMITE_CADASTRO_POR_EMAIL_HORA` | 5 | tentativas de cadastro por e-mail normalizado, por hora |
| `VIAGEN_LIMITE_CADASTRO_GLOBAL_HORA` | 120 | tentativas de cadastro no total, por hora |
| `VIAGEN_LIMITE_ASSISTENTE_TURNOS_DIA` | 30 | turnos do assistente por usuário em 24 h |
| `VIAGEN_LIMITE_GERACOES_DIA` | 5 | gerações de roteiro por usuário em 24 h |
| `VIAGEN_LIMITE_GERACOES_SIMULTANEAS` | 1 | gerações de roteiro em andamento por usuário |
| `VIAGEN_LIMITE_GOOGLE_CHAMADAS_DIA` | 100 | **chamadas reais ao Google** por usuário em 24 h (ver 1.2) |
| `VIAGEN_ORCAMENTO_GOOGLE_POR_PARADA` | 4 | T18: orçamento de requisições ao Google **de uma geração** = este valor × paradas que exigem lugar + 20 (a recuperação soma `valor × vagas + 10`). Não gasta a cota de 100/dia da pessoa |
| `VIAGEN_LIMITE_GOOGLE_GERACAO_DIA` | 1500 | T18: teto diário do tráfego do Google **feito pela geração**, por usuário (categoria `google_geracao`); `VIAGEN_LIMITE_GERACOES_DIA` continua sendo o freio de abuso da geração em si |
| `VIAGEN_GOOGLE_CONCORRENCIA` | 5 | T18: consultas simultâneas ao Google por associação de lugares (1 a 10; 1 = em sequência) |
| `VIAGEN_GOOGLE_TENTATIVAS_EXTRAS` | 2 | T18: repetições de falha **transitória** (timeout, conexão, 5xx, 429 do Google) na identificação de lugares; 0 desliga. Nunca em 4xx, cota ou recusa |
| `VIAGEN_GOOGLE_CACHE_SEGUNDOS` | 21600 | T18: validade, só em memória, de uma resolução de lugar já aceita (0 desliga) |
| `VIAGEN_GOOGLE_FALHAS_PARA_ABRIR` | 8 | T18: disjuntor do Google. Depois de K falhas transitórias (timeout, conexão, 5xx, 429) **consecutivas**, sem nenhuma resposta do Google no meio, a geração/retomada para de consultar: nenhuma requisição sai, nada gasta o orçamento, as paradas restantes ficam "não consultadas" (`google_indisponivel`) e a geração termina `bloqueada`, retomável. Resposta do Google (inclusive 4xx e "sem resultado") zera a contagem; falhas esparsas (ex.: 10%) não disparam. 0 desliga |
| `VIAGEN_LIMITE_RETOMADAS_DIA` | 3 | T18: retomadas de um mesmo rascunho bloqueado em 24 h (429 `retomadas_esgotadas`). Contador em **memória do processo**: zera no restart e, com mais de um worker, vale **por worker** |
| `VIAGEN_DISTANCIA_EM_LINHA_RETA_KM` | 80 | T18: ponto obrigatório a mais que isto, **em linha reta**, de outro local do mesmo dia gera o conflito informativo `distancia` (nunca é tempo de viagem; sem Routes) |
| `VIAGEN_LIMITE_BUSCA_WEB_DIA` | 15 | buscas na web do assistente por usuário em 24 h (só com `VIAGEN_BUSCA_WEB_ATIVA=true`, desligada por padrão; ver `docs/ai/14-busca-web-do-assistente.md`) |

### 1.2 Resposta de limite

Excesso de uso ou de tentativas responde **429**, código `limite_excedido`, mensagem em português e o cabeçalho `Retry-After` em segundos:

```json
{"codigo": "limite_excedido", "mensagem": "Muitas tentativas de entrada. Aguarde um pouco e tente de novo."}
```

- **IP do cliente (R1).** O Next.js (BFF) chama a API, então a conexão sempre vem do IP dele. O BFF repete o IP do navegador no cabeçalho **`X-Viagen-IP-Cliente`** (um IPv4 ou IPv6 puro, sem porta). A API só o aceita quando a **conexão** vem de um proxy confiável (`VIAGEN_PROXIES_CONFIAVEIS`, padrão `127.0.0.1` e `::1`); vindo de qualquer outro endereço, ou com valor que não seja IP, o cabeçalho é ignorado e a chave é o IP da conexão. Se o BFF roda em outra máquina, configure o IP ou a rede dele nessa variável. **IPv6 vale pela rede /64** (O8): `2001:db8::1` e `2001:db8::ffff` são o mesmo cliente, para quem recebe um /64 inteiro não escapar do atraso trocando de endereço. Escolhi o /64 porque é o que um assinante costuma ter; a contrapartida é que uma rede /64 compartilhada (raro) divide o limite, e quem tem uma faixa maior (por exemplo /48) ainda rotaciona entre /64. IPv4 e IPv6 mapeado em IPv4 (`::ffff:a.b.c.d`) valem pelo endereço IPv4. **uvicorn em socket Unix (`--uds`) desliga o limite por IP (O9):** nesse modo a conexão não tem `client`, e a API devolve IP desconhecido **antes** de olhar o cabeçalho, mesmo com o BFF configurado; ficam só o teto por e-mail e os baldes de e-mail e global do cadastro. Para ter limite por IP, rode o uvicorn em TCP (`--host/--port`) e inclua o endereço do BFF em `VIAGEN_PROXIES_CONFIAVEIS`.

  **Aviso de configuração (O8):** se `X-Viagen-IP-Cliente` chegar de conexão **não** confiável, a API registra **uma vez por processo** o evento `ip_do_cliente_ignorado` no logger `viagen.seguranca` (sem IP nem dado pessoal). É o sinal de `VIAGEN_PROXIES_CONFIAVEIS` sem o endereço do BFF, ou de alguém forjando o cabeçalho; não há contagem de ocorrências.

  **Sem cabeçalho válido (R1, Rodada 4):** conexão de proxy confiável sem `X-Viagen-IP-Cliente` (ausente, vazio ou que não é IP) tem **IP desconhecido**, não o IP do BFF. Para IP desconhecido, o **cadastro pula o balde por IP** (ficam e-mail 5/h e global 120/h) e o **login não aplica o atraso e-mail+IP** (fica só o teto de 20 falhas por e-mail). Conexão direta de IP **não** confiável continua usando o IP da conexão e ignora o cabeçalho. Assim, esquecer a configuração do IP no FE não derruba o site inteiro; o custo é perder o limite por IP até configurar. O FE falha a subida em produção sem a configuração (opt-out explícito).
- **Login:** a chave do atraso é **e-mail normalizado + IP do cliente**. Depois de 5 falhas dessa dupla em 15 minutos, as tentativas seguintes **dela** recebem 429 durante 30 s; cada nova falha dobra o atraso (60, 120, 240, 480 e no máximo 900 s). Quem erra a senha de outra pessoa de um IP diferente não trava a dona da conta. Um **teto por e-mail**, de qualquer IP (20 falhas em 15 minutos, configurável), aplica o mesmo atraso progressivo a todos os IPs e contém o ataque distribuído; nesse caso a dona também espera, e é o preço de conter o ataque. Tentativa durante o atraso não conta como falha nem o prolonga. Um login certo zera a contagem do par e a do e-mail. Vale para e-mail que existe ou não. Não há bloqueio permanente.
- **Cadastro:** por e-mail (5/h), por IP do cliente (20/h) e no total (120/h). O **teto global pode ser esgotado** por uma pessoa com muitos IPs, deixando novas contas fora do ar por até uma hora; aceito e documentado (projeto acadêmico, sem verificação de e-mail para cobrar mais).
- **Assistente e geração:** contados por usuário em 24 h. Quando só o banco estourou o limite (por exemplo, depois de um reinício), o `Retry-After` é o tempo até a geração mais antiga da janela sair dela, não 24 h.
- **Google (R2): conta chamadas reais, não requisições.** A dependência da rota guarda o usuário em uma `ContextVar` (`app/mapas/uso.py`) e um gancho do cliente HTTP de mapas (`event_hooks` do `httpx`, `app/mapas/cliente.py`) gasta **1 uso antes de cada requisição ao Google**, em qualquer fluxo: pesquisa, rota, matriz, identificação de parada (inclusive a da geração e a do cálculo), consulta do assistente e **execução de confirmação**. Uma otimização que faz 8 chamadas gasta 8. Escolhi essa forma, em vez de peso por operação, porque era simples (um ponto só) e exata: não depende de adivinhar quantas chamadas uma operação fará. Rotas protegidas: `cidades/pesquisa`, `pontos-turisticos/pesquisa`, `trajetos/calculo` e `confirmacoes/{id}/execucao`; o assistente e a geração também usam a mesma cota nas consultas que fazem. A rota ainda recusa de saída com 429 se a cota já acabou; se acabar no meio do pedido, a chamada recebe `CotaDoGoogleExcedida` (uma falha de mapas): rotas respondem 429 `limite_excedido` e os fluxos que já toleram falha do Google (assistente, geração) seguem sem aquela consulta. Chamadas já feitas antes do estouro foram cobradas e não voltam. `/paises/pesquisa` usa lista local e não conta.
- O limite por IP usa o cabeçalho do BFF, nas condições acima (ver 3).

### 1.3 Tamanho e conteúdo dos campos

- Corpo acima de `VIAGEN_LIMITE_CORPO_BYTES`: **413**, `{"codigo": "corpo_grande", "mensagem": "O corpo da requisição é grande demais."}`. Vale com `Content-Length` e com corpo em pedaços.
- Texto com o caractere NUL (`\u0000`) em qualquer campo: **422** `dados_invalidos` (campo `corpo`, mensagem `caractere inválido`). O PostgreSQL não aceita NUL.
- Inteiros acima de `integer` (≈ 2 × 10⁹) ou pedido que o banco recuse com erro de dado: **422** (antes era 500). Nenhum parâmetro ou SQL vai à resposta nem ao log (`hide_parameters` no motor).
- Passar de um limite de negócio dentro do serviço (como o 11º destino): **422** `limite_de_negocio` com a mensagem do limite.
- Tetos de texto por campo: ver a seção 8.7. Textos de leitura (`*Saida`) não têm teto: dado já gravado acima do teto continua sendo lido; só uma nova escrita desse campo é validada.
- Texto vindo do Google acima do teto do lugar (nome 300, endereço 600, cidade e país 200) é **cortado**, não rejeitado.

### 1.4 Viagem antiga fora dos limites

Viagem gravada antes dos limites (mais de 30 dias, mais de 50 viajantes, mais de 10 destinos, mais de 20 pontos em um destino, data de início além de hoje + 2 anos ou antes de 2000, ou data que estoura `date.max`) continua legível e editável nos campos que não violam o teto. A **geração de roteiro e o turno do assistente** recusam antes de chamar a OpenAI, sem custo: a geração devolve `status_geracao = "bloqueada"` com `codigo_erro = "viagem_fora_dos_limites"`; o turno devolve o mesmo código na `geracao` e nenhuma fala do assistente.

### 1.5 Senhas, URLs e fotos

- Senha de 8 a 128 caracteres. No **cadastro** (e na futura troca de senha), a senha não pode ser comum (lista em `app/senhas_comuns.py`: sequências, teclado, repetição, senhas conhecidas com sufixo numérico, variações com `@`, `0` etc.), nem igual ao e-mail, à parte antes do `@` ou ao nome. O erro é 422 em `senha`, mensagem `senha muito comum ou previsível`. O **login não aplica** essa regra, para a conta antiga com senha fraca continuar entrando.
- **Fonte da lista de senhas:** lista própria, escrita para o projeto a partir de padrões amplamente conhecidos de senha fraca. Nenhum arquivo de terceiros foi copiado nem baixado, então não há licença a respeitar. É uma barreira contra o óbvio, não um medidor de força.
- `link_da_imagem_de_capa`: só `https`, com **nome de domínio público** (recusa IP literal, `localhost`, nomes sem ponto e sufixos internos como `.local`, `.internal`, `.corp`), com host, sem usuário e senha, sem espaço, até 2048 caracteres (422 `endereco inválido`). Dado antigo (`http`, `javascript:`) continua sendo lido; o FrontEnd já filtra.
- `caminho_da_foto`: vazio (vira nulo), um `https` válido ou um caminho relativo simples (`fotos/perfil`: letras, dígitos, `.`, `_`, `-`, `/`, sem `..`, sem barra inicial, sem esquema, até 500).
- Enumeração de e-mail (AUD-18): **só mitigação.** O cadastro com e-mail já usado continua 409 `conflito` com mensagem fixa; o rate limit de cadastro por e-mail e no total reduz a sondagem. Resposta neutra exige verificação por e-mail e não existe provedor configurado.

### 1.6 Senha atual (Lote E, O2)

`POST /auth/senha`, a troca de e-mail e `DELETE /usuarios/{id}` conferem a senha atual e **reaproveitam o limitador do login**: cada `senha_atual` errada conta como falha de login da conta (e-mail + IP do cliente e o teto por e-mail), e o atraso volta como `429` com `Retry-After`. **Consequência aceita:** quem só tem o token pode esgotar o teto por e-mail (20 falhas em 15 minutos) e atrasar o login da dona da conta; é o preço de não abrir um atalho de força bruta pela senha atual. `senha_atual` correta zera a contagem. Conta alheia no `DELETE` responde `404` sem conferir senha e sem contar falha.

## 2. Logs de segurança

Logger `viagen.seguranca` (`app/seguranca.py`), nível WARNING, **sem dado pessoal**: sem e-mail, nome, senha, token, IP, texto do usuário nem id de viagem. Eventos: `login_recusado`, `login_falhas_acima_do_limite` (número de falhas e atraso), `login_limitado` (espera), `cadastro_limitado`, `cota_diaria_excedida` (categoria e limite), `geracao_simultanea_recusada`, `corpo_grande_recusado`, `nao_autenticado` (padrão da rota, sem os UUIDs), e os da conta (Lote E): `sessoes_encerradas`, `senha_alterada`, `senha_atual_incorreta`, `email_alterado`, `conta_excluida`. Os parâmetros do SQLAlchemy não aparecem em exceções (`hide_parameters=True`). O log geral continua em `INFO`, sem destino definido pela aplicação.

## 3. Limitações do contador em memória (leia antes de fazer deploy)

O `Limitador` (`app/limitador.py`) guarda tudo na **memória do processo**:

1. **Zera ao reiniciar.** Falhas de login, cotas do Google e cota diária contadas em memória voltam a zero a cada reinício. Mitigação parcial: a cota de **IA** (assistente e geração) também consulta o banco (`geracoes` das últimas 24 h, `app/servicos/cota.py`) e vale o maior dos dois números.
2. **Não vale entre processos ou instâncias.** Com `uvicorn --workers N` ou várias instâncias, cada processo conta sozinho e o limite efetivo vira N vezes o configurado. Hoje há 1 processo (ver `README.md`, seção Como rodar). Antes de escalar, trocar por contador compartilhado (tabela no PostgreSQL ou Redis); isso exigiria migration ou infraestrutura nova.
3. **Sem o cabeçalho, o IP do cliente é desconhecido** (conexão de proxy confiável) e o limite por IP não age, a menos que o BFF envie `X-Viagen-IP-Cliente` por uma conexão de proxy confiável (ver 1.2). O cabeçalho só vale se o BFF o preencher **a partir do IP real do navegador** (e não repassar um valor do cliente) e se `VIAGEN_PROXIES_CONFIAVEIS` for só o BFF. Atrás de outro proxy/CDN, o BFF precisa ler o IP no cabeçalho que esse proxy garante.
4. **Apagar a viagem apaga as gerações dela**, e com elas a contagem do banco. A contagem em memória cobre isso até o reinício. Quem apagar viagens e reiniciar o processo recupera a cota; só o gasto real no provedor é a barreira final (ver 4).
5. A cota de **IA** (assistente e geração) é consumida ao iniciar o pedido, mesmo que ele falhe depois (exceção, Lote G O6: a `POST` de geração que só devolve a geração já em curso devolve o uso, `Limitador.devolver`); um pedido inválido (422) nessas rotas também gasta um uso. A do **Google** é consumida por chamada real, no momento da chamada.
6. Se o e-mail é digitado com maiúsculas, espaços ou diferente por acento, a chave é só `strip().lower()`.

## 4. O que precisa ser configurado nos consoles (fora do código)

O código limita o uso **por usuário**. O gasto total só é limitado de fato no fornecedor. Nada abaixo foi verificado ou configurado pela API; é tarefa da responsável pelo projeto.

### OpenAI (console da plataforma)
- Defina no projeto (ou na organização) usado pela chave do ViaGen um **limite de orçamento** e **alertas de gasto**. **Confira no console atual** como esse recurso se chama e se ele **bloqueia** as requisições ao atingir o valor ou apenas avisa; a nomenclatura e o comportamento mudam e não foram verificados por este projeto. Registre o que o console mostra.
- Use uma **chave exclusiva do ViaGen**, com as menores permissões possíveis, e acompanhe o uso diário. Revogue e troque a chave se houver gasto inesperado.

### Google Cloud (Google Maps Platform)
- **Orçamento e alertas de faturamento NÃO interrompem o gasto**: só avisam (e-mail, Pub/Sub). Não os trate como teto. Cortar o faturamento exige uma automação própria (por exemplo, Pub/Sub e uma função que desliga o faturamento do projeto) ou ação manual.
- **O corte real é por cota por API.** Em **Cotas** de cada API usada (Places API (New) e Routes API), defina um limite de **requisições por dia** compatível com o uso esperado; ao chegar nele o Google passa a recusar as chamadas (a API devolve 429, que o ViaGen mostra como `mapas_limite`).
- A chave do **servidor** (`GOOGLE_MAPS_API_KEY`): restrinja **por API** (apenas Places e Routes) e **por endereço IP** do servidor da API.
- A chave pública do navegador (`NEXT_PUBLIC_GOOGLE_MAPS_API_KEY`, só o SDK do mapa): restrinja **por referenciador HTTP** (domínios do site) e por API (Maps JavaScript).
- Crie orçamento e alertas de faturamento (50%, 90%, 100%) **para ser avisada**, junto com as cotas acima, que são o teto.
- Mantenha as duas chaves separadas e fora do repositório.

## 5. Onde está o código

| Assunto | Arquivo |
| --- | --- |
| Variáveis e padrões | `app/configuracao.py` (`Limites`) |
| Contadores | `app/limitador.py`, `app/seguranca.py` |
| Cotas nas rotas | `app/rotas/cotas.py`, `app/servicos/cota.py` |
| Login e cadastro | `app/rotas/conta.py` |
| Corpo grande | `app/limite_de_corpo.py` (registrado em `app/main.py`) |
| Erros 413/422/429 | `app/erros.py` |
| NUL | `app/validacao.py` |
| Datas, dias, URL, foto | `app/esquemas/tipos.py` e os contratos |
| Senhas | `app/senhas_comuns.py`, `app/esquemas/usuario.py` |
| Viagem fora dos limites, estouro de data | `app/ia/validacao.py`, `app/servicos/contexto_da_viagem.py`, `app/ia/orquestrador.py`, `app/ia/assistente.py` |
| Histórico enviado à IA | `app/ia/assistente.py` (`_historico_dentro_do_orcamento`) |
| Destinos por viagem | `app/servicos/destino.py` |

## 6. Erros de cota no cliente de mapas (rodada 3)

`classificar_falha` (`app/mapas/cliente.py`) devolve **como está** qualquer `ErroDoGoogleMaps` que já nasceu dentro da integração, em especial `CotaDoGoogleExcedida`, levantada pelo gancho que conta chamadas. Antes ela caía no `except Exception` das funções de `app/mapas/` e virava "Google indisponível". Agora a rota responde **429 `limite_excedido` com `Retry-After`**, o log de segurança registra `cota_diaria_excedida` (e não um falso alerta de indisponibilidade do Google) e os fluxos que toleram falha do Google, como o recálculo de deslocamento da execução de uma confirmação, seguem sem a consulta. Coberto por `tests/test_cota_do_google_ponta_a_ponta.py`, que atravessa o gancho real com `httpx.MockTransport` (sem rede) em pesquisa de cidades, de lugares, detalhe de lugar, pontos turísticos, matriz e rota.

## 7. Pior caso real da geração de roteiro e dos mapas (Lote G, R2)

**Janela de "geração em curso".** Uma geração `planejamento_inicial` aberta (`pendente`/`em_andamento`) conta como em curso por `janela_de_geracao_em_curso` = prazo da OpenAI da geração (`max(VIAGEN_OPENAI_TIMEOUT, 180)`, teto 600) **+ 300 s** de folga (`MARGEM_DA_GERACAO`, `app/configuracao.py`). Padrão: **480 s**; no teto da OpenAI, 900 s. Uma `POST .../geracoes/roteiro` dentro da janela devolve a tentativa aberta, sem nova chamada paga. Depois dela a tentativa antiga vira `falhou` (`tentativa_interrompida`) e a nova segue. Antes era só o prazo da OpenAI (180 s), menor que a duração real: uma `POST` aos 181 s, com a primeira ainda associando lugares, iniciava uma segunda geração paga. Sem migration.

**O que compõe a duração (por requisição de geração):**

| Etapa | Limite | Observação |
|---|---|---|
| OpenAI (`_solicitar`) | `max(VIAGEN_OPENAI_TIMEOUT, 180)` s, no máximo 600 s | teto real: o cliente interrompe |
| Validação do candidato | sem espera externa | desprezível |
| Associação de lugares (Google) | **sem teto de tempo nem de chamadas por geração** | paradas sem lugar são resolvidas **em sequência**, de 1 a 3 chamadas cada (retângulo do destino, busca, detalhe), cada uma com até `VIAGEN_GOOGLE_MAPS_TIMEOUT` (10 s; máx. 60 s) |
| Gravação | uma transação | desprezível |

Os "60 s de associação" e as "8 chamadas" citados antes são **estimativas, não tetos**. O único teto real nas chamadas ao Google é a **cota diária por usuário** (`VIAGEN_LIMITE_GOOGLE_CHAMADAS_DIA`, 100 em 24 h, ver 1.2): no pior caso, um roteiro longo gasta a cota restante (cada chamada com 10 s) e a associação pode durar centenas de segundos. Se passar da janela de 480 s e a primeira ainda estiver rodando, é possível uma segunda geração (paga) — agora só em roteiros excepcionalmente longos com o Google lento, e não mais a partir dos 180 s.

**Proposta (não implementada, muda comportamento visível):** limitar a associação a um orçamento por geração, por exemplo **no máximo 40 chamadas ao Google e 90 s de relógio**, o que ocorrer primeiro; ao estourar, o rascunho é gravado com as paradas restantes sem lugar vinculado (o BE já tolera falha do Google nessa etapa, então o contrato não muda, mas paradas ficariam sem mapa e sem botão de lugar). Com esse teto, a janela poderia cair para o prazo da OpenAI + ~150 s. Decisão do Maestro/responsável.

**Leitura (R4).** A mesma janela vale para `GET /viagens/{id}/geracoes` e `GET .../geracoes/{id}`: uma geração `planejamento_inicial` aberta há mais que a janela é *apresentada* como `falhou`/`tentativa_interrompida`. Decidi **só apresentar, sem gravar**: GET não escreve (o serviço de leitura nunca grava), não corre contra a geração que ainda esteja rodando e termine depois (ela não é sobrescrita por uma leitura) e dispensa migration e trava. A linha só é encerrada de fato pela próxima `POST`. Sem isso, uma geração presa (queda do processo, exceção não prevista) deixava a tela em "gerando" para sempre, sem oferecer **Gerar**. A regra não se aplica a gerações do assistente nem às já finais.

**Cota (O6).** A `POST` de geração que devolve a geração já aberta não chama a OpenAI nem grava nada, então o uso diário gasto pela dependência é devolvido. Gerações novas, bloqueadas ou com falha continuam gastando o uso.

## 8. Regras de validação dos contratos

Os campos, tipos e códigos de cada rota estão no OpenAPI (`/docs`) e em `app/esquemas/`. Esta seção guarda só o que o OpenAPI não diz: invariantes, semântica de ausente/nulo/vazio, legado e tetos de texto. Conferida contra o código em 25/11/2026.

### 8.1 Convenções que valem para todos os contratos

- **Corpo estrito.** `ModeloApi` (`app/validacao.py`) recusa campo desconhecido e tira espaços das pontas dos textos.
- **Cadastro, atualização e saída são classes distintas** (`app/esquemas/base.py`). O cadastro não aceita chave gerada, datas do banco nem o dono (`id_do_usuario` vem do token, nunca do corpo). A saída é plana: sem relacionamento, sem senha nem hash, e o serviço a monta campo a campo (o esquema não lê o model).
- **Atualização parcial (PATCH).** Campo **ausente** conserva o valor gravado. **`null`** entra em `campos_informados` e apaga só se a coluna aceita nulo; em campo obrigatório (nome, e-mail, datas, quantidades, status, `local_de_partida`) `null` é **recusado**. Em `TextoOpcional`, texto vazio vira `null` e portanto **apaga**. Os serviços gravam só `campos_informados`.
- **Tipos estritos** (`app/esquemas/tipos.py`): número solto não vira data, hora nem instante; `1` e `true` não se confundem em inteiro e booleano; **float é recusado em decimal** (não guarda `numeric`), enquanto inteiro e texto numérico são aceitos; decimais trafegam como texto, com ponto. Hora é sem fuso; instante exige fuso.
- **Erros públicos não repetem o valor recebido** (senha, e-mail, texto): `app/erros.py` traduz o tipo do erro em frases fixas (`campo obrigatório`, `tipo inválido`, `formato inválido`, `valor inválido`, `valor fora do limite`, `valor não permitido`, `tamanho inválido`, `campo não reconhecido`).
- **Código gravado x rótulo.** Onde o dicionário tem rótulo, a entrada aceita o código ou o rótulo e a saída devolve sempre o código; qualquer outra forma é 422 e não vira outro código. Vale para `estilo_de_viagem` e `tipo_de_acomodacao` (preferência, por exemplo `Econômico` vira `economico`), `faixa_de_orcamento` (viagem) e `aparencia_da_tela` (`Claro`, `Escuro`, `Sistema`; `CLARO` não entra). `idioma` aceita só `pt-BR` (`pt-br` é recusado) e `moeda` só `BRL`; novo valor exige mudar o `CHECK` do banco. Em `status_exibicao` (proposta), `horario_visita`, `origem`/`status_geracao`, `quem_escreveu`, `conferencia`/`decisao` e `tipo_busca` não há rótulo, só o código do `CHECK`.
- O schema confere só o **formato** dos identificadores. Existência, posse, unicidade e conflito ficam no serviço (404 para recurso alheio ou ausente, 409 para conflito).

### 8.2 Conta

- **Aceite dos termos.** O cadastro exige `aceitou_termos: true`; `false` é recusado. Na transição vale também a presença de `data_aceite_termos`, mas o valor é **ignorado**: a data gravada é a do servidor. `versao_dos_termos`, quando enviada, precisa ser a vigente (senão 422); ausente grava a vigente. O erro de aceite aponta o campo `aceitou_termos` (`app/esquemas/usuario.py`).
- **Atualização de perfil.** `nome_completo` e `email` não aceitam `null`; `telefone`, `pais_onde_mora` e `caminho_da_foto` aceitam (apagam). Trocar o e-mail exige `senha_atual` (ausente: 422; errada: 403 `senha_atual_incorreta`; ver 1.6). `id`, `senha` e `data_aceite_termos` são recusados como campo desconhecido; a senha só muda em `POST /auth/senha`.
- **Login** valida só tamanho da senha (8 a 128), sem a política de senhas comuns (ver 1.5).
- A exclusão de conta apaga preferência, notificações e configurações por `ON DELETE CASCADE`.

### 8.3 Viagem

- **Orçamento.** `faixa_de_orcamento` aceita os códigos antigos (`nao_definido`, `ate_3000`, `de_3000_a_5000`, `de_5000_a_8000`, `de_8000_a_12000`, `acima_12000`) e os novos, por pessoa (`ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000`, `personalizado`), mais os rótulos do dicionário. `orcamento_por_pessoa` é texto decimal em reais **por pessoa** (não é multiplicado por `quantidade_de_viajantes`), maior que zero, até 2 casas e 12 dígitos (`"1999.90"`; `10.5` solto é recusado). É **obrigatório** com `personalizado` e **proibido** nas outras faixas. Na atualização, enviar o valor sem a faixa no mesmo pedido é 422, e trocar para faixa predefinida **apaga** o valor gravado se ele não vier no pedido (`app/servicos/viagem.py:92`).
- **Datas.** Criação: de ontem até hoje + N anos; atualização: de 2000-01-01 até o mesmo teto (ver 1.1). A atualização usa o mesmo teto da criação para a IA não recusar depois o que a edição aceitou.
- **Campos obsoletos.** `meio_de_locomocao` e `evitar_pedagios` ainda são **aceitos e ignorados** (qualquer valor; não são validados, gravados nem devolvidos) para não dar 422 em cliente antigo. O cálculo de deslocamento usa sempre carro (`app/esquemas/viagem.py:59-65`).
- `moeda` ausente na atualização permanece `BRL`. `id_lugar_partida` ausente conserva, `null` apaga; lugar inexistente é 404 antes do `flush`.
- **Compatibilidade.** O corpo antigo de destino, só com `nome_destino`, continua válido; campos novos omitidos ficam nulos, e registro antigo devolve nulo em país, cidade e permanência e `pontos` vazio.

### 8.4 Destino e pontos

- `id_lugar` é só UUID interno de `lugares`; Place ID do Google ali é 422. `id_google_cidade` e `id_google` dos pontos são **Place ID externo**: sem `/`, sem espaço e **não podem ter formato de UUID** (para não confundir com identificador interno). Não são `lugares.id`.
- `sigla_do_pais`: duas letras ASCII do catálogo ISO local, gravadas em maiúsculas; vazio vira nulo; fora do catálogo é 422.
- `quantidade_de_dias` do destino: de 1 até o máximo de dias (ver 1.1).
- `pontos`: no máximo `VIAGEN_LIMITE_PONTOS_POR_DESTINO`; o **mesmo Place ID não se repete** na lista; a ordem da lista vira `ordem`. Na atualização a lista **substitui** as seleções, `[]` remove todas, ausente conserva e `null` é recusado.
- A atualização não move o destino de viagem nem muda a ordem; `ReordenacaoDeDestinos` recebe a lista completa e a conferência (incompleta, repetida, de outra viagem) é do serviço.

### 8.5 Proposta, dia, parada e trajeto

- **Proposta.** `numero_da_proposta` e `atual` não são do corpo. Valem o índice de uma proposta `atual` por viagem e o `CHECK` `propostas_atual_so_se_aprovada` (a atual precisa estar `aprovado` ou `aprovado_com_ressalvas`); o serviço antecipa as duas regras. `PUT .../atual` só aceita status visível (409 senão).
- **Dia.** `numero_do_dia` de 1 a 366 e `data_dia = data_inicio + numero_do_dia - 1` conferida no serviço. A data do dia pode passar do teto de datas em até a duração máxima (ver 1.1). `(proposta, numero)` e `(proposta, data)` são únicos no banco.
- **Parada.** `ordem_no_dia` de 1 a 200, única no dia. `hora_de_fim` pode ser anterior a `hora_de_inicio` (o banco não compara). `horario_visita` ausente fica `ainda_nao_verificado`; `null` é recusado. `destaques` até 8 itens (200 caracteres cada) e `dicas` até 6 (300 cada).
- **Trajeto.** `id_saida` e `id_chegada` são obrigatórios e **diferentes** (`CHECK trajetos_pontas_diferentes`); na atualização, ponta omitida permanece a gravada e as duas são conferidas de novo no mesmo dia. Cada ponta é única no banco; a chegada precisa ser a parada seguinte do mesmo dia (serviço). `servico` ausente fica `rotas_do_google`. `distancia_em_metros` e `tempo_em_segundos` são inteiros de 0 a 2.000.000.000.
- **Lugar.** `latitude` e `longitude` vêm **juntas ou nenhuma** (o banco não tem `CHECK`; a paridade é do contrato), em `numeric(9, 6)`, entre -90 e 90 e entre -180 e 180; float é recusado. `id_google` é único.

### 8.6 Geração, chamada de IA, aviso, mensagem, notificação e configuração

- **Geração.** `codigo_erro` é nome curto para a equipe (`^[a-z0-9_]{1,64}$`), não a frase da pessoa. `id_proposta_gerada` é único: uma proposta entra em no máximo uma tentativa.
- **Chamada de IA.** Guarda metadado, não o prompt nem a resposta. As contagens de texto enviado, reusado e resposta são **contagens de tokens** (inteiros de 0 a 2.000.000.000; float e booleano recusados). `custo_dolar` trafega como texto, `numeric(12, 6)`, zero ou mais, em dólar do fornecedor. `codigo_erro` segue o mesmo formato da geração, mas é o código da chamada.
- **Aviso de roteiro.** `problema` segue o formato curto de `codigo_erro`; `mensagem` é a frase que a pessoa lê. A combinação de `nao_mostrar` com o status da proposta é regra da aplicação, não do schema.
- **Notificação.** Três interruptores booleanos (`avisa_roteiro` e `avisa_viagem` padrão `true`, `avisa_novidades` padrão `false`); texto e número não viram interruptor.
- **Configuração.** `tamanho_da_fonte`: `pequeno`, `padrao`, `grande`, `muito_grande`; ausente na alteração conserva.

### 8.7 Tetos de texto por campo (entrada)

Textos de leitura (`*Saida`) não têm teto (ver 1.3). Os tetos abaixo são de **entrada** e existem porque a coluna é `text` sem limite no PostgreSQL.

| Contrato | Campo: teto |
| --- | --- |
| Conta | `nome_completo` 120; `email` 254; `telefone` 32; `pais_onde_mora` 80; `caminho_da_foto` 500; `senha` 8 a 128; `senha_atual` 128 |
| Preferência | `interesses` e `destinos_que_quer_evitar` 500 |
| Viagem | `local_de_partida` 200; `atracoes` e `observacoes` 2000; `resumo_do_roteiro` 500; `link_da_imagem_de_capa` 2048 |
| Destino | `nome_destino`, `cidade`, `pais` 120; `id_google_cidade` 300 |
| Ponto do destino | `nome` 200; `id_google` 300; `texto` 500; `local` 300; `cidade` e `pais` 120 |
| Dia | `titulo_do_dia` 200 |
| Parada | `nome_da_parada` 200; `cidade` e `pais` 120; `comentario` 1000; `atividade_principal` 200; `descricao` 2000 |
| Trajeto | `transporte` 40; `servico` 64 |
| Lugar | nome 300; endereço 600; cidade e país 200 (texto do Google acima disso é cortado) |
| Mensagem | `texto_da_mensagem` 4000 |
| Geração e aviso | `codigo_erro` e `problema` 64; `mensagem` do aviso 1000 |
| Chamada de IA | `fornecedor` 64; `modelo` 128; `esforco` e `modo_de_raciocinio` 32; `codigo_erro` 64; `ordem_da_chamada` até 1000 |
| Pesquisas | país 80; cidade e ponto turístico 120 (ponto: mínimo 2 e ao menos uma letra ou dígito); `sigla_do_pais` 2 letras; `id_google_cidade` 300 |
