# Contrato entre o frontend e a API

Este documento é o contrato BackEnd e FrontEnd por endpoint: semântica, erros, ordem das chamadas e regras que o frontend precisa respeitar. Não repete o que o OpenAPI diz melhor (campos e tipos de cada schema).

Fontes de verdade:

| Assunto | Fonte |
| --- | --- |
| Rotas, métodos, campos, tipos, códigos de status | OpenAPI (`/openapi.json`, só com `VIAGEN_AMBIENTE=local` explícito; sem a variável o padrão é `producao` e `/docs`, `/redoc` e `/openapi.json` respondem `404`). 55 caminhos, 85 operações |
| Corpo de erro e lista de códigos | [arquitetura.md (Camadas e padrões)](arquitetura.md#camadas-e-padrões) e a tabela da seção 2 |
| Sessão, senha, e-mail, exclusão e termos | [sessao-e-conta.md](sessao-e-conta.md) |
| CORS, JWT e variáveis | [arquitetura.md (Variáveis de ambiente)](arquitetura.md#variáveis-de-ambiente) |
| Limites de uso e cotas | [limites.md](limites.md) |
| Fluxo da IA | [ai/13-arquitetura-de-integracao.md](ai/13-arquitetura-de-integracao.md) |
| Google Maps | [integracao-google-maps.md](integracao-google-maps.md) |
| Lado do frontend (BFF, cookies, telas) | `ViaGen-FrontEnd/docs/integracao-frontend.md` e o código em `src/app/api/**` e `src/funcoes/api/**` |

Não há prefixo `/v1`. A API composta em `app/main.py` registra os módulos de `app/rotas/` (`saude`, `conta`, `dados_da_conta`, `viagem`, `lugar`, `localidade`, `assistente`, `confirmacao`). `viagem.py` inclui o pacote `app/rotas/planejamento/` (`viagens`, `destinos`, `propostas`, `dias`, `paradas`, `trajetos`). O contrato HTTP não mudou com a refatoração da Tarefa 14.

## 1. Convenções

- **Autenticação.** Fora `GET /health`, `POST /usuarios`, `POST /auth/registrar` e `POST /auth/login`, toda rota exige `Authorization: Bearer <JWT>`. O dono vem do token. O UUID do caminho é só o alvo; nenhum corpo, query ou caminho leva o "solicitante".
- **Posse.** Recurso de outra conta, recurso ausente e elo quebrado na cadeia (viagem, proposta, dia, parada, trajeto, conversa, confirmação) respondem o mesmo `404 nao_encontrado`. A interface trata como ausência e não distingue posse. `403` só existe para `senha_atual_incorreta` (seção 4.1). Não há caminho só com o id de dia, parada, trajeto, geração ou mensagem: a busca sempre percorre a viagem.
- **CORS.** `VIAGEN_CORS_ORIGENS`; métodos `GET`, `POST`, `PATCH`, `PUT`, `DELETE`, `OPTIONS`; cabeçalhos `Authorization`, `Content-Type`, `Accept`; `allow_credentials` falso. Só o servidor do Next.js chama a API (seção 3).
- **Formato.** JSON em snake_case e em português. Identificadores são UUID (`usuario-001` e similares não passam). Data de calendário `AAAA-MM-DD`. Instante ISO-8601 com fuso. Horário de parada `HH:MM:SS` sem fuso. Decimal (coordenada, `orcamento_por_pessoa`) viaja como texto. Campo desconhecido no corpo responde `422`. Texto perde espaços nas pontas.
- **Códigos de sucesso.** Leitura `200`, criação `201`, alteração parcial `PATCH` `200`, substituição `PUT` `200`, exclusão `DELETE` `204` sem corpo. A geração de roteiro e o turno do assistente também respondem `201`. Os `POST` de cálculo, de pesquisa, de seleção, de execução e de cancelamento respondem `200`.
- **`PATCH` é parcial.** Campo ausente conserva o valor. `null` apaga onde o campo é anulável e é recusado (`422`) em campo obrigatório. Exceções estão nas seções de cada recurso (configuração exige os dois campos).
- **Paginação.** Onde a listagem existe: query `limite` de 1 a 100 (padrão 20) e `deslocamento` a partir de 0. Fora do intervalo, `422`. A resposta é um array JSON, sem total; para ler tudo, o cliente avança até receber menos de `limite` itens (o BFF usa 100). Implementação interna em `app/repositorios/paginacao.py`.
- **Corpo máximo** 64 KiB: acima disso `413 corpo_grande`.
- **Valor nulo com `200`.** `GET` de preferência, configuração, conversa e `GET .../propostas/atual` respondem `200` com corpo `null` quando a linha não existe. Notificação responde lista (vazia, se não houver linha).

## 2. Erros

Corpo: `{"codigo", "mensagem"}` e, conforme o caso, `campos` (`[{campo, mensagem}]`, em `422`), `motivo` e `paradas_sem_localizacao`. A mensagem nunca devolve o valor recebido.

| HTTP | `codigo` | Quando |
| --- | --- | --- |
| 401 | `nao_autenticado` | Token ausente, inválido, expirado, `ver` desatualizada (sessão revogada) ou conta apagada. Cabeçalho `WWW-Authenticate: Bearer` |
| 401 | `credenciais_invalidas` | E-mail ou senha do login não conferem (a frase não diz se o e-mail existe) |
| 403 | `senha_atual_incorreta` | `senha_atual` enviada não confere (`POST /auth/senha`, `PATCH` com troca de e-mail, `DELETE /usuarios/{id}`). Não é sessão inválida |
| 404 | `nao_encontrado` | Rota, recurso ausente ou de outra conta |
| 404 | `rota_nao_encontrada` | O Google não devolveu rota |
| 409 | `conflito` | Unicidade ou regra já gravada (e-mail repetido, segunda linha de preferência, ordem repetida, ponta de trajeto ocupada, data de dia incoerente) |
| 409 | `execucao_recusada` | Confirmação do assistente recusada, com `motivo` (seção 4.9) |
| 413 | `corpo_grande` | Corpo acima de 64 KiB |
| 422 | `dados_invalidos` | Corpo ou query fora do contrato; inclui `campos` |
| 422 | `coordenadas_ausentes` | Trecho sem coordenada (cálculo do dia) |
| 422 | `acao_indisponivel` | O cálculo do dia é recusado antes de qualquer chamada ao Google. Traz `motivo` e, quando há, `paradas_sem_localizacao` |
| 422 | `calculo_recusado` | O Google não devolveu um trecho para cada parada seguida |
| 422 | `limite_de_negocio` | Regra de volume do domínio |
| 429 | `limite_excedido` | Limite de uso ou cota diária; traz `Retry-After` quando há espera (login, troca de senha, assistente, geração, pesquisas e cálculos que usam o Google) |
| 429 | `mapas_limite` | Limite do próprio Google |
| 500 | `erro_interno` | Falha inesperada |
| 502 | `mapas_resposta` | Resposta inesperada do Google |
| 503 | `dependencia_indisponivel` | Banco indisponível |
| 503 | `integracao_indisponivel` | Chave ou modelo da OpenAI ausentes, antes da chamada. Falha já dentro da geração ou do turno volta no `201`, com a tentativa encerrada |
| 503 | `mapas_nao_configurado`, `mapas_recusado`, `mapas_indisponivel` | Chave, credencial ou serviço do Google |
| 504 | `mapas_prazo` | Prazo do Google esgotado |

Códigos que só o BFF produz (não vêm da API): `requisicao_recusada` (`403`, origem ou CSRF recusados), `comunicacao_indisponivel`, `resposta_invalida`, `tempo_esgotado` (`504`), `limite_de_pdf` (`429`), `pdf_node_nao_suportado` (`503`).

## 3. Fluxo do BFF: sessão, cookie, CSRF, 401

O navegador nunca chama a API e nunca vê o JWT. Ele chama rotas do próprio Next.js (`/api/*`, em `src/app/api/**`); o servidor lê o cookie, monta `Authorization: Bearer` e chama o FastAPI com `VIAGEN_API_URL` (variável só do servidor, sem `NEXT_PUBLIC_`). A chave `VIAGEN_JWT_SEGREDO` fica só no backend. O tema continua em `localStorage` (`viagen-preferencia-tema`) e o token nunca vai para lá.

**Cookies** (`src/funcoes/api/cookie-de-sessao.ts`, nomes em `src/constantes/api.constantes.ts`):

| Cookie | Papel | Atributos |
| --- | --- | --- |
| `viagen-sessao` | Guarda o `token_de_acesso` | `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age` = `expira_em` (padrão do token: `VIAGEN_JWT_MINUTOS`, 30 min, sem renovação). `Secure` **sempre em produção** (T14-42): não depende mais do `X-Forwarded-Proto` do proxy; só a variável do FE `VIAGEN_COOKIE_SEM_SECURE=1` o desliga (para um ambiente de produção sem HTTPS). Fora de produção (dev em `http://localhost`) nunca é `Secure` |
| `viagen-csrf` | Token de CSRF (double submit) | Legível pelo JavaScript (não `HttpOnly`), `SameSite=Lax`, `Path=/`, 7 dias, mesma regra de `Secure` |

**Sessão.**
1. `POST /api/login` chama `POST /auth/login` (sem token), grava `viagen-sessao` e um novo `viagen-csrf` e devolve ao navegador só o usuário (`id`, `nomeCompleto`, `enderecoEmail`, `urlImagemPerfil`), nunca o JWT.
2. Cada rota autenticada lê o cookie no servidor. Sem cookie: o BFF responde `401 nao_autenticado` sem chamar a API.
3. Há três formas de executar, em `src/funcoes/api/resposta-autenticada.ts`: `executarComUsuarioDaSessao` chama `GET /auth/me` antes (usada em toda escrita e nas leituras que precisam do usuário); `executarComSessao` não chama `/auth/me` (leituras de viagem, proposta, geração, conversa etc.: a API valida o token em toda requisição); `executarComIdDoUsuarioDoToken` usa o `sub` do token como id (leituras de `/usuarios/{id}/...`; não é autorização, a API só atende se o id for o do dono) e, sem `sub` legível, cai em `/auth/me`.
4. Onde há `GET /auth/me`: `GET /api/sessao` e o carregamento do usuário nos layouts das páginas privadas (`obterUsuarioDaSessao`, com `cache` do React por pedido), além do passo prévio de `executarComUsuarioDaSessao`.
5. Páginas privadas: `src/proxy.ts` só redireciona `/perfil`, `/planejar` e `/roteiros` (e subcaminhos) para `/login?proximo=...` quando o cookie não existe. A validade real é a resposta da API.

**CSRF.** Todo `POST`, `PATCH`, `PUT` e `DELETE` das rotas `/api/*` (inclusive `/api/login` e `/api/sair`) passa por `recusarSeRequisicaoInsegura`. Exige as duas coisas, senão `403 requisicao_recusada`:
1. Origem confiável: `Origin` (ou `Referer`) igual ao host do próprio Next.js (considera `X-Forwarded-Proto/Host`), ou, se `VIAGEN_ORIGENS_PERMITIDAS` estiver definida, só as origens dessa lista.
2. Cabeçalho `X-CSRF-Token` igual ao cookie `viagen-csrf` (comparação em tempo constante). `src/proxy.ts` emite o cookie nas páginas (não nas rotas `/api`) e entrega o mesmo valor às páginas num cabeçalho próprio.

`GET /api/sair` (navegação de saída por sessão inválida) usa a checagem `Sec-Fetch-Site` (`same-origin` ou `none`) e, sem ela, a de origem.

**401.** Qualquer resposta `401` da API (`nao_autenticado`) faz o BFF apagar `viagen-sessao` e devolver `401 nao_autenticado` ao navegador; a interface leva a `/login` (com `?proximo=` e aviso de sessão expirada, via `GET /api/sair`). `401 credenciais_invalidas` fica na tela de entrada e não mexe em cookie. `403 senha_atual_incorreta` não apaga cookie.

**Saída.** `POST /api/sair` chama `POST /auth/logout` em melhor esforço (prazo curto; `401` conta como sucesso; falha só gera log) e sempre apaga `viagen-sessao`, respondendo `204`. Como a API revoga por versão da conta, o logout derruba as sessões de todos os aparelhos. `GET /api/sair` não chama a API: apaga o cookie e redireciona (`303`) ao login. Falha do `POST` (rede, CSRF) cai no `GET`.

**Troca de senha.** `POST /api/perfil/senha` chama `POST /auth/senha`; a API devolve um token novo e o BFF regrava `viagen-sessao` (as outras sessões caem). **Exclusão da conta.** `DELETE /api/perfil` chama `DELETE /usuarios/{id}` com `senha_atual`; `204` apaga `viagen-sessao` e `viagen-csrf`.

**Prazos.** O BFF desiste antes do navegador: pedidos comuns 25 s (navegador 30 s), cálculo de mapas 105 s (120 s), assistente 285 s (300 s), geração de roteiro 290 s (nginx 295 s, navegador 305 s). O teto do `POST .../geracoes/roteiro` no BackEnd é de 280 s e precisa ficar abaixo do corte de 300 s do `fetch` do Node. Se `VIAGEN_OPENAI_TIMEOUT` ou `GOOGLE_MAPS_TIMEOUT` subirem, os prazos do FE sobem junto (detalhes em `src/constantes/prazos.constantes.ts`).

**Cliente HTTP do BFF** (`src/funcoes/api/cliente.ts`): envia `Accept` e `Authorization`; repassa o IP do navegador no cabeçalho `X-Viagen-IP-Cliente` (para o limitador de login do backend não tratar todos como o mesmo IP); `204` vira vazio; `200` com `null` permanece nulo; erro vira objeto com `codigo`, `mensagem`, `campos`, `motivo` e `Retry-After`.

## 4. Rotas por domínio

### 4.1 Conta, sessão e dados da conta

| Rota | Semântica e erros |
| --- | --- |
| `POST /auth/registrar` e `POST /usuarios` | Mesmo serviço. `201` com o usuário, sem token; a pessoa entra em seguida por `/auth/login`. Senha com no mínimo 8 caracteres e política do cadastro (senha comum ou igual ao e-mail/nome: `422`). E-mail repetido: `409 conflito`. Limite de uso: `429`. Termos: `aceitou_termos: true` e `versao_dos_termos` (a versão exibida; diferente da vigente: `422` com o campo; ausente grava a vigente). `data_aceite_termos` é o campo antigo: vale como aceite na transição e o valor é ignorado. A hora do aceite é sempre a do servidor. O FE usa só `/auth/registrar` |
| `POST /auth/login` | `200` com `token_de_acesso` (JWT HS256), `tipo_do_token` (`Bearer`), `expira_em` (segundos) e `usuario`. Token leva `sub`, `iat`, `exp`, `ver`, `iss`, `aud`, `jti`; não leva e-mail nem senha. Cinco falhas do mesmo e-mail e IP em 15 minutos: `429` com `Retry-After`. Credencial errada: `401 credenciais_invalidas` |
| `GET /auth/me` | `200` com a conta do token. `401` encerra a sessão no FE |
| `POST /auth/logout` | `204`. Sobe `versao_do_token`: todas as sessões da conta caem. Não existe "sair só neste aparelho". `401` se o token já era inválido |
| `POST /auth/senha` | `{senha_atual, senha_nova}`. `200` com `AcessoSaida` (token novo; a sessão atual continua, as outras caem). `403 senha_atual_incorreta`, `422` (senha nova fraca, comum ou igual à atual), `429` |
| `GET /usuarios/{id}` | `200`. O UUID precisa ser o do token; outro UUID: `404` sem ler a outra conta |
| `PATCH /usuarios/{id}` | Parcial; nulo recusado em nome e e-mail. Trocar o e-mail exige `senha_atual` (`422` se falta, `403 senha_atual_incorreta` se errada, `409` só depois da senha). Trocar o e-mail **derruba as outras sessões** (T14-38) e a resposta (`UsuarioAtualizado`) traz `token_de_acesso`, `tipo_do_token` e `expira_em` da sessão atual: o BFF deve gravar o token novo no cookie `viagen-sessao`, senão a próxima chamada dá `401`; sem troca de e-mail os três campos vêm nulos. Foto: a API só guarda `caminho_da_foto`; não há upload |
| `DELETE /usuarios/{id}` | Corpo `{senha_atual}`. `204`; exclusão física em cascata (o catálogo `lugares`, compartilhado, permanece). `422` sem corpo, `403`, `429`, `404` para id alheio (sem conferir senha). Depois dele o token deixa de valer |

Não há recuperação de senha, renovação de token, login social nem listagem de contas.

### 4.2 Preferências, notificações e configuração

Prefixo `/usuarios/{id}/preferencias`, `/notificacoes` e `/configuracao`. Cada conta tem zero ou uma linha de cada, e o cadastro da conta não as cria. O id do dono é a chave e não entra no corpo (campo extra: `422`). Conta ausente ou de outra pessoa: `404`.

| Operação | Resultado |
| --- | --- |
| `GET` | Preferência e configuração: `200` com o objeto ou `null`. Notificação: `200` com lista (a linha ou vazia), sem paginar |
| `POST` | `201`; a primeira gravação. A segunda responde `409` |
| `PATCH` | `200`, parcial. Linha ausente: `404` (não cria) |
| `DELETE` | `204`; apaga só a linha, a conta permanece. Linha ausente: `404` |

Fluxo do FE ao salvar: `GET`; se `null`, `POST` (e, se der `409` por corrida, `PATCH`); se existe, `PATCH` (e, se der `404`, `POST`). O FE não usa `DELETE`.

Regras de conteúdo:
- Preferência: `estilo_de_viagem` e `tipo_de_acomodacao` aceitam o código ou o rótulo da tela (`Econômico` ou `economico`) e devolvem o código; fora da lista: `422`. Nulo ou vazio apaga o texto.
- Notificação: interruptores `avisa_roteiro` (padrão ligado), `avisa_viagem` (ligado) e `avisa_novidades` (desligado). Nulo recusado. A API só guarda as escolhas; não envia e-mail nem aviso ao aparelho.
- Configuração: `idioma` aceita só `pt-BR`; `aparencia_da_tela` aceita `claro`, `escuro` e `sistema` (rótulos `Claro` etc. viram o código); `tamanho_da_fonte` aceita `pequeno`, `padrao`, `grande` e `muito_grande`. No `POST`, o omitido fica `pt-BR`, `sistema` e `padrao`. O `PATCH` exige `idioma` e `aparencia_da_tela` juntos (um só: `422 campo obrigatório`) e substitui o par; `tamanho_da_fonte` é opcional no `PATCH` (ausente conserva; nulo ou valor fora da lista: `422`). A aparência da conta e o tema do `localStorage` podem divergir; o FE decide a ordem.

### 4.3 Viagens

| Rota | Semântica e erros |
| --- | --- |
| `POST /usuarios/{id}/viagens` | `201`. Não cria destino, proposta, geração nem conversa. Lugar de partida informado e ausente: `404`. Moeda `BRL`. `faixa_de_orcamento` aceita o código ou o rótulo; valor fora do contrato: `422` |
| `GET /usuarios/{id}/viagens` | Página (`limite`, `deslocamento`), da mais recente para a mais antiga (`data_criacao` decrescente). Conta sem viagem: `[]`. A viagem não embute destinos, país nem dias: o cartão de "Meus roteiros" lê `GET .../destinos` de cada viagem |
| `GET /viagens/{id}` | `200`; inclui `aeroporto_de_chegada` e `aeroporto_de_saida` (só leitura: o aeroporto só entra pelo assistente) |
| `PATCH /viagens/{id}` | Parcial. A moeda omitida permanece. Lugar de partida ausente: `404` |
| `DELETE /viagens/{id}` | `204`; apaga a viagem e o que depende dela |

Orçamento: faixas gravadas `nao_definido`, `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000` e `personalizado`; os códigos antigos `ate_3000`, `de_3000_a_5000`, `de_5000_a_8000`, `de_8000_a_12000` e `acima_12000` ainda são aceitos e devolvidos em registros antigos. Em `personalizado`, `orcamento_por_pessoa` é obrigatório e vai como texto decimal em reais com ponto e duas casas (`"1500.50"`, nunca centavos inteiros nem número JSON); nas faixas predefinidas, é nulo. O valor é por pessoa (não multiplicar por viajantes). Zero, negativo e texto inválido: `422`. Na leitura, aceitar texto ou `null`.

`quantidade_de_dias` é a duração da viagem. O FE a envia como a soma das permanências informadas nos destinos; na geração, uma soma de permanências que não fecha a duração volta `bloqueada` com `permanencia_incoerente`.

Obsoleto desde a Tarefa 9: `meio_de_locomocao` e `evitar_pedagios` são aceitos no `POST` e no `PATCH` com qualquer valor, mas **ignorados** (não gravados, não validados, não devolvidos). `ViagemSaida` não os traz. O deslocamento é sempre de carro (inclusive o assistente). O FE não os envia nem exibe e aceita registros antigos sem eles. As colunas seguem no banco sem uso.

### 4.4 Destinos

Prefixo `/viagens/{id}/destinos`. Viagem de outra conta: `404`.

| Rota | Semântica e erros |
| --- | --- |
| `POST` | `201`. Um destino por requisição. Só `nome_destino` é obrigatório. Opcionais: `pais`, `sigla_do_pais` (existir no catálogo ISO local; gravada em maiúsculas), `cidade`, `id_google_cidade`, `quantidade_de_dias` (maior que zero; é a permanência neste destino, não a duração da viagem), `pontos` e `id_lugar`. A posição (`ordem_do_destino`) é a maior já gravada mais um, atribuída pelo servidor. `id_lugar` precisa ser um lugar interno existente (`404` se não): Place ID do Google não vai ali nem cria linha em `lugares`. Place ID repetido em `pontos`, UUID no lugar de Place ID, sigla desconhecida e dias não positivos: `422` |
| `GET` | Página por `ordem_do_destino`. Devolve os mesmos campos e `pontos`; destino antigo volta com os campos novos nulos e `pontos` vazio |
| `GET`, `PATCH`, `DELETE .../{destino}` | `PATCH` parcial: `null` em lugar, país, cidade, sigla, Place ID ou dias apaga; `null` no nome é recusado; `pontos` ausente conserva, lista substitui o conjunto, `[]` remove todos, `null` dá `422`. `DELETE` renumera os restantes a partir de 1 e apaga os `pontos` do destino |
| `PUT .../ordem` | Corpo `{"ids": [uuid, ...]}`; `200` com a lista na nova ordem. Lista incompleta ou repetida: `409`; id de outra viagem: `404` |

Cada ponto escolhido em `pontos` leva `nome`, `id_google` e, se a sugestão os trouxe, `texto`, `local`, `cidade` e `pais`.

Não há transação entre a viagem e seus destinos. O FE cria a viagem e depois um `POST` por destino, em ordem; se um destino falha, a viagem fica e a nova tentativa reenvia só os destinos pendentes (o que falhou entra no fim da ordem; o FE não chama `PUT .../ordem`).

### 4.5 Propostas

Prefixo `/viagens/{id}/propostas`. Cada viagem tem zero ou mais versões numeradas a partir de 1; o cadastro grava `atual` falso, status `rascunho` por padrão e não apaga as anteriores.

| Rota | Semântica e erros |
| --- | --- |
| `POST` | `201`. Cliente não envia viagem, número nem marca de atual |
| `GET` | Página por `numero_da_proposta` |
| `GET .../atual` | `200` com a versão marcada ou `null`. Trecho fixo, declarado antes de `/{proposta}` |
| `GET .../{proposta}` e `.../{proposta}/detalhe` | `PropostaSaida` ou `PropostaDetalhe` (a versão e seus dias gravados). Versão de outra viagem: `404` |
| `PATCH .../{proposta}` | Parcial. Levar a versão atual a `rascunho` ou `bloqueado`: `409` |
| `PUT .../{proposta}/atual` | Marca a versão como atual e desmarca a anterior na mesma transação. Só status `aprovado` ou `aprovado_com_ressalvas`: senão `409` |
| `DELETE .../{proposta}` | `204` |
| `GET .../{proposta}/roteiro-completo` | `RoteiroCompleto` numa resposta, para o PDF: viagem resumida (sem `id_do_usuario`), destinos, dias e paradas ordenados com o `lugar` embutido (`id_google` é o place_id, não o id interno) e o trajeto gravado de saída (`deslocamento`). **Só lê o banco**: sem Google, sem cota, sem gravação. Inclui hospedagem e aeroportos (seção 4.7). A posse é a das demais rotas |
| `GET .../{proposta}/avisos` e `.../avisos/{aviso}` | Só leitura: avisos da validação do servidor. Não há `POST`, `PATCH` nem `DELETE` |

Status aceitos: `rascunho`, `aprovado`, `aprovado_com_ressalvas`, `bloqueado`. A proposta gerada pela IA nasce `rascunho` e `atual` falso: a tela a mostra pelo id devolvido na geração, não por `.../atual`.

### 4.6 Dias e paradas

Dias: `/viagens/{id}/propostas/{proposta}/dias`. Paradas: `.../dias/{dia}/paradas`. A posse percorre viagem, proposta e dia (e parada) antes de ler.

- Dia: `POST` `201`, `GET` página por `numero_do_dia`, `GET/PATCH/DELETE .../{dia}`. A data precisa ser `data_de_inicio da viagem + numero_do_dia - 1`: divergência no `POST` ou no `PATCH` responde `409`. Número ou data repetidos na proposta: `409`. A sequência pode ter lacuna. Excluir um dia não renumera os outros. `/detalhe` da proposta e `/dias` são caminhos diferentes.
- Parada: `POST` `201`, `GET` página por `ordem_no_dia`, `GET/PATCH/DELETE .../{parada}`. Não há rota de reordenação: a ordem vai em `ordem_no_dia` (maior que zero); ordem repetida no dia: `409`; excluir não renumera. `id_lugar` opcional (lugar existente, senão `404`). `horario_de_visita` aceita `ainda_nao_verificado` (padrão), `horario_desconhecido`, `dentro_do_horario` e `fora_do_horario`. Início posterior ao fim é aceito pela rota (a geração e o assistente validam por conta própria). Excluir uma parada apaga os trajetos ligados a ela.

**Conteúdo da atividade** (opcionais; nulos em paradas antigas): `tipo_da_parada` (`atracao`, `restaurante`, `hospedagem`, `deslocamento`, `chegada`, `livre` ou `null`), `atividade_principal` (200 caracteres), `descricao` (2000), `destaques` (até 8 itens de até 200 caracteres; a IA gera até 4), `dicas` (até 6 itens de até 300; a IA gera até 3). No `PATCH`, ausente conserva e `null` apaga. `PATCH` que muda `nome_da_parada` ou `id_lugar` limpa `atividade_principal`, `descricao`, `destaques`, `dicas` e `comentario` que não vierem no mesmo pedido (descreviam o local anterior); mudar só horário, ordem ou comentário não limpa nada; `tipo_da_parada` fica.

Regras de exibição:
- Parada antiga (os cinco campos nulos): card com nome e `comentario`.
- `tipo_da_parada` em `atracao`, `restaurante` ou `hospedagem` com `id_lugar` nulo: selo "Local não confirmado", sem marcador e fora da rota do Google Maps.
- `chegada`, `deslocamento` e `livre` nunca guardam `id_lugar` e nunca têm marcador falso.
- `comentario` das paradas geradas começa com "Estimativa de planejamento".

### 4.7 Trajetos e deslocamento

Rotas sob `.../dias/{dia}`. Deslocamento é sempre de carro: `transporte`, `evitar_pedagios` e `partida` no corpo de `.../trajetos/calculo` são aceitos e ignorados. O corpo de `calculo` pode ir vazio.

| Rota | Semântica e erros |
| --- | --- |
| `POST .../trajetos` | Cadastro manual de trajeto entre duas paradas seguidas do mesmo dia (`ordem_no_dia` da chegada = da saída + 1; pontas iguais, fora de ordem ou já ligadas: `409`). Distância e tempo, quando vêm, são não negativos e já calculados. `servico` omitido vira `rotas_do_google`. O servidor não mede nada nesta rota. Não usado pelo FE |
| `POST .../trajetos/calculo` | Mede o dia inteiro numa chamada por cadeia contínua e **substitui os trajetos do dia**. Um segundo cálculo do mesmo dia enquanto o primeiro mede responde `409 conflito` na hora, sem gastar chamadas ao Google (T14-73): o FE deve desabilitar o botão durante o cálculo. Se o dia **mudou durante o Google** (parada reordenada, excluída ou com outro lugar), responde `409 execucao_recusada` com `motivo: "roteiro_mudou"` e **não grava nada** (E5-R3): o FE deve mostrar "o roteiro mudou, calcule de novo" e recalcular. Usa cota do Google. Antes de qualquer chamada, a regra de disponibilidade pode recusar com `422 acao_indisponivel` (`motivo`, `paradas_sem_localizacao`). Parada que exige estabelecimento e ainda não foi identificada conta como localizável e é identificada no clique; a que já falhou bloqueia. `chegada`, `livre` e `deslocamento` são transparentes. Cadeias de até 25 pontos intermediários por chamada (Routes API); com hospedagem ou aeroporto acima disso o dia é medido sem os trechos extras e `avisos` explica. Pares localizados voltam mesmo quando outro trecho do dia não tem local |
| `GET .../trajetos/{trajeto}`, `PATCH`, `DELETE` | Trajeto de outro dia: `404`. `PATCH` parcial: ponta omitida permanece e as duas são conferidas de novo no mesmo dia (ponta ocupada: `409`) |
| `GET .../paradas/{parada}/trajeto-de-saida` e `.../trajeto-de-chegada` | Lista de no máximo um trajeto (vazia se não há). O FE usa só `trajeto-de-saida`, uma chamada por parada |
| `GET .../dias/{dia}/acoes-de-deslocamento` e `GET .../propostas/{proposta}/acoes-de-deslocamento` | Só leitura, sem Google. `DisponibilidadeDoDia`: `pode_calcular`, `parcial` (só vale com `pode_calcular`), `codigo_calcular`, `motivo` (sempre preenchido quando o cálculo está indisponível), `trechos_possiveis`, `paradas_a_identificar`, `paradas_sem_localizacao`, `trechos_extras_previstos` (`ida`, `retorno`). A da proposta devolve um por dia. É a mesma regra que valida o `POST .../trajetos/calculo` |

Removido na Tarefa 12 (etapa 3): `POST .../dias/{dia}/otimizacao` ("Propor ordem do dia") responde `404`. `DisponibilidadeDoDia` perdeu `pode_propor`, `codigo_propor` e `segmentos_otimizaveis`; o cliente não deve exigi-los (tratar ausente como inexistente). Mantidos: `POST .../trajetos/calculo`, `avaliar_dia`, a consulta `propor_ordem` do assistente (só leitura) e `app/mapas/ordem.py` e `app/mapas/matriz.py`.

**Hospedagem e aeroportos** (aditivo; cliente antigo ignora os campos):
- `GET .../roteiro-completo`: `viagem.aeroporto_de_chegada` e `aeroporto_de_saida` (`lugar`, `hora`, `antecedencia_*`), `hospedagens[]` (Tarefa 16: **uma entrada por hotel em período contíguo**, chave = lugar, sem lugar o nome normalizado; `parada` é a 1ª ocorrência e o campo aditivo `dias: number[]` lista os dias em que o hotel vale), `paradas[].origem_da_hospedagem` (`sugerida` ou `informada`, só em hospedagem; nulo no banco vale `sugerida`) e, por dia, `hospedagem_do_dia`, `origem_do_dia`, `destino_do_dia`, `inicio_do_dia_motivo`, `fim_do_dia_motivo`, `trecho_de_ida`, `trecho_de_retorno` (sem polilinha: ela não é gravada). Os avisos do dia incluem "Os horários de algumas atividades deste dia se sobrepõem." quando o fim de uma atividade passa do início da seguinte (aviso neutro, sem botão).
- `POST .../trajetos/calculo` (`CalculoDoDia`): `origem_do_dia`, `destino_do_dia`, motivos, `trecho_de_ida`, `trecho_de_retorno` (com `polilinha`) e `avisos`. A hospedagem entra na mesma chamada de rota de cada cadeia. **Regra D2 (Tarefa 16, substitui a R2 da Tarefa 12; exceção P11 no item seguinte):** o hotel é a origem E o destino da rota de TODOS os dias, inclusive o dia 1 e o último (dia da troca: sai do hotel antigo e termina no novo; último dia: hotel da véspera). Aeroporto, check-in e check-out não são pontas da rota diária. A parada `tipo_da_parada=hospedagem` nunca é waypoint intermediário (nem no cálculo nem em links). Hotel sem coordenada, ou a mais de 100 km das atividades do dia, não vira ponta (o dia usa a 1ª/última atividade, com aviso); motivos novos/usados: `sai_da_hospedagem`, `retorna_a_hospedagem` (sai e volta ao MESMO hotel), `termina_na_hospedagem` (dia da troca de hotel, ou sem hotel de saída: termina no hotel novo), `comeca_na_primeira_atividade`, `termina_na_ultima_atividade_sem_hospedagem`.
- **P11 (Tarefa 16, rodada 3): último dia com aeroporto de saída.** Se a viagem tem `aeroporto_de_saida` com local confirmado, no ÚLTIMO dia: `origem_do_dia` = hotel da véspera (`tipo: "hospedagem"`, `inicio_do_dia_motivo: "sai_da_hospedagem"`), `destino_do_dia` = o aeroporto (`PontoDoDia{tipo: "aeroporto_de_saida", nome, endereco, latitude, longitude, id_google, id_da_parada: null, numero_do_dia_da_parada: null}`), `fim_do_dia_motivo: "termina_no_aeroporto"`, `trecho_de_ida` = hotel → 1ª atividade (`origem.tipo: "hospedagem"`), `trecho_de_retorno` = última atividade → aeroporto (`destino.tipo: "aeroporto_de_saida"`; gravado em `trechos_da_hospedagem` com `tipo_do_ponto='aeroporto_de_saida'`, sem migration). `hospedagem_do_dia` do último dia = o hotel que a rota usa (o da véspera), nunca o hotel novo que só aparece no último dia. Sem aeroporto (ou sem local confirmado, com aviso "O aeroporto de saída não tem local confirmado; o último dia termina no hotel."), vale a D2: hotel da véspera nas duas pontas. Dia 1, dias do meio e dia de troca não mudam; o aeroporto de CHEGADA continua não sendo ponta. Link do Maps do último dia: origem = hotel da véspera, waypoints = atividades, destino = aeroporto (use `id_google`/coordenadas de `destino_do_dia`). Check-out/check-in: o modelo não tem esses campos; a hora opcional da parada de hotel não reordena a rota.
- `POST .../conversa/.../turno` (Tarefa 16, aditivo): além dos campos atuais, `fontes: [{titulo, url}]` (≤ 3, `https`, só quando houve pesquisa na web) e `consultado_em` (AAAA-MM-DD, do servidor). Vazios/nulos sem pesquisa; **desde a Tarefa 17 são gravados** na fala (`mensagens.fontes`) e voltam em `GET …/mensagens` (`fontes`, `fontes_consultadas_em`). Cada fonte tem `origem`: `web` (pesquisa na web) ou `google_maps` (site que o Google Maps informou para o lugar; rotular "Site informado pelo Google Maps", nunca "site oficial"). Link só vem do servidor: URL ou domínio escrito pelo modelo é removido do texto. `informacoes_ausentes` traz só frases do servidor (ex.: "Valor atual não confirmado.") mais perguntas do modelo que passam pela checagem; o cliente deve exibi-las como "Não confirmado:", nunca como afirmação. A busca web está desligada por padrão (`docs/ai/14-busca-web-do-assistente.md`). Mensagem curta como "sim"/"pode"/"procure", sem cartão aguardando, agora é conversa (vai ao modelo com o histórico); com cartão aguardando a resposta continua mandando usar o botão.
- Migration `db/migracoes/2026-11-23-hospedagem-aeroportos-trechos.sql`.

### 4.8 Pesquisa de países, cidades, pontos turísticos e lugares

Todas exigem token e respondem `200`. Nenhuma das três primeiras grava. Falha do Google usa os códigos `mapas_*` da seção 2.

| Rota | Corpo e resposta |
| --- | --- |
| `POST /paises/pesquisa` | `{"termo"}`. Lista de até 10 `{nome, sigla}` da lista local ISO 3166-1 alpha-2, em português. Termo vazio: `422`. Sem Google |
| `POST /cidades/pesquisa` | `{"termo", "sigla_do_pais"}`. Lista de `{nome, id_google, texto}` por `places:autocomplete` restrito a `(cities)` e ao país. Sigla fora da lista ISO: `422`, sem chamar o Google. Sem resultado: `[]` |
| `POST /pontos-turisticos/pesquisa` | `{"termo", "sigla_do_pais", "cidade", "id_google_cidade"}`, todos obrigatórios. Lista de 0 a 5 itens `{nome, id_google, texto?, local?, cidade?, pais?}` dentro do retângulo da cidade e do país, em `pt-BR`, tipos `tourist_attraction`, `museum`, `park`, `historical_landmark` e `point_of_interest`. `422` (sem chamar o Google) para termo vazio, de 1 caractere, só pontuação ou acima de 120, sigla desconhecida, cidade vazia ou Place ID com barra ou espaço. Place ID da cidade desconhecido no Google: `404 nao_encontrado`. O `id_google` da sugestão é Place ID, não `lugares.id` |

Uso no formulário: o país escolhido guarda `sigla`; a cidade escolhida guarda `nome` e `id_google`; a cada pausa na digitação do ponto turístico (debounce de cerca de 300 ms, só com 2 ou mais caracteres) a tela envia termo, país e cidade. Escolher uma sugestão guarda o objeto no estado da tela e **não** grava nada. No `POST .../destinos`, país, sigla, cidade, `id_google_cidade` e `pontos` vão como campos do destino.

**Catálogo de lugares.** `POST /lugares/pesquisa`, `POST /lugares/selecao` e `POST .../trajetos/trecho` foram **aposentadas** (pós-entrega da Tarefa 14, decisão da responsável): sem tela e sem consumidor; hoje respondem `404`/`405`. Fica só a leitura abaixo. O frontend removeu o seu lado na mesma mudança.

| Rota | Semântica |
| --- | --- |
| `GET /lugares/{id}` | `LugarSaida`. O catálogo é compartilhado e sem dono: o token autentica, não filtra |

Não há `POST` de cadastro, lista, `PATCH` nem `DELETE` em `/lugares` (AUD-01): uma rota de escrita deixaria qualquer conta envenenar o catálogo que os roteiros de outras contas reutilizam. O catálogo é gravado só pelo servidor (identificação de paradas e execução de confirmações). Não confundir `id_google` (Place ID) com `lugares.id` (UUID interno). O FE só usa `GET /lugares/{id}` ao montar o país de um destino e o lugar de uma parada (404 e 502 são tolerados ali).

### 4.9 Geração do roteiro

`POST /viagens/{id}/geracoes/roteiro`, sem corpo, `201` com `GeracaoDeRoteiroSaida`. Consome cota diária de geração (`limite_excedido`). `GET /viagens/{id}/geracoes` (página por `data_pedido` decrescente) e `GET .../geracoes/{geracao}` são só leitura. Não há `POST` genérico de geração, nem `PATCH` ou `DELETE`. `GET .../geracoes/{geracao}/chamadas-ia` e `.../{chamada}` (metadados de cada chamada à IA, só leitura; sem prompt nem resposta) não têm consumidor no frontend.

Durante a identificação dos lugares (até cerca de 60 s) o rascunho **já está confirmado no banco**: `GET .../propostas` o mostra como `rascunho`, `atual = false`, sem lugares, e a geração segue `em_andamento` (T14-06, entrega 2). Não abrir nem editar um rascunho de geração em andamento. Se a pessoa **excluir** o rascunho nesse intervalo, o POST responde `201` com `geracao.status_geracao = falhou`, `codigo_erro = rascunho_removido`, `proposta = null`. Se ela **editar** o rascunho durante a geração, a 2ª rodada de locais e a reordenação final não gravam nada: `rascunho_editado_durante_a_geracao = true`, um aviso em `avisos` (só nesta resposta) e `dias` mostra o que a geração fez, não a edição, então o FE recarrega o roteiro da proposta (T14-74).

Ordem:
1. `POST /usuarios/{id}/viagens` grava o questionário.
2. `POST /viagens/{id}/destinos`, um por destino, com país, cidade, permanência, Place ID da cidade e pontos.
3. `POST .../geracoes/roteiro` logo depois. A geração lê o que está no banco e não recebe o formulário. Sem destino: `bloqueada` com `contexto_insuficiente`, sem chamar o modelo.

Resposta `201`, por `geracao.status_geracao`:
- `concluida`: inclui `proposta` (rascunho, `atual` falso) e `dias`, e a lista `avisos`.
- `falhou` ou `bloqueada`: traz `codigo_erro` e não publica proposta. Novo `POST` é nova tentativa.
- `em_andamento`: já existe uma tentativa dentro da janela de geração em curso (480 s por padrão). O `201` devolve essa tentativa, sem nova chamada, sem proposta nova e **sem gastar cota**. Não disparar outro `POST`; consultar `GET .../geracoes/{id_da_geracao}` ou a lista.
- Tentativa aberta além da janela vira `falhou` com `tentativa_interrompida`, na próxima `POST` e também na leitura (`GET` lista e por id, para a geração `planejamento_inicial`, sem gravar; `data_fim` pode vir nulo). O FE trata como falha e oferece "Gerar". Se uma geração muito lenta terminar depois disso, ela grava `concluida` mesmo assim.
- `POST` é síncrono, com teto de 280 s (1ª chamada à OpenAI até 180 s; associação ao Google até 60 s; a 2ª tentativa só começa se couber no orçamento de 250 s; mais 30 s de margem).

O que a geração faz (`app/ia/`):
1. A OpenAI devolve cada parada com tipo, atividade principal, descrição, destaques e dicas. Almoço e jantar são `restaurante` com estabelecimento concreto; o 1º dia de cada cidade traz uma `hospedagem` concreta.
2. Verificador de texto: trecho com preço, telefone, CEP, nota, site, horário ou dia de funcionamento afirmado, ano/data e preço sem número ("gratuito", "barato") é omitido (com aviso); o excesso de tamanho é encurtado. Frase com negação ("horários não verificados") passa.
3. Cada atividade `atracao`, `restaurante` ou `hospedagem` é conferida no Google Places: o lugar só é associado se o nome e a cidade combinam, o resultado é único e o Google o classifica no tipo pedido. Nada é associado por proximidade nem só porque o nome contém o da cidade.
4. Uma única nova tentativa (atividades não confirmadas, no máximo 8) volta à OpenAI. Se não for confirmada, a atividade fica sem lugar ("Local não confirmado"). Falha ou cota do Google não são engolidas: `avisos` traz "O limite de consultas ao mapa foi atingido…" ou "O mapa não respondeu a todas as consultas…" e "N atividade(s) ficaram sem local confirmado…"; nesses casos não há segunda chamada. A 2ª chamada é registrada como `corrigir_roteiro`.
5. Saneamento por parada: parada com cidade fora das cidades do destino, horário ausente ou sobreposto, comentário sem "Estimativa de planejamento" (corrigido) ou sem tipo é retirada (ou corrigida) em vez de derrubar a geração; aviso do sistema "N atividade(s) sugeridas pela IA foram retiradas…". A ordem de cada dia é renumerada de 1 a n pelo horário. Ponto turístico escolhido que saia vira aviso `ponto_nao_incluido`. Continuam bloqueando: mais de 1/3 das paradas com defeito, dia sem paradas ou com menos de 2 na resposta do modelo, destino sem parada, ponto escolhido omitido sem aviso.
6. `avisos`: os do sistema vêm antes dos do modelo (para não serem cortados pelo limite de exibição do FE). Os do modelo passam por filtro (termos internos, descrição de processo, fragmentos soltos).

### 4.10 Assistente, conversa e confirmações

**Conversa e mensagens (leitura).**
- `POST /viagens/{id}/conversa` (sem corpo, `201`; segunda conversa: `409`), `GET` (`200` com a conversa ou `null`), `GET .../conversa/{conversa}` e `DELETE` (`204`; apaga as mensagens). Há no máximo uma conversa por viagem. O FE só usa o `GET`: a conversa nasce no primeiro turno.
- `GET .../conversa/{conversa}/mensagens` (página por `data_envio` e `ordem_da_mensagem`; o FE lê todas as páginas) e `.../{mensagem}`: só leitura. Quem grava as falas é o servidor, no turno. Não há `POST`, `PATCH` nem `DELETE` de mensagem.

**Turno.** `POST /viagens/{id}/assistente` (`201`, `TurnoDoAssistenteSaida`; consome cota do assistente e, quando mede, do Google). Corpo com **exatamente um** de:
- `texto` (1 a 4000 caracteres); ou
- `acao`: `{"tipo": "incluir_lugar", "id_da_lista", "numero", "numero_do_dia"}` (clique em "incluir" de um lugar da lista exibida; `id_da_lista` vem do turno que mostrou a lista; `numero` é o `LugarRecomendado.numero` exibido) ou `{"tipo": "escolher_opcao", "id_da_pergunta", "indice", "rotulo"}` (clique em `plano.opcoes[indice]`; `rotulo` tem de ser igual à opção).
Os dois juntos, nenhum ou campo extra: `422`. Viagem de outra conta: `404`. Cria a conversa se não existir. Prazo total do turno de cerca de 90 s mais as buscas no mapa e a rodada final. Passado esse prazo sem plano, a geração fica `falhou` (`prazo_esgotado`) e a fala é honesta ("Demorei mais do que o esperado… Nenhuma alteração foi feita…").

Resposta: `conversa`, `mensagem_do_usuario`, `mensagem_do_assistente`, `geracao`, `chamada` (só `id`, `resultado`, `codigo_erro`), `sugestoes`, `informacoes_ausentes`, `avisos`, `plano`, `intencao`, `lugares`, `id_da_lista`, `acao_registrada`.
- `intencao`: `pergunta`, `recomendacao`, `alteracao`, `informacao_nova` ou `esclarecimento` (o servidor corrige quando o fato contradiz; nula no modo `legado`).
- `lugares`: lista de `LugarRecomendado` (`numero`, `nome`, `endereco`, `categoria`, `avaliacao`, `quantidade_de_avaliacoes`, `faixa_de_preco`, `horarios`, `motivo`), só dados do Google; campo não trazido vem nulo ou vazio; `horarios` só se a pessoa pediu. **Sem `place_id`**. `numero` é a posição vista pela pessoa ("a opção 2") e pode não começar em 1 ao reexibir uma opção. No máximo 4 lugares. A fala traz a lista também em texto.
- Turno de ação: `mensagem_do_usuario` vem `null`, `geracao.id_mensagem` é `null` e o histórico só ganha a fala do assistente. A tela mostra o chip `acao_registrada.rotulo`, que só existe na sessão. Ação obsoleta (lista ou pergunta trocada, respondida, vencida em 30 min ou de outro processo): `201` com fala fixa e `classificacao: "esclarecimento"`, sem chamar o modelo. Lista e pergunta vivem na memória do processo (um worker); com vários workers a ação pode cair em outro e responder "obsoleta".
- **OpenAI fora ou ausente (T14-50).** O BE **não guarda a fala da pessoa**: o `201` de falha vem com `fala_descartada = true`, `mensagem_do_usuario = null` e `geracao` `falhou`/`bloqueada`; sem chave ou modelo é `503 integracao_indisponivel`, também sem fala gravada. O "Tentar de novo" **reenvia o mesmo `texto`** (nada se duplica). No `prazo_esgotado` o texto honesto vem em `avisos[0]` e nenhuma mensagem é gravada. `falha_de_gravacao`, `erro_interno` e `viagem_fora_dos_limites` não descartam a fala.
- Reenviar o mesmo texto quando o turno anterior falhou (a última fala é da pessoa, sem resposta) reaproveita a fala: `mensagem_do_usuario.id` é o da primeira tentativa.
- Prosa sem cartão: até 600 caracteres, 6 linhas e 4 itens. `sugestoes` vem sempre vazia no modo com ferramentas.

**Modo e limites.** `VIAGEN_ASSISTENTE_MODO` (`ferramentas`, padrão; `legado` só como chave de retorno). O modelo pede ferramentas (pesquisar lugares, ver detalhes, propor alteração) e o backend valida: até 4 chamadas ao modelo, 6 ferramentas e 2 pesquisas no mapa por turno. A pesquisa usa a cidade citada, depois a cidade do dia pedido, depois o primeiro destino; com coordenadas no dia, usa o centro do dia e um raio de 2 a 15 km; busca por proximidade que falha é repetida pela cidade. Só mede deslocamento de carro ("O ViaGen só calcula deslocamento de carro."). O `place_id` fica no servidor (memória, 30 minutos, por conta e viagem) e não vai ao cliente nem à OpenAI.

**Honestidade da resposta.**
- Estabelecimento só vem do mapa: o texto do modelo só é publicado se todo estabelecimento nomeado constar do roteiro, do contexto ou de uma pesquisa desta conversa; senão a fala vira resposta genérica e `avisos` traz "Nomes de estabelecimentos não conferidos no mapa foram retirados desta resposta." A checagem é conservadora e pode barrar um nome legítimo.
- Nunca "feito" sem cartão: fala que afirma ter adicionado, preparado ou alterado, sem `plano.pode_executar`, é trocada por "Ainda não alterei o seu roteiro…" e `avisos` traz "Nenhuma alteração foi preparada ou aplicada neste turno." Com recomendação: "Estas opções vieram da pesquisa no mapa. Nada foi incluído no seu roteiro ainda."
- "sim", "confirmo" e "pode aplicar" digitados nunca executam nem criam cartão; a confirmação é só o botão. Com pendente válida a fala é "Para aplicar, use o botão Confirmar alterações no cartão. Para desistir, use Cancelar." (`plano.codigo` `confirmacao_pendente`); sem pendente, "Não há nenhuma alteração aguardando confirmação." (`confirmacao_insuficiente`).
- `sugestoes`: o backend remove as que peçam ou ofereçam confirmar ou aplicar. Em turno de alteração saem também as com "propor" e as que recomeçam a mesma operação. `avisos` e `informacoes_ausentes` do modelo passam por filtro; em turno de alteração o plano traz só os avisos determinísticos.

**Plano (`plano`).** `classificacao`, `situacao`, `pode_executar`, `executada` (sempre falso no turno), `id_da_confirmacao`, `codigo`, `resumo` (curto, até 480 caracteres, sem lista numerada), `resumo_estruturado` (`entendi`, `mudancas` até 4, `afetadas`, `motivo`, `mais_mudancas`: a interface deve usá-lo e não analisar o texto), `impactos`, `avisos`, `pergunta`, `opcoes`, `id_da_pergunta`, `operacoes` (até 8, cada uma com `explicacao`) e `tipo_do_plano` (`ajustar_chegada`, `deslocar_a_partir_de`, `ajustar_ritmo`, `ajustar_saida` ou `plano_composto`; nulo em uma operação). Com `pode_executar`, traz também `pergunta_de_confirmacao` ("Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?") e `expira_em`.
- Fala de um turno com cartão: frase fixa com o `resumo` e "Nada foi aplicado ainda." (nunca texto livre do modelo). Turno recusado ou de esclarecimento: a fala é o `resumo`/pergunta da recusa, seguida de "Nenhuma alteração foi executada."
- Esclarecimento: o backend monta a pergunta (`pergunta`, `opcoes`, `id_da_pergunta`), nunca texto livre. Códigos incluem `atividade_cruza_meia_noite` (fim antes do início recusa só essa operação), `inclusao_sem_horario` (opções com as folgas reais; nunca cria parada sem horário), `escopo_nao_pedido`, `troca_nao_pedida`, `chegada_atividade_nao_cabe`, `dia_incoerente`, `inviavel_geografico`, `opcao_sem_verbo` (opções `["Incluir no roteiro", "Ver detalhes"]`, use `escolher_opcao`), `hospedagem_sem_lugar`, `hospedagem_invalida`, `hospedagem_ambigua`, `aeroporto_sem_dados`, `aeroporto_invalido`, `saida_sem_horario`, `saida_atividade_nao_cabe`, `saida_novo_horario`, `horario_invalido`. O plano não altera dia nem retira ou troca atividade que a mensagem não citou (`escopo_nao_pedido`). Atividade em cidade fora da viagem: `inviavel_geografico`.
- Plano composto: várias operações, uma confirmação, execução atômica (tudo ou nada). Cada operação é validada sobre o estado resultante da anterior; um plano gravado em `operacoes` só é apresentado se os dias afetados ficarem em ordem cronológica, com janelas válidas e sem sobreposição. Pedidos de um plano recusado ficam no servidor por 30 min e voltam ao modelo na resposta da pessoa.
- Operações (`operacoes[].tipo`): `adicionar_parada`, `remover_atividade`, `substituir_lugar`, `alterar_horarios`, `reorganizar_sequencia`, `transferir_entre_dias`, `definir_hospedagem`, `definir_aeroporto_chegada`, `definir_aeroporto_saida` (`adaptar_preferencias` continua no tipo mas não é mais gerada: vira pergunta "mais tranquilo ou mais movimentado?"). Instruções (o modelo as pede e o servidor as expande em operações simples) `ajustar_chegada`, `deslocar_a_partir_de`, `ajustar_ritmo` (tranquilo retira as principais acima do limite por dia, padrão 3; movimentado inclui só lugares verificados no mapa em horários livres de 09:00 a 22:00) e `ajustar_saida`. Campos de `operacoes[]` incluem `hora_do_voo`, `antecedencia_em_minutos`, `nome_do_lugar_atual`, `numero_do_dia_destino`.
- Pesquisa verificada: o nome que bate com um candidato da pesquisa vale com nome e país do mapa e o aviso diz que "veio da pesquisa no mapa". Nome que não veio de pesquisa avisa que "será conferido no mapa depois da confirmação e pode ficar como local não confirmado". **Nada é gravado antes do botão**: os dados do candidato (incluindo o `place_id`) ficam em `confirmacoes.operacoes[].lugar_verificado` (não sai na API); a execução cria ou reaproveita o `Lugar` na mesma transação (se outra conta criar o mesmo `id_google` ao mesmo tempo, reaproveita e segue). Troca de parada `livre`, `chegada` ou `deslocamento` por lugar verificado liga o lugar. Substituição herda o `tipo_da_parada`; se a confirmação do tipo falha, o tipo é limpo e há uma nova tentativa por nome na mesma cidade; atividade adicionada nasce sem tipo e sem os textos de conteúdo.
- Opções aplicadas pelo servidor sem novo turno do modelo: "Retirar do roteiro", "Manter…", "Passar para o dia N" (voo que não cabe), escolha de hotel (`hospedagem_escolha`), folga escolhida, consentimento de `escopo_nao_pedido` e `troca_nao_pedida`, e desistências ("Manter como está", "Cancelar"; fala "Tudo bem, não alterei o seu roteiro."). O cartão continua exigindo o botão. Hotel de uma lista de área: `incluir_lugar` vira o cartão `definir_hospedagem` desse hotel. Pedido completo e válido vira cartão direto; uma só folga vira o horário da inclusão (aviso no cartão); "chego às Xh" com o dia já começando depois da chegada só registra a hora do voo.
- `ajustar_chegada`: a atividade de chegada vai para o horário do voo; hospedagem e deslocamento nunca são retirados (começam depois da chegada mais a folga, padrão 60 min); a atividade em andamento é encurtada (mínimo 30 min); só reorganiza o dia citado. Se algo não couber e houver dia seguinte, volta a pergunta `chegada_atividade_nao_cabe` (opções "Retirar do roteiro", "Passar para o dia N", "Manter e ajustar a chegada"); retiradas trazem o motivo e "será RETIRADA do roteiro" no `explicacao`. Nunca move atividade de dia por conta própria. `deslocar_a_partir_de` empurra a atividade e as seguintes em N minutos, em cascata, sem sobreposição; passar da meia-noite vira pergunta.
- Memória: o modelo recebe o resumo das últimas 5 alterações (pendente, expirada, executada ou cancelada) e as recomendações numeradas, sem identificadores. `chamadas_ia` guarda tokens por chamada; `custo_dolar` continua nulo.

**Confirmações** (`app/rotas/confirmacao.py`). O corpo não escolhe a operação e não é lido.
| Rota | Semântica |
| --- | --- |
| `GET /viagens/{id}/confirmacoes` | Página dos planos que ainda podem ser confirmados (oculta expiradas e obsoletas). Só leitura |
| `POST .../confirmacoes/{id}/execucao` | `200` com `ResultadoDaExecucao` (plano executado e estado dos deslocamentos). Aplica a operação gravada, pode medir deslocamento (cota do Google). Com a cota do Google esgotada a confirmação **não** leva `429` (T14-04): a alteração é aplicada e o resultado diz que a identificação do lugar/deslocamento ficou pendente. A fala do resultado é gravada na conversa. Repetir o pedido não grava de novo (`409 execucao_recusada`, `motivo` `ja_executada`) |
| `POST .../confirmacoes/{id}/cancelamento` | `200`; marca como cancelada; o roteiro não muda. Cancelar uma expirada continua permitido |

Validade: `VIAGEN_CONFIRMACAO_MINUTOS` (padrão 30), contada de `data_criacao`. Há uma só pendente por viagem: gravar uma alteração nova cancela, na mesma transação, as pendentes anteriores da conta (inclusive a recusada ou virada em esclarecimento); "sim" digitado e perguntas não cancelam. O `409 execucao_recusada` traz `motivo`: `ja_executada`, `cancelada`, `expirada`, `roteiro_mudou`, `proposta_trocada`, `cronologia`, `horario_invalido`, `horario`, `ordem`, `parada`, `dia`, `cidade`, `lugar`, `invalida`. Uma recusa em qualquer operação de um plano composto recusa tudo e nada é gravado. Mensagens de sucesso (curtas): "Pronto! {nome} foi adicionado ao dia {n}.", "Pronto! {nome} saiu do seu roteiro.", "Pronto! {antigo} foi trocado por {novo}.", "Pronto! O horário de {nome} foi atualizado.", "Pronto! O dia 1 foi ajustado à sua chegada.", "Pronto! As alterações foram aplicadas ao seu roteiro."; cancelar: "Tudo bem, não alterei o seu roteiro." Depois da execução, a tela pede de novo a viagem gravada em vez de recarregar tudo.

## 5. Ordem de chamadas do FE

1. Cadastro: `POST /auth/registrar` e depois `POST /auth/login` (o BFF grava a sessão).
2. Páginas privadas: `GET /auth/me` para o usuário; `GET /usuarios/{id}` e os `GET` de preferência, configuração e notificação conforme a seção aberta.
3. Planejar: `POST /usuarios/{id}/viagens`, um `POST .../destinos` por destino, `POST .../geracoes/roteiro`. Sugestões enquanto digita: `POST /paises/pesquisa`, `/cidades/pesquisa`, `/pontos-turisticos/pesquisa`.
4. Lista "Meus roteiros": `GET /usuarios/{id}/viagens` e, por viagem, destinos, propostas, `propostas/atual` e gerações (seção 6).
5. Detalhe: `GET /viagens/{id}` e as leituras da seção 6; o PDF usa `roteiro-completo`.
6. Deslocamentos: `GET .../acoes-de-deslocamento` para habilitar o botão; depois `POST .../trajetos/calculo` (dia) ou `.../trecho` (par); depois reler `trajeto-de-saida`.
7. Assistente: `GET .../conversa` (e `.../mensagens` se houver); `POST .../assistente`; se `plano.pode_executar`, botões `POST .../confirmacoes/{id}/execucao` ou `.../cancelamento`.

## 6. Rota BFF para rota(s) da API

Todas as rotas `/api/*` abaixo exigem sessão (cookie) salvo as marcadas "pública"; as que alteram dados passam pelo CSRF da seção 3. "Pré: /auth/me" indica `executarComUsuarioDaSessao`.

| Rota BFF | Rota(s) da API |
| --- | --- |
| `POST /api/cadastro` (pública) | `POST /auth/registrar` |
| `POST /api/login` (pública) | `POST /auth/login` |
| `GET /api/sessao` | `GET /auth/me` |
| `POST /api/sair` | `POST /auth/logout` (melhor esforço) |
| `GET /api/sair` | nenhuma (apaga o cookie e redireciona) |
| `GET /api/perfil` | `GET /usuarios/{sub}` |
| `PATCH /api/perfil` | Pré: `/auth/me`; `PATCH /usuarios/{id}` |
| `DELETE /api/perfil` | Pré: `/auth/me`; `DELETE /usuarios/{id}` |
| `POST /api/perfil/senha` | Pré: `/auth/me`; `POST /auth/senha` |
| `GET /api/perfil/preferencias`, `/notificacoes`, `/configuracao` | `GET /usuarios/{sub}/{recurso}` |
| `PATCH` das três | Pré: `/auth/me`; `GET`, depois `POST` ou `PATCH` (seção 4.2) |
| `GET /api/viagens` | Pré: `/auth/me`; `GET /usuarios/{id}/viagens` (todas as páginas) e, por viagem, `GET .../destinos`, `GET .../propostas`, `GET .../propostas/atual`, `GET .../geracoes` |
| `POST /api/viagens` | Pré: `/auth/me`; `POST /usuarios/{id}/viagens` |
| `GET /api/viagens/{id}` | `GET /viagens/{id}`, destinos, propostas, `propostas/atual`, gerações; com proposta exibida: `GET .../roteiro-completo` (tolerante a falha), dias, paradas (por dia), `GET /lugares/{id}` (por lugar distinto) e `trajeto-de-saida` (por parada) |
| `DELETE /api/viagens/{id}` | Pré: `/auth/me`; `DELETE /viagens/{id}` |
| `GET`, `POST /api/viagens/{id}/destinos` | `GET`, `POST /viagens/{id}/destinos` (o `POST` com Pré: `/auth/me`) |
| `GET /api/viagens/{id}/propostas` | `GET /viagens/{id}/propostas` |
| `GET /api/viagens/{id}/propostas/atual` | `GET /viagens/{id}/propostas/atual` |
| `GET /api/viagens/{id}/propostas/{p}/detalhe` | `GET .../propostas/{p}/detalhe` |
| `GET /api/viagens/{id}/propostas/{p}/acoes-de-deslocamento` | `GET .../propostas/{p}/acoes-de-deslocamento` |
| `GET /api/viagens/{id}/propostas/{p}/pdf` | Pré: `/auth/me`; `GET .../propostas/{p}/roteiro-completo` (se a rota faltar, cai nas leituras de proposta, dias, paradas e lugares). Gera o PDF no servidor do Next; limite de uso próprio (`429 limite_de_pdf`) |
| `GET /api/viagens/{id}/propostas/{p}/dias` | `GET .../propostas/{p}/dias` |
| `GET .../dias/{d}/paradas` | `GET .../dias/{d}/paradas` |
| `GET .../paradas/{pa}/trajeto-de-saida` | `GET .../paradas/{pa}/trajeto-de-saida` |
| `POST .../dias/{d}/trajetos/calculo` | Pré: `/auth/me`; `POST .../trajetos/calculo` |
| `GET /api/viagens/{id}/geracoes` | `GET /viagens/{id}/geracoes` |
| `POST /api/viagens/{id}/geracoes/roteiro` | Pré: `/auth/me`; `POST /viagens/{id}/geracoes/roteiro` |
| `GET /api/viagens/{id}/conversa` | `GET /viagens/{id}/conversa` |
| `GET .../conversa/{c}/mensagens` | `GET .../conversa/{c}/mensagens` (todas as páginas) |
| `POST /api/viagens/{id}/assistente` | Pré: `/auth/me`; `POST /viagens/{id}/assistente` |
| `GET /api/viagens/{id}/confirmacoes` | `GET /viagens/{id}/confirmacoes` |
| `POST .../confirmacoes/{c}/execucao` | Pré: `/auth/me`; `POST .../confirmacoes/{c}/execucao` |
| `POST .../confirmacoes/{c}/cancelamento` | Pré: `/auth/me`; `POST .../confirmacoes/{c}/cancelamento` |
| `POST /api/paises/pesquisa`, `/api/cidades/pesquisa`, `/api/pontos-turisticos/pesquisa` | Pré: `/auth/me`; o `POST` de mesmo nome na API |
| `POST /api/csp-report` | nenhuma (relatório de CSP do navegador; só do FE) |

Rotas da API sem consumidor no frontend (por escolha, não por falta de BFF): `GET /health`, `POST /usuarios`, `DELETE` de preferência, notificação e configuração, `PATCH /viagens/{id}`, `PUT .../destinos/ordem`, `GET/PATCH/DELETE .../destinos/{destino}`, escritas de proposta (`POST`, `PATCH`, `PUT .../atual`, `DELETE`) e `GET .../propostas/{p}`, `POST/GET/PATCH/DELETE` de dia e `GET/POST/PATCH/DELETE` de parada por id, todas as escritas de trajeto e `GET .../trajetos/{id}` e `trajeto-de-chegada`, `GET .../dias/{d}/acoes-de-deslocamento`, `POST` e `GET .../conversa/{c}` e `DELETE` da conversa, `GET .../mensagens/{m}`, `GET .../geracoes/{g}` (existe no serviço do FE, sem rota BFF), chamadas à IA e avisos de roteiro.


## Tarefa 17 — aeroporto de chegada, situação dos trechos e fontes (aditivo)

Contrato completo e revisado: `tarefa17…/contrato-t17.md` (a seção "Revisão incorporada" prevalece). Resumo do BE:

- **Aeroporto de chegada é ponta do dia 1** (com coordenada): `origem_do_dia.tipo='aeroporto_de_chegada'`, `inicio_do_dia_motivo='chega_pelo_aeroporto'`, novo trecho `trecho_de_chegada` (aeroporto → hotel; `papel='chegada'`) em `DiaDoRoteiro` e `CalculoDoDia`. Sem hotel localizado, `trecho_de_ida` sai do aeroporto. Dia 1 só com check-in mede aeroporto → hotel. Aeroporto sem coordenada ou a mais de 100 km das atividades não vira ponta (aviso no dia).
- **`deslocamento` e os trechos `trecho_de_chegada/ida/retorno` só existem medidos e válidos** (como sempre significaram). A situação vai em campos paralelos: `ParadaDoRoteiro.situacao_do_deslocamento`, `DiaDoRoteiro.situacao_dos_trechos_extras`, `situacao_dos_deslocamentos` (resumo do dia), `recalculavel` (botão manual) e `assinatura_da_rota` (opaca; o FE só a compara com a do cálculo que guardou). Situações: `calculado`, `sem_dados`, `desatualizado`. O valor antigo nunca é devolvido como atual.
- **Recálculo**: `ResultadoDaExecucao` ganha `dias_recalculados`, `dias_desatualizados`, `dias_com_falha`. Só os dias cuja `assinatura_da_rota` mudou são medidos (1 chamada ao Routes por cadeia; teto de 5 dias por confirmação). `dias_desatualizados` da resposta é a **única** fonte dos dias que o FE recalcula sozinho (via `calcular_dia`). `calcular_dia` responde 409 `roteiro_mudou` se hotel/aeroporto mudarem durante a medição.
- **Hotel**: uma regra `mesmo_hotel` (lugar; com um lado sem lugar, nome sem acento e mesma cidade) em `hospedagens[]`, no plano do dia e na troca de hotel. `hospedagens[].dias[]` continua o contrato.
- **Migration** `2026-11-30-t17-chegada-assinatura-fontes.sql` (papel `chegada`, `assinatura`, `mensagens.fontes`): aplicar antes de subir este código; reverter só depois de voltar o código (veja o cabeçalho dos `.sql`).

### Tarefa 17 — formato das linhas do servidor no texto do assistente (para o cliente)
Quando o turno traz o site do Google Maps, o BE acrescenta ao FIM de `texto_da_mensagem`, **uma por linha** (`\n`):
1. `Site do <lugar> informado pelo Google Maps: <domínio>.` (uma linha por site; casa com `^site d[oae] .+ informado pelo google maps:`). O cliente pode escondê-la quando mostra `fontes[]` (`origem="google_maps"`).
2. `Não confirmei o valor nem o canal de venda.` (só se a pessoa perguntou valor/compra e não há fonte web). **Não** esconder.
Linha da busca web: `Fonte: <domínio> (consultado em dd/mm/aaaa).` (inalterada).
`informacoes_ausentes` do servidor são NOMES curtos do que falta (`"Valor atual"`, `"Canal de venda"`): o cliente exibe `Não confirmado: Valor atual`. Sem fonte da busca web o BE também remove da fala do modelo valores monetários, "grátis" e "site oficial"/canal de venda (frase fixa `Não consegui confirmar o valor atual.` / `Não consegui confirmar onde comprar.` quando nada sobra). A chave que a ferramenta entrega ao modelo é `site_informado_pelo_google_maps`.

## Tarefa 20 (hospedagem por destino e fonte oficial) — tudo aditivo

- **`RoteiroCompleto.destinos_sem_hospedagem`**: `[{ordem_do_destino, nome_destino, cidade, dias}]`, destinos com pernoite e sem hotel. `hospedagens[].dias` passou a respeitar o destino: um hotel nunca se estende a outra cidade (o mesmo hotel escolhido em dois destinos seguidos é um item só). Os dias sem hotel trazem o aviso "Sem hospedagem definida nesta cidade…".
- **`POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/hospedagens/faltantes`** (sem corpo): `{preenchidas[], pendentes[{ordem_do_destino, cidade, dias, motivo}], dias_desatualizados[]}`. `motivo`: `desligado`, `destino_sem_localidade`, `nenhum_hotel_confirmado`, `cota_do_google`, `google_indisponivel`. Desligado por padrão (`VIAGEN_PREENCHER_HOSPEDAGEM_ATIVA=false`): responde `desligado`, sem Google e sem gravar. 409 `conflito` (já em andamento), 409 `execucao_recusada` (`proposta_encerrada` ou `roteiro_mudou`). Não calcula rota: o FE relê o roteiro e recalcula `dias_desatualizados`.
- **`fontes[].oficial`** (turno e histórico): `true` só em fonte da web no domínio que o Google Maps informa para o lugar perguntado. Ausente no histórico antigo = `false`.
- O último dia só termina no aeroporto de saída se ele estiver a até 100 km das atividades (senão há aviso).
