# Integração entre o Next.js e a API

Data da auditoria: **7 de novembro de 2026**. Etapa 121.

**Estado em 7 de novembro de 2026 (etapa 134).** O plano abaixo foi executado no frontend nas etapas 122 a 133. Este arquivo permanece como registro da auditoria inicial. O estado atual da ligação, dos cookies e dos fluxos está no repositório irmão `ViaGen-FrontEnd`, em `docs/integracao-frontend.md`. Para o login local funcionar, `VIAGEN_JWT_SEGREDO` precisa ter pelo menos 32 caracteres e o Uvicorn precisa ser reiniciado depois da alteração.

Este documento descreve o que existia nos dois repositórios no momento da auditoria e a ordem para ligá-los. Nenhuma tela estava conectada à API nesta etapa. Os dados simulados do frontend permaneciam. O esquema do banco permanece. Nenhum contrato foi alterado nesta auditoria.

O frontend lido é o repositório irmão `ViaGen-FrontEnd`, em Next.js 16.3.5 com App Router. O backend é este repositório, FastAPI em `app/main.py`. A lista de rotas continua em [architecture/endpoints.md](architecture/endpoints.md). O corpo de erro continua em [validacao-e-erros.md](validacao-e-erros.md). O CORS e o JWT continuam em [ambiente.md](ambiente.md).

## 1. Arquitetura de comunicação

O navegador hoje não chama a API. Não há `fetch`, cliente HTTP, variável de URL da API, middleware de rota nem armazenamento de token. A validação dos formulários é função local, sem Zod e sem React Hook Form. As dependências de produção são só `next`, `react` e `react-dom`.

A API já publica os recursos. Fora `GET /health`, `POST /usuarios`, `POST /auth/registrar` e `POST /auth/login`, toda rota exige `Authorization: Bearer`. O CORS, em `app/main.py`, libera as origens de `VIAGEN_CORS_ORIGENS`, os métodos `GET`, `POST`, `PATCH`, `PUT`, `DELETE` e `OPTIONS`, e os cabeçalhos `Authorization`, `Content-Type` e `Accept`. `allow_credentials` está falso: o navegador não envia cookie para a API. O exemplo local autoriza `http://localhost:3000`.

A comunicação futura fica no frontend, num módulo de servidor do Next.js, sem biblioteca nova. O navegador chama rotas do próprio Next.js. Essas rotas leem um cookie `HttpOnly` e falam com o FastAPI usando `fetch` e o cabeçalho `Authorization`. O JavaScript da página não vê o JWT. A chave `VIAGEN_JWT_SEGREDO` continua só no backend.

```mermaid
flowchart LR
    subgraph navegador [Navegador]
        Tela[Componentes]
        Estado[Estado da tela]
    end
    subgraph next [Next.js]
        Bff[Rotas de servidor]
        Cookie[Cookie HttpOnly]
        Servicos[Serviços por domínio]
    end
    subgraph api [FastAPI]
        Rotas[Rotas autenticadas]
    end
    Tela --> Estado
    Tela --> Bff
    Bff --> Cookie
    Bff --> Servicos
    Servicos --> Rotas
```

Cada domínio do frontend ganha um serviço que traduz o modelo da tela para o JSON da API e o JSON da API para o modelo da tela. O componente continua responsável pelo formulário, pelo foco e pela mensagem visível. Ele não monta URL, não lê token e não interpreta o corpo cru.

Um cliente único concentra a URL base, o método, o código de sucesso esperado e a leitura do erro. Sucesso sem corpo, como o `204`, devolve vazio. Corpo `null` com `200` permanece nulo: preferência, configuração e conversa usam esse formato quando a linha ainda não existe. Lista é um array JSON, com `limite` e `deslocamento` na query. O erro vira um objeto com `codigo`, `mensagem` e, na validação, `campos`.

`401` com `nao_autenticado` encerra a sessão e devolve o navegador para `/login`. `401` com `credenciais_invalidas` fica na tela de entrada. `404` de recurso de outra conta usa a mesma frase de recurso inexistente; a interface trata como ausência, sem distinguir posse. A API não publica `403` para autorização.

A alternativa de chamar `http://127.0.0.1:8000` direto do componente exigiria o token em memória do JavaScript. Recarregar a página perderia a sessão, porque não há token de renovação. `localStorage` e `sessionStorage` deixariam o JWT legível por qualquer script da página. Essa alternativa fica fora do plano.

## 2. URL base

Em desenvolvimento, a API sobe com:

```bash
uvicorn app.main:criar_aplicacao --factory --reload
```

O endereço local é `http://127.0.0.1:8000`. Não há prefixo `/v1`. `/docs` e `/openapi.json` existem só com `VIAGEN_AMBIENTE=local` explícito; sem a variável o padrão é `producao` e a documentação fica desligada. O BFF não usa nenhuma rota de escrita removida no lote B (`POST/GET /lugares`, `DELETE /lugares/{id}`, `POST .../mensagens`, `POST .../geracoes`, `POST .../chamadas-ia`, `POST/PATCH/DELETE .../avisos`).

| Variável | Onde | Papel |
| --- | --- | --- |
| `VIAGEN_API_URL` | servidor do Next.js, fora de `NEXT_PUBLIC_` | Origem da API. Exemplo local: `http://127.0.0.1:8000` |
| `VIAGEN_CORS_ORIGENS` | `.env` do backend | Origem do navegador. Exemplo: `http://localhost:3000` |
| `VIAGEN_JWT_SEGREDO` | só o backend | Assina o token. Mínimo de 32 caracteres para o login funcionar |
| `VIAGEN_JWT_MINUTOS` | backend | Prazo do token. Padrão: 30. Não há renovação |
| `NEXT_PUBLIC_GOOGLE_MAPS_API_KEY` | frontend, já em `.env.example` | Maps JavaScript API no navegador. Só desenha o mapa |
| `GOOGLE_MAPS_API_KEY` | só o backend | Places, Routes e matriz. Não entra no frontend |

`VIAGEN_API_URL` ainda não existe no Next.js. Ela entra na etapa de infraestrutura, no `.env.local` do frontend, sem valor real commitado.

## 3. Estratégia de autenticação

O login publicado é `POST /auth/login`. O corpo é `CredenciaisDeAcesso`: `email` e `senha`, esta com no mínimo 8 caracteres. O sucesso `200` é `AcessoSaida`:

| Campo | Conteúdo |
| --- | --- |
| `token_de_acesso` | JWT HS256 |
| `tipo_do_token` | `Bearer` |
| `expira_em` | segundos até expirar |
| `usuario` | `UsuarioSaida` |

O token leva `sub` com o UUID da conta, `iat` e `exp`. Não leva e-mail nem senha. O backend não grava o token e não oferece logout, renovação, troca de senha nem exclusão da conta.

O cadastro é `POST /auth/registrar` ou `POST /usuarios`. Os dois chamam o mesmo serviço. O corpo é `CadastroDeUsuario` e o sucesso é `201` com `UsuarioSaida`, sem token. A pessoa entra em seguida pelo login.

`GET /auth/me` devolve a conta do token. As páginas privadas usam esse identificador nos caminhos `/usuarios/{identificador}/...`. O UUID do caminho precisa ser o do token; outro UUID responde `404`.

Recomendação, ainda sem implementação:

1. `POST` de login no Next.js recebe o formulário, chama a API e grava `token_de_acesso` num cookie `HttpOnly`, `Secure` fora do ambiente local, `SameSite=Lax` e `Path=/`. O `Max-Age` acompanha `expira_em`. A resposta ao navegador leva só o `usuario`, sem o JWT.
2. O cadastro chama um dos dois `POST` públicos, envia `data_aceite_termos` no instante em que a caixa é marcada e, em seguida, faz o login para abrir a sessão.
3. Cada chamada autenticada do servidor lê o cookie e envia `Authorization: Bearer`.
4. `GET /auth/me` recupera a conta quando a página precisa do perfil. O cabeçalho deixa de nascer com o usuário simulado.
5. Um `middleware` do Next.js só verifica se o cookie existe em `/perfil`, `/planejar` e `/roteiros`. A validade continua sendo a resposta `401` da API, porque o segredo não vai para o frontend.
6. `401` `nao_autenticado` apaga o cookie e redireciona para `/login`. `401` `credenciais_invalidas` mostra a frase fixa na entrada. Não há `403` de permissão para tratar.
7. Sair da conta apaga o cookie no Next.js. Não há endpoint de logout para chamar.
8. O tema continua em `localStorage`, na chave `viagen-preferencia-tema`. Esse armazenamento não recebe o token.

Hoje `/perfil`, `/planejar` e `/roteiros` são públicos. O cabeçalho inicia com `usuarioAutenticadoMockado` (`id` igual a `usuario-001`) e a saída só zera o estado React. Proteger essas rotas muda o que a pessoa vê antes de entrar. Essa mudança fica para a etapa de sessão, depois da aprovação deste plano.

## 4. Estrutura lida

### Frontend

App Router em `src/app/`. Não há `middleware.ts` nem pasta `src/app/api`.

| Caminho | Papel |
| --- | --- |
| `/` | Página inicial institucional |
| `/login` | Formulário de entrada |
| `/cadastro` | Formulário de conta |
| `/planejar` | Formulário único de viagem |
| `/roteiros` | Lista simulada |
| `/roteiros/[idRoteiro]` | Capa de um item da lista simulada. `generateStaticParams` usa os mocks |
| `/perfil` | Seções por `?secao=` |
| `/sobre`, `/contato`, `/termos`, `/privacidade` | Páginas institucionais |

Componentes reutilizáveis ficam em `src/componentes/interface` (`CampoTexto`, `CampoSelecao`, `Botao`, `Interruptor`). O layout comum é `CabecalhoAplicacao` mais o `ProvedorTema` em `src/app/layout.tsx`. Autenticação visual está em `src/componentes/autenticacao`. Perfil está em `src/componentes/perfil`. Planejamento está em `src/componentes/planejamento-viagem`. Roteiros e o modal do assistente estão em `src/componentes/roteiros`. `Mapa` está em `src/componentes/mapas/Mapa.tsx` e não é usado por nenhuma página.

Os envios que deveriam falar com a API devolvem vazio ou devolvem o próprio formulário:

| Função | Efeito atual |
| --- | --- |
| `enviarFormularioLogin` e `enviarFormularioCadastro` | Promessa vazia |
| `lidarComSalvarAlteracoesPerfil` e as funções de preferência, aviso e aparência | Devolvem o estado local |
| `lidarComAlterarSenhaPerfil` | Limpa o formulário |
| `lidarComExcluirConta` | Não faz nada. A tela diz que a exclusão ainda não está disponível |
| `gerarRoteiroViagem` | Escreve o formulário no `console.info` |
| `excluirRoteiroViagem` | Remove o item do array em memória |
| `criarRespostaAssistenteMockada` | Acrescenta a frase fixa no modal |

Dados fixos: `src/dados/usuario-autenticado-mockado.ts` e `src/dados/roteiros-viagem-mockados.ts` (um roteiro, `roteiro-paris-001`).

### Backend

Rotas em `app/rotas/`: `saude.py`, `conta.py`, `dados_da_conta.py`, `planejamento.py`, `lugar.py` e `assistente.py`. Serviço por entidade em `app/servicos/`. Contrato em `app/esquemas/`. Todo corpo herda `ModeloApi`: campo desconhecido responde `422`, texto perde espaços nas pontas.

Códigos estáveis do erro:

| HTTP | `codigo` | Quando |
| --- | --- | --- |
| 401 | `nao_autenticado` | Token ausente, inválido, expirado ou conta apagada. Cabeçalho `WWW-Authenticate: Bearer` |
| 401 | `credenciais_invalidas` | E-mail ou senha do login não conferem |
| 404 | `nao_encontrado` | Rota, recurso ou conta que não é a do token |
| 404 | `rota_nao_encontrada` | Google não devolveu rota |
| 409 | `conflito` | Unicidade ou regra já gravada |
| 422 | `dados_invalidos` | Corpo ou query fora do contrato. Inclui `campos` |
| 422 | `coordenadas_ausentes` | Trecho sem coordenada, ou dia em que nenhum par seguido pode ser medido |
| 422 | `calculo_recusado` | Dia ou horário que o cálculo recusa |
| 429 | `mapas_limite` | Cota do Google |
| 500 | `erro_interno` | Falha inesperada |
| 502 | `mapas_resposta` | Resposta inesperada do Google |
| 503 | `dependencia_indisponivel` | Banco indisponível |
| 503 | `integracao_indisponivel` | Chave ou modelo ausentes no turno do assistente, antes da chamada. Falha já dentro da geração ou do turno volta no `201`, com a tentativa encerrada |
| 503 | `mapas_nao_configurado`, `mapas_recusado`, `mapas_indisponivel` | Chave, credencial ou serviço do Google |
| 504 | `mapas_prazo` | Prazo do Google esgotado |

Paginação, onde a listagem existe: query `limite` de 1 a 100, padrão 20, e `deslocamento` a partir de 0. Fora do intervalo, `422`. A resposta não traz total. Identificadores são UUID. Data de calendário é `AAAA-MM-DD`. Instante é ISO-8601 com fuso, como `2026-11-03T19:00:00Z`. Horário de parada é `HH:MM:SS` sem fuso. Decimal de coordenada viaja como texto. `DELETE` bem-sucedido responde `204` sem corpo.

## 5. Catálogo das rotas publicadas

Leitura `200`, criação `201`, alteração parcial `200`, substituição pontual `PUT` `200`, exclusão `204`. A geração de rascunho e o turno do assistente também respondem `201`.

| Método | Caminho | Entrada | Saída |
| --- | --- | --- | --- |
| `GET` | `/health` | — | `{"status":"ok"}` |
| `POST` | `/auth/registrar` e `/usuarios` | `CadastroDeUsuario` | `UsuarioSaida` |
| `POST` | `/auth/login` | `CredenciaisDeAcesso` | `AcessoSaida` |
| `GET` | `/auth/me` | token | `UsuarioSaida` |
| `POST` | `/auth/logout` | token | `204`; derruba todas as sessões da conta |
| `POST` | `/auth/senha` | `senha_atual`, `senha_nova` | `AcessoSaida` (token novo) |
| `GET`, `PATCH`, `DELETE` | `/usuarios/{id}` | `AtualizacaoDeUsuario` no `PATCH` (e-mail novo exige `senha_atual`); `{senha_atual}` no `DELETE` | `UsuarioSaida`; `204` no `DELETE` |
| `POST`, `GET`, `PATCH`, `DELETE` | `/usuarios/{id}/preferencias` | `CadastroDePreferencia` ou `AtualizacaoDePreferencia` | `PreferenciaSaida` ou `null` no `GET` |
| `POST`, `GET`, `PATCH`, `DELETE` | `/usuarios/{id}/notificacoes` | interruptores | lista no `GET`; um objeto na escrita |
| `POST`, `GET`, `PATCH`, `DELETE` | `/usuarios/{id}/configuracao` | `idioma`, `aparencia_da_tela` e `tamanho_da_fonte` | `ConfiguracaoSaida` (agora com `tamanho_da_fonte`) ou `null` no `GET`. O `PATCH` exige `idioma` e `aparencia_da_tela`; `tamanho_da_fonte` é opcional (ausente conserva; nulo ou valor fora de `pequeno`, `padrao`, `grande`, `muito_grande` responde `422`). No `POST` ausente fica `padrao` |
| `POST`, `GET` | `/usuarios/{id}/viagens` | `CadastroDeViagem` | `ViagemSaida` ou lista |
| `GET`, `PATCH`, `DELETE` | `/viagens/{viagem}` | `AtualizacaoDeViagem` | `ViagemSaida` |
| `POST`, `GET` | `/viagens/{viagem}/destinos` | `CadastroDeDestino` | `DestinoSaida` ou lista |
| `PUT` | `.../destinos/ordem` | `{"ids":[uuid,...]}` | lista |
| `GET`, `PATCH`, `DELETE` | `.../destinos/{destino}` | `AtualizacaoDeDestino` | `DestinoSaida` |
| `POST`, `GET` | `.../propostas` | `CadastroDeProposta` | `PropostaSaida` ou lista |
| `GET` | `.../propostas/atual` | — | `PropostaSaida` ou ausência |
| `GET` | `.../propostas/{proposta}` e `.../detalhe` | — | `PropostaSaida` ou `PropostaDetalhe` |
| `PATCH` | `.../propostas/{proposta}` | `AtualizacaoDeProposta` | `PropostaSaida` |
| `PUT` | `.../propostas/{proposta}/atual` | — | `PropostaSaida` |
| `DELETE` | `.../propostas/{proposta}` | — | vazio |
| `POST`, `GET` | `.../dias` | `CadastroDeDiaRoteiro` | `DiaRoteiroSaida` ou lista |
| `GET`, `PATCH`, `DELETE` | `.../dias/{dia}` | `AtualizacaoDeDiaRoteiro` | `DiaRoteiroSaida` |
| `POST`, `GET` | `.../paradas` | `CadastroDeParada` | `ParadaSaida` ou lista |
| `GET`, `PATCH`, `DELETE` | `.../paradas/{parada}` | `AtualizacaoDeParada` | `ParadaSaida` |
| `POST` | `/lugares/pesquisa` | `PedidoDePesquisa` | lista de `ResultadoDePesquisa`. Não grava |
| `POST` | `/paises/pesquisa` | `{"termo"}` | lista de `PaisSaida`. Não grava |
| `POST` | `/cidades/pesquisa` | `{"termo", "sigla_do_pais"}` | lista de `CidadeSaida`. Não grava |
| `POST` | `/pontos-turisticos/pesquisa` | `termo`, `sigla_do_pais`, `cidade` e `id_google_cidade` | lista de `PontoTuristicoSaida`. Não grava |
| `POST` | `/lugares/selecao` | `{"id_google"}` | `SelecaoDeLugar` |
| `GET` | `/lugares/{id}` | — | `LugarSaida`. Não há `POST`, lista, `PATCH` nem `DELETE` em `/lugares` (AUD-01): o servidor grava o catálogo |
| `POST` | `.../trajetos` | `CadastroDeTrajeto` | `TrajetoSaida` |
| `POST` | `.../trajetos/trecho` | `PedidoDeTrecho` | `TrechoCalculado` |
| `POST` | `.../trajetos/calculo` | `PedidoDoDia` | `CalculoDoDia` |
| `GET`, `PATCH`, `DELETE` | `.../trajetos/{trajeto}` | `AtualizacaoDeTrajeto` | `TrajetoSaida` |
| `GET` | `.../paradas/{parada}/trajeto-de-saida` e `.../trajeto-de-chegada` | — | lista de no máximo um `TrajetoSaida` |
| ~~`POST`~~ | ~~`.../dias/{dia}/otimizacao`~~ | — | **Removida na Etapa 3 da Tarefa 12** (responde `404`). O botão "Propor ordem do dia" saiu |
| `GET` | `/viagens/{viagem}/propostas/{proposta}/roteiro-completo` | — | `RoteiroCompleto` (Tarefa 11, B12): viagem resumida, destinos, dias, paradas com `lugar` (endereço, coordenada, `id_google`) e `deslocamento` gravado, numa resposta. Só leitura, sem Google. Para o PDF |
| `GET` | `.../dias/{dia}/acoes-de-deslocamento` | — | `DisponibilidadeDoDia` (Tarefa 11): só leitura, sem Google. `pode_calcular`, `parcial`, `codigo_calcular`, `motivo`, `trechos_possiveis`, `paradas_a_identificar`, `paradas_sem_localizacao`, `trechos_extras_previstos`. **Etapa 3 (T12): `pode_propor`, `codigo_propor` e `segmentos_otimizaveis` foram removidos** — o cliente não deve exigi-los (tratar ausente como inexistente) |
| `GET` | `/viagens/{viagem}/propostas/{proposta}/acoes-de-deslocamento` | — | `DisponibilidadeDaProposta`: um `DisponibilidadeDoDia` por dia |
| `POST`, `GET` | `/viagens/{viagem}/conversa` | sem corpo | `ConversaSaida` ou `null` |
| `GET`, `DELETE` | `.../conversa/{conversa}` | — | `ConversaSaida` ou vazio |
| `GET` | `.../mensagens` | — | lista de `MensagemSaida`. Não há `POST`: a fala é gravada pelo servidor no turno do assistente (AUD-16) |
| `GET` | `.../mensagens/{mensagem}` | — | `MensagemSaida` |
| `POST` | `/viagens/{viagem}/assistente` | `{"texto"}`, 1 a 4000 caracteres | `TurnoDoAssistenteSaida` |
| `POST` | `.../geracoes/roteiro` | sem corpo | `GeracaoDeRoteiroSaida` |
| `GET` | `.../geracoes` | — | lista de `GeracaoSaida`. Não há `POST` genérico; use `.../geracoes/roteiro` |
| `GET` | `.../geracoes/{geracao}` | — | `GeracaoSaida` |
| `GET` | `.../chamadas-ia` | — | lista de `ChamadaIASaida`. Só leitura |
| `GET` | `.../chamadas-ia/{chamada}` | — | `ChamadaIASaida` |
| `GET` | `.../propostas/{proposta}/avisos` | — | lista de `AvisoRoteiroSaida`. Só leitura |
| `GET` | `.../avisos/{aviso}` | — | `AvisoRoteiroSaida`. Não há `PATCH` nem `DELETE` |

Os caminhos de dia, parada e trajeto começam em `/viagens/{viagem}/propostas/{proposta}/dias/{dia}`.

## 6. Mapeamento tela e endpoint

Os nomes da coluna “Tela” são os do frontend. A coluna “Estado” descreve o código lido em 7 de novembro de 2026.

| Funcionalidade | Tela | Endpoint | Método | Envio | Resposta | Estado | Incompatibilidade |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Cadastro | `FormularioCadastro` | `/auth/registrar` | `POST` | `nomeCompleto`, `enderecoEmail`, `password`, `confirmacaoSenha`, `aceitouTermos` | `UsuarioSaida` | Validação local. Envio vazio | Campos e o instante dos termos. A confirmação da senha não vai à API. Senha curta passa na tela e cai em `422` |
| Login | `FormularioLogin` | `/auth/login` | `POST` | `enderecoEmail`, `password` | `AcessoSaida` | Envio vazio. Não guarda token | `email` e `senha`. Mínimo de 8 caracteres só na API |
| Sessão | `AreaAcoesCabecalho` | `/auth/me` | `GET` | token | `UsuarioSaida` | Mock `usuario-001` em memória | Não há sessão. O id mock não é UUID |
| Saída | `lidarComSaidaDaConta` | — | — | — | — | Zera o estado do cabeçalho | Não há logout na API. A saída futura só apaga o cookie |
| Perfil | `SecaoInformacoesPessoais` | `/usuarios/{id}` | `GET`, `PATCH` | nome, e-mail, telefone, país, foto | `UsuarioSaida` | Salva no estado local, a partir do mock | Nomes diferentes. Foto é `blob:` local; a API guarda `caminho_da_foto` |
| Preferências | `SecaoPreferenciasViagem` | `.../preferencias` | `POST` na primeira linha, depois `PATCH`; `GET` antes | estilo, acomodação, interesses, destinos evitados | `PreferenciaSaida` ou `null` | Salva no estado local | Rótulo na tela, código na resposta. `GET` nulo exige `POST` antes do `PATCH` |
| Configurações | `SecaoConfiguracoesPerfil` | `.../configuracao` | `GET`, `POST`, `PATCH` | `idioma`, `aparencia` | `ConfiguracaoSaida` ou `null` | Salva no estado e o tema vai ao `localStorage` | `aparencia_da_tela`. O `PATCH` exige os dois. O mock usa `claro` e o tema padrão da interface é `sistema` |
| Notificações | `SecaoNotificacoesPerfil` | `.../notificacoes` | `GET`, `POST`, `PATCH` | três booleanos | lista no `GET`, objeto na escrita | Salva no estado local | Nomes diferentes. O `GET` é lista, possivelmente vazia |
| Segurança | `SecaoSegurancaPerfil` | — | — | senha atual, nova senha, confirmação | — | Limpa o formulário e mostra “Senha atualizada.” | Não há rota de troca de senha |
| Excluir conta | `SecaoExcluirConta` | — | — | — | — | Aviso de que a exclusão não está disponível | Não há rota. Permanece assim |
| Criar viagem | `FormularioPlanejamentoViagem` | `/usuarios/{id}/viagens` | `POST` | partida, dias, viajantes, data, faixa, atrações, observações (`meio_de_locomocao` e `evitar_pedagios` são obsoletos: aceitos e ignorados) | `ViagemSaida` | O rascunho da sessão conserva o formulário se o envio falhar | camelCase no navegador, snake_case na API. A seção 15 descreve o envio atual |
| Destinos | campo `destinosViagem` | `.../destinos` | `POST` por destino | `nome_destino` obrigatório. Opcionais: `pais`, `sigla_do_pais`, `cidade`, `id_google_cidade`, `quantidade_de_dias`, `pontos` e `id_lugar` | `DestinoSaida`, com `pontos` | O texto não é dividido | Um destino por requisição. A seção 15 descreve o que o formulário envia |
| Gerar roteiro | botão do mesmo formulário | `.../geracoes/roteiro` | `POST` | sem corpo, depois da viagem gravada | `GeracaoDeRoteiroSaida` | Não chama a API | A geração lê o que já está no banco e não consulta o Google. O rascunho nasce com `atual` falso |
| Lista de roteiros | `ConteudoRoteiros` | `/usuarios/{id}/viagens` | `GET` | `limite`, `deslocamento` | lista de `ViagemSaida` | Um mock | O cartão pede nome, país e imagem. A viagem não embute destinos. País e dias de cada destino saem em `GET .../destinos` |
| Abrir roteiro | `/roteiros/[idRoteiro]` | `/viagens/{id}` e `.../propostas/atual` | `GET` | UUID | viagem e proposta | Capa do mock. Página estática | O detalhe não mostra dias nem paradas. `generateStaticParams` só conhece o mock |
| Excluir roteiro | `DialogoExcluirRoteiro` | `/viagens/{id}` | `DELETE` | — | `204` | Remove do array local | O id mock não é UUID |
| Dias | — | `.../dias` | `POST`, `GET`, `PATCH`, `DELETE` | número, data, título | `DiaRoteiroSaida` | Sem tela | A data precisa ser `data_inicio + numero_do_dia - 1` |
| Paradas | — | `.../paradas` | `POST`, `GET`, `PATCH`, `DELETE` | ordem, nome, cidade, país, lugar, horários | `ParadaSaida` | Sem tela | Não há reordenação própria. A ordem vai em `ordem_no_dia` |
| Pesquisa de lugares | — | `/lugares/pesquisa` e `/lugares/selecao` | `POST` | texto, destino, categoria, coordenadas opcionais; depois `id_google` | resultado e lugar gravado ou reutilizado | Sem tela. `Mapa` só desenha | A chave pública do mapa não pesquisa nem calcula rota |
| Sugestão de ponto turístico | — | `/pontos-turisticos/pesquisa` | `POST` | `termo`, país, cidade e o Place ID da cidade | lista com nome, Place ID e localização, só dentro dessa cidade | Sem tela. O frontend não foi alterado | Não chama `/lugares/selecao`. `id_google` não é `lugares.id` |
| Trajetos | `ControlesDeslocamentoDoDia` | `.../trajetos/calculo` | `POST` | corpo vazio | trechos | O dia não mostra nem pede modalidade | O deslocamento é sempre de carro (Tarefa 9). `viagens.meio_de_locomocao` não é lido. Quem quiser outro meio muda no Google Maps, ao abrir a rota do dia |
| Assistente | `ConversaAssistenteRoteiro` | `/viagens/{id}/assistente` | `POST` | `texto` | turno com mensagens, geração, chamada, sugestões e plano | Frase fixa no estado do chat | Plano executável volta com `id_da_confirmacao`. A execução é outra rota |
| Confirmação | `CartaoPlanoDoAssistente` | `/viagens/{id}/confirmacoes/{id}/execucao` | `POST` | vazio | plano executado e estado dos deslocamentos | Botões desabilitados durante o pedido | O corpo não escolhe a operação. Cancelar usa `.../cancelamento` |
| Histórico | o mesmo modal, estado inicial local | `.../conversa` e `.../mensagens` | `GET` | página | conversa e mensagens | Não lê o banco. A conversa nasce no turno | `quem_escreveu` e `texto_da_mensagem`. Página de 20 |

## 7. Contratos que a adaptação precisa respeitar

A tela permanece em camelCase. O JSON permanece o publicado, em snake_case e em português. A tradução fica no serviço do domínio. Exemplos do primeiro contato:

| Tela | API |
| --- | --- |
| `nomeCompleto` | `nome_completo` |
| `enderecoEmail` | `email` |
| `password` | `senha` |
| `numeroTelefone` | `telefone` |
| `paisResidencia` | `pais_onde_mora` |
| `urlImagemPerfil` | `caminho_da_foto` |
| `estiloViagem` | `estilo_de_viagem` |
| `tipoAcomodacaoPreferida` | `tipo_de_acomodacao` |
| `interessesViagem` | `interesses` |
| `destinosEvitados` | `destinos_que_quer_evitar` |
| `receberAtualizacoesRoteiros` | `avisa_roteiro` |
| `receberLembretesViagem` | `avisa_viagem` |
| `receberNovidadesViaGen` | `avisa_novidades` |
| `aparencia` | `aparencia_da_tela` |
| `localPartida` | `local_de_partida` |
| `duracaoViagemEmDias` | `quantidade_de_dias` |
| `quantidadeViajantes` | `quantidade_de_viajantes` |
| `dataInicioViagem` | `data_de_inicio` |
| `orcamentoEstimadoViagem` | `faixa_de_orcamento` |
| `valorOrcamentoPersonalizado` | `orcamento_por_pessoa`, só quando a faixa enviada é `personalizado` |
| `atracoesTuristicasPreferidas` | `atracoes` |
| `observacoesPlanejamentoViagem` | `observacoes` |
| `papel` | `quem_escreveu` |
| `conteudo` | `texto_da_mensagem` no histórico; `texto` no turno |

A faixa antiga usa os códigos `nao_definido`, `ate_3000`, `de_3000_a_5000`, `de_5000_a_8000`, `de_8000_a_12000` e `acima_12000`. A tela nova também envia `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000` e `personalizado`. A moeda da viagem é `BRL`.

O valor personalizado ainda não sai do frontend. `valorOrcamentoPersonalizado` fica no formulário como dígitos de centavos e `cadastrarPlanejamentoViagem` bloqueia a gravação com a mensagem de opção ainda não gravável. A API, desde 14 de novembro de 2026, já aceita o valor. A adequação da tela, que não entra nesta etapa do backend, é:

1. Tratar `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000` e `acima_10000` como faixas graváveis. Não enviar `orcamento_por_pessoa` nesses casos.
2. Quando a opção for `personalizado` e os centavos forem válidos, enviar `faixa_de_orcamento: "personalizado"` e `orcamento_por_pessoa` como texto decimal em reais, com ponto e duas casas. Os dígitos de centavos são divididos por 100: `"150050"` vira `"1500.50"`. Não enviar o inteiro de centavos nem um número JSON com ponto flutuante.
3. Não multiplicar esse valor por `quantidadeViajantes`. Ele é por pessoa.
4. Na leitura, aceitar `orcamento_por_pessoa` como texto ou `null`. Se `faixa_de_orcamento` for `personalizado`, mostrar esse valor. Se for um código antigo, continuar usando `ROTULOS_FAIXAS_ORCAMENTO_GRAVADAS`.
5. Retirar o bloqueio `orcamentoAindaNaoGravavel` dessas opções. Zero, negativo e texto inválido continuam rejeitados, agora também pela API com `422`.

Estilo e acomodação aceitam o rótulo da tela (`Equilibrado`, `Hotel`, `Econômico`) e devolvem o código (`equilibrado`, `hotel`, `economico`). Idioma aceita só `pt-BR`. Aparência aceita `claro`, `escuro` e `sistema`, que a tela já envia. A resposta de preferência e de configuração traz o código. A tela, ao reabrir, traduz o código para o rótulo.

`confirmacaoSenha` e `confirmacaoNovaSenha` ficam na validação do navegador.

**Termos (Lote E).** O cadastro envia `aceitou_termos: true` e `versao_dos_termos` (a versão exibida). O servidor grava a hora do aceite e a versão vigente; `versao_dos_termos` diferente da vigente: `422` com o campo. Na transição, `data_aceite_termos` (campo antigo) ainda vale como aceite e é ignorado; sai no Lote H. Contrato completo de sessão, senha, e-mail e exclusão em [sessao-e-conta.md](sessao-e-conta.md).

Datas do formulário de viagem já estão em `AAAA-MM-DD`, o formato de `Dia`.

Preferência, configuração e conversa: `GET` com `200` e corpo `null` significa linha ausente da própria conta. A primeira gravação é `POST`. A seguinte é `PATCH`. O segundo `POST` responde `409`. Notificação usa lista vazia no lugar de `null`.

O `PATCH` de configuração exige `idioma` e `aparencia_da_tela` juntos. Os outros `PATCH` são parciais: campo ausente conserva o valor; campo desconhecido responde `422`.

Identificadores de caminho e de corpo são UUID. `usuario-001` e `roteiro-paris-001` não passam no conversor.

A imagem de capa da viagem é `link_da_imagem_de_capa`, opcional. O tipo `RoteiroViagem` exige `urlImagemCapa`. País do cartão não existe em `ViagemSaida` nem em `DestinoSaida`. O país da parada existe em `ParadaSaida`, numa tela que ainda não foi feita.

O turno do assistente devolve `conversa`, `mensagem_do_usuario`, `mensagem_do_assistente`, `geracao`, `chamada`, `sugestoes`, `informacoes_ausentes`, `avisos` e `plano`. O modal hoje só conhece `id`, `papel` e `conteudo`. Sugestões da tela são três botões fixos; `sugestoes` da API é uma lista de textos daquela resposta.

## 8. Incompatibilidades que impedem uma ligação direta

1. Não existe cliente HTTP, URL da API nem sessão. Os formulários validam e param.
2. Os nomes dos campos diferem. Mandar o objeto da tela produz `422` `campo não reconhecido`.
3. Os identificadores simulados não são UUID. A página de detalhe é gerada estaticamente a partir deles.
4. O cadastro não envia `data_aceite_termos`. A senha com menos de 8 caracteres só falha na API.
5. A foto escolhida vira URL local. A API não recebe arquivo.
6. Troca de senha e exclusão de conta têm tela e não têm rota.
7. O formulário junta destinos separados por vírgula. Cada destino é um `POST` com um `nome_destino`.
8. “Gerar meu roteiro” ainda não grava viagem nem destino. `POST .../geracoes/roteiro` não recebe o formulário e não consulta o Google. A proposta gravada fica `rascunho` e `atual` falso.
9. “Meus roteiros” é uma viagem com capa. A listagem não inclui destino, país nem dias. O detalhe publicado não desenha o dia a dia.
10. Não há tela de dia, parada, lugar nem trajeto, embora as rotas existam.
11. O assistente responde com turno e plano. O plano não executa alteração. Não há rota de confirmação.
12. (Removido na Etapa 3 da Tarefa 12: não há mais otimização de ordem por endpoint.)
13. Preferência, configuração e notificação podem não existir depois do cadastro. A tela mockada sempre mostra uma linha preenchida.
14. O tema vive no `localStorage`. A aparência da conta vive em `configuracoes`. Os dois podem divergir: o padrão visual é `sistema` e o mock da conta é `claro`.
15. Recurso de outra conta responde `404`, o mesmo código de recurso ausente. A interface não recebe `403`.
16. Listas não trazem o total de registros.

Nenhuma dessas diferenças autoriza mudar o contrato publicado nesta etapa. O dicionário do banco e os esquemas em `app/esquemas/` continuam a fonte do JSON. Ajuste de tela, quando for necessário, entra na etapa do domínio correspondente e com a decisão registrada.

## 9. Ordem sugerida

A ordem segue a dependência. Um módulo só começa depois que o anterior já obtém `401`, `404` e `422` de verdade.

1. **Infraestrutura HTTP.** URL no servidor do Next.js, cliente `fetch`, leitura do erro e cookie da sessão ainda vazio. Nenhuma tela muda de dados.
2. **Autenticação e sessão.** Cadastro, login, `/auth/me`, cookie e proteção de `/perfil`, `/planejar` e `/roteiros`. A saída apaga o cookie.
3. **Usuários e perfil.** `GET` e `PATCH` da própria conta. A foto continua local até existir decisão de arquivo.
4. **Preferências, configurações e notificações.** Os três recursos nascem ausentes. A primeira visita cria com `POST` quando a pessoa salva. O tema local e `aparencia_da_tela` passam a ter uma fonte definida na decisão da seção 10.
5. **Viagens e destinos.** O formulário grava a viagem e um destino por nome. A lista “Meus roteiros” lê as viagens. O cartão usa o que a viagem devolve e, se a decisão permitir, um `GET` dos destinos por viagem.
6. **Propostas e geração de rascunho.** Depois da viagem gravada, `POST .../geracoes/roteiro`. A tela mostra o rascunho como rascunho, sem marcá-lo como proposta atual.
7. **Dias e paradas.** Só quando houver tela para o dia a dia. Ligar o endpoint à capa atual não tem onde renderizar parada.
8. **Lugares.** Pesquisa e seleção atrás do servidor, com a chave privada no backend. O componente `Mapa` continua só com a chave pública e coordenadas já conhecidas.
9. **Trajetos.** Depois de paradas com coordenadas. O cálculo é rota do backend, não da Maps JavaScript API.
10. **Assistente e histórico.** `POST .../assistente` no chat e `GET` das mensagens para reabrir a conversa. Plano com `pode_executar` mostra Confirmar e Cancelar. A execução não recarrega a página inteira: a tela pede de novo a viagem gravada.
11. (Removido) **Otimização.** O `POST .../otimizacao` saiu na Etapa 3 da Tarefa 12.

Notificações entram no passo 4 porque usam o mesmo prefixo da conta e não dependem de viagem. 

## 10. Pendências que precisam de decisão

Estas escolhas não foram feitas nesta auditoria.

| Pendência | Por que trava |
| --- | --- |
| Adotar o cookie `HttpOnly` no Next.js, como recomenda a seção 3 | Define onde o token mora. O plano recusa `localStorage` |
| Fonte da aparência: `localStorage`, linha `configuracoes`, ou as duas com uma ordem explícita | As duas já existem e podem divergir |
| Foto de perfil | A tela escolhe arquivo. A API só tem `caminho_da_foto`. Não há upload |
| Troca de senha e exclusão da conta | Há tela. O backend registra as duas como fora das rotas publicadas |
| Vários destinos no mesmo campo | Dividir por vírgula no serviço do Next.js, ou separar os campos na tela |
| Cartão “Meus roteiros” | Nome e país não vêm em `ViagemSaida`. Um `GET` de destinos por item evita endpoint novo e aumenta o número de chamadas |
| Tela de dias e paradas | As rotas existem. O detalhe atual só mostra capa, resumo e descrição |
| Pesquisa de lugar no planejamento | O formulário manda texto livre. A pesquisa pronta não está ligada a nenhum campo |
| Tema do rascunho gerado | A geração não consulta o Google e não publica a proposta. A pessoa precisa ver que o resultado é rascunho |
| Executar alteração do assistente | Feito em 15 de novembro de 2026. A confirmação fica em `confirmacoes` e o botão só aparece quando `pode_executar` é verdadeiro |
| Gravar a ordem sugerida | D14 e a questão 16 seguem sem aprovação. A etapa 117 só devolve a comparação |
| Proteger as rotas privadas | Hoje elas abrem com o usuário simulado. A proteção muda esse comportamento |

Até a aprovação deste plano, o frontend continua com os mocks e a API continua sem cliente.

## 11. Validação do formulário de destinos em 12 de novembro de 2026

Esta seção registra a inspeção da Parte 4 em 12 de novembro de 2026. Naquela data o contrato ainda não gravava país, cidade nem dias. A seção 12 descreve o que o backend passou a aceitar em 13 de novembro. O guia operacional do frontend está em `ViaGen-FrontEnd/docs/integracao-frontend.md`. Os itens 7 e 8 da seção 8 e a pendência “vários destinos no mesmo campo” descrevem a auditoria de 7 de novembro. O formulário atual já separa os destinos em blocos.

### Formulário

`/planejar` abre com um único destino vazio. País, cidade e dias começam vazios. A cidade fica desabilitada até um país ser escolhido na lista. O botão Adicionar destino permanece disponível. Cada bloco tem a própria chave. Adicionar não copia valores. Remover o único destino é recusado. Depois de uma remoção, a numeração visível segue a nova posição e os dados restantes permanecem na chave de cada bloco.

### Dados de cada destino

| Campo da tela | Onde fica | O que o `POST` do destino envia |
| --- | --- | --- |
| País selecionado | Estado do bloco. Só o rótulo. O identificador da sugestão é descartado | Não entra |
| Cidade selecionada | Estado do bloco e `nomeDestino` | `nome_destino` |
| Dias de permanência | Estado do bloco | Não entra |
| `idLugar` | Permanece vazio na seleção da cidade | Omitido |

`CadastroDeDestino` continua com `nome_destino` e, se houver, `id_lugar`. A tabela `destinos` não tem país, cidade nem dias. A quantidade de dias da viagem, em `quantidade_de_dias`, é o campo geral da seção “Quando e com quem?”. Ela não é a soma dos dias dos destinos.

Texto digitado sem escolha na lista não vale como país nem como cidade. Trocar o texto do país limpa a cidade e o nome que seria enviado. Escolher de novo o mesmo país conserva a cidade.

Os dias aceitam inteiro maior que zero. Vazio e zero mostram erro. O campo descarta o que não é dígito, então o sinal negativo e as letras não permanecem no valor. O placeholder é “Ex.: 5” e a unidade visível é “dias”.

### Pesquisa de países e cidades

Desde 12 de novembro de 2026 o backend publica as duas pesquisas. O frontend ainda não as consome: `consultarSugestoesPaises` e `consultarSugestoesCidades` continuam respondendo `{ disponivel: false, sugestoes: [] }`.

| Pesquisa | Método | Corpo | Resposta |
| --- | --- | --- | --- |
| País | `POST /paises/pesquisa` | `{"termo": "ita"}` | lista de `{"nome": "Itália", "sigla": "IT"}` |
| Cidade | `POST /cidades/pesquisa` | `{"termo": "Rom", "sigla_do_pais": "IT"}` | lista de `{"nome": "Roma", "id_google": "...", "texto": "Roma, Itália"}` |

As duas exigem o token. País vem da lista local ISO 3166-1 alpha-2, com nome em português. Cidade usa `places:autocomplete`, restrita a `(cities)` e a `includedRegionCodes` da sigla. Termo vazio ou sigla desconhecida responde `422`. Lista vazia responde `200` com `[]`. `POST /lugares/pesquisa` continua sendo a busca de estabelecimentos e não substitui estas rotas.

O campo do planejamento ainda mostra “Sugestões de países indisponíveis nesta etapa.” e a frase equivalente para cidades, porque a tela não foi ligada. Sem essa ligação, o formulário não consegue marcar país e cidade como selecionados.

O componente de autocomplete ignora resposta cujo pedido já foi substituído e só abre a lista quando o texto e o contexto ainda são os da consulta. O contexto enviado à cidade é o nome do país, não um código ISO, porque a seleção não guarda o identificador.

### Criação da viagem

1. A validação local exige partida, país, cidade e dias de cada destino, duração geral, viajantes e data.
2. `POST /api/viagens` traduz partida, `quantidade_de_dias`, viajantes, data, faixa, atrações e observações para o snake_case de `POST /usuarios/{id}/viagens`. A moeda segue `BRL`.
3. Cada destino pendente vai em um `POST /viagens/{id}/destinos`, na ordem da lista. O backend atribui `ordem_do_destino` como o maior número já gravado mais um.

### Falha parcial

Não há transação entre a viagem e os destinos, e o frontend não apaga a viagem para simular rollback. Se a viagem gravar e um destino falhar, a tela não trata o cadastro como completo. A mensagem lista os destinos que falharam e oferece o link da viagem. A tentativa seguinte reutiliza o identificador da viagem e não reenvia os destinos já salvos.

A ordem só permanece igual à da tela quando todos os `POST` daquela tentativa têm sucesso. Se um destino do meio falha e um seguinte grava, o seguinte ocupa o próximo número. Na nova tentativa, o destino que falhou entra no fim. O frontend não chama `PUT /viagens/{id}/destinos/ordem`.

### Testes desta validação

No frontend, em 12 de novembro de 2026:

| Verificação | Resultado |
| --- | --- |
| `npm test` | 113 testes passaram, 0 falharam |
| `tsc --noEmit --incremental false` | Sem erro de tipo |
| `npm run lint` | Sem aviso |
| `npm run build` | Concluiu. A rota `/planejar` entrou no build |

Os testes de destino cobrem o estado inicial, a inclusão, a remoção com nova numeração, a limpeza da cidade, a validação dos dias e a ausência de sugestões inventadas. Eles não abrem o componente no navegador e não chamam o Google. Não houve teste ao vivo do formulário, para não gerar custo de API.

### Limitações

- O backend já pesquisa países e cidades. A tela de planejamento ainda não chama essas rotas.
- Em 12 de novembro, país, identificador do país e dias de permanência não eram gravados. Desde 13 de novembro o `POST` do destino aceita esses dados; a tela ainda não os envia.
- A seleção da cidade não gera `id_lugar`.
- Falha no meio da lista pode alterar a ordem persistida na tentativa seguinte.
- Tema, viewport e alinhamento visual não foram conferidos numa sessão de navegador nesta etapa.

### Alteração de backend que precisaria de aprovação

Nenhuma foi feita.

1. **Pesquisa de países e cidades.** Implementada em 12 de novembro de 2026, sem tabela nova. `POST /paises/pesquisa` lê a lista local. `POST /cidades/pesquisa` chama `places:autocomplete`. O frontend ainda não consome as rotas.
2. **Persistir país e dias do destino.** Autorizado e feito no backend em 13 de novembro de 2026. O contrato está na seção 12. O frontend não foi alterado.
3. **Ordem depois de falha parcial.** Dá para corrigir no frontend com o `PUT /viagens/{id}/destinos/ordem` já publicado, sem mudar o contrato. Fica para a correção autorizada do formulário.

## 12. Persistência de país, cidade e permanência em 13 de novembro de 2026

O backend grava, em cada destino, os dados que o formulário já coleta. O frontend continua enviando só `nome_destino` até a etapa seguinte ser autorizada. As rotas de pesquisa de países e cidades não mudaram.

| Campo | Tipo | No `POST` e no `PATCH` | Na resposta |
| --- | --- | --- | --- |
| `nome_destino` | texto | Obrigatório no cadastro. No `PATCH`, ausente conserva e nulo é recusado | Sempre |
| `pais` | texto | Opcional. Vazio fica nulo | Nulo se o registro antigo não tiver |
| `sigla_do_pais` | duas letras | Opcional. Precisa existir no catálogo ISO local e é gravada em maiúsculas | Nulo se não houver |
| `cidade` | texto | Opcional. Não substitui `nome_destino` | Nulo se não houver |
| `id_google_cidade` | texto | Place ID externo. Não é UUID e não cria linha em `lugares` | Nulo se não houver |
| `quantidade_de_dias` | inteiro | Opcional e maior que zero. É a permanência deste destino, não a duração da viagem | Nulo se não houver |
| `id_lugar` | UUID | Opcional, só quando já existe um lugar interno | Nulo na seleção de cidade |

`POST /viagens/{id}/destinos` continua sendo o cadastro. `GET` no mesmo caminho e `GET .../destinos/{destino}` devolvem os campos. `PATCH` grava só o que veio. A ordem continua sendo calculada pelo backend. `GET /viagens/{id}` não embute a lista.

## 13. Sugestões de pontos turísticos em 14 de novembro de 2026

O backend publica o autocomplete. O frontend não foi alterado e ainda não consome a rota. `POST /paises/pesquisa` e `POST /cidades/pesquisa` permanecem como estão. `POST /lugares/pesquisa` continua a busca textual e não serve para sugerir enquanto a pessoa digita.

O fluxo da tela é o mesmo dos outros autocompletes, com a cidade já escolhida:

1. A pessoa escolhe o país em `POST /paises/pesquisa` e a tela guarda `sigla`.
2. A pessoa escolhe a cidade em `POST /cidades/pesquisa` e a tela guarda `nome` e `id_google`.
3. No campo do ponto turístico, cada pausa na digitação envia o termo junto com esse país e essa cidade.
4. A lista abre debaixo do campo com a resposta. Não há botão de pesquisa nem Enter.

O debounce fica no frontend. Um intervalo curto, como 300 ms depois da última tecla, evita uma consulta por caractere. O backend responde a cada `POST` e não acumula sessão. Com menos de 2 caracteres, a tela não precisa chamar a rota. Se chamar com o campo vazio, a resposta é `422` e o Google não é consultado.

| | |
| --- | --- |
| Método e caminho | `POST /pontos-turisticos/pesquisa` |
| Autenticação | Bearer, o mesmo token das outras rotas autenticadas |
| Corpo | `termo`, `sigla_do_pais`, `cidade` e `id_google_cidade`, todos obrigatórios |
| Sucesso | `200` e uma lista de 0 a 5 objetos daquela cidade |
| Termo vazio, curto, só pontuação, longo, sigla desconhecida, cidade vazia, Place ID inválido ou campo extra | `422` |
| Place ID da cidade desconhecido no Google | `404` `nao_encontrado` |
| Sem token, token inválido ou expirado | `401` `nao_autenticado` |
| Chave ausente | `503` `mapas_nao_configurado` |
| Prazo esgotado | `504` `mapas_prazo` |
| Google indisponível | `503` `mapas_indisponivel` |
| Resposta inesperada do Google | `502` `mapas_resposta` |
| Limite de uso do Google | `429` `mapas_limite` |
| Credencial recusada | `503` `mapas_recusado` |

Pedido, com Brasil e Rio de Janeiro já selecionados e o termo `Pão`:

```json
{
  "termo": "Pão",
  "sigla_do_pais": "BR",
  "cidade": "Rio de Janeiro",
  "id_google_cidade": "ChIJrio"
}
```

`id_google_cidade` é o `id_google` devolvido por `POST /cidades/pesquisa`. O backend lê o viewport dessa cidade e restringe o autocomplete a esse retângulo e ao país. Um estabelecimento de São Paulo ou do Paraná não entra. Se nada no Rio corresponder a `Pão`, a resposta é `[]`.

Resposta:

```json
[
  {
    "nome": "Pão de Açúcar",
    "id_google": "ChIJexemplo",
    "texto": "Pão de Açúcar, Rio de Janeiro, Brasil",
    "local": "Rio de Janeiro, Brasil",
    "cidade": "Rio de Janeiro",
    "pais": "Brasil"
  }
]
```

| Campo | Obrigatório | Uso na tela |
| --- | --- | --- |
| `nome` | sim | Título da sugestão. É o nome do ponto, não o UUID interno |
| `id_google` | sim | Place ID do Google. Guardar na seleção. Não enviar como `lugares.id` |
| `texto` | não | Descrição completa. Usar se `local` vier nulo |
| `local` | não | Linha secundária, em geral cidade e país |
| `cidade` | não | Preencher só quando a linha é exatamente cidade e país |
| `pais` | não | País em português, quando o Google o colocou no fim da linha e ele existe no catálogo |

Lista vazia é `200` com `[]`. A seleção guarda o objeto escolhido no estado da tela. Esta rota não cria registro. `POST /lugares/selecao` continua sendo o caminho que grava um lugar, e não deve ser chamado só porque uma sugestão foi escolhida.

A consulta pede ao Google os tipos primários `tourist_attraction`, `museum`, `park`, `historical_landmark` e `point_of_interest`, em `pt-BR`, dentro do retângulo da cidade e do país. O idioma e o token seguem o padrão de `POST /cidades/pesquisa`. A chave do Google permanece no backend.

## 14. Geração ao concluir o questionário em 15 de novembro de 2026

O botão manual pode continuar chamando a mesma rota. O fluxo novo não precisa de outro endpoint.

1. `POST /usuarios/{id}/viagens` grava o questionário: partida, dias, viajantes, data, faixa, `orcamento_por_pessoa` quando a faixa for `personalizado`, atrações e observações.
2. `POST /viagens/{id}/destinos`, um destino por requisição, com país, cidade, permanência, Place ID da cidade e os pontos turísticos escolhidos para aquele destino.
3. `POST /viagens/{id}/geracoes/roteiro`, sem corpo, logo depois dos destinos. A geração lê o que está no banco: país, cidade, permanência, pontos e orçamento por pessoa. Sem destino, a resposta vem `bloqueada` com `contexto_insuficiente` e não chama o modelo. Permanência informada cuja soma não fecha a duração volta `bloqueada` com `permanencia_incoerente`.
4. A resposta `201` traz `geracao.status_geracao`. `concluida` inclui `proposta` e `dias`. `falhou` e `bloqueada` trazem `codigo_erro` e não publicam proposta. `em_andamento` significa que já existe uma tentativa dentro do prazo: usar o `id` devolvido e consultar `GET /viagens/{id}/geracoes/{id_da_geracao}` ou a lista `GET /viagens/{id}/geracoes`. Não disparar outro `POST` enquanto esse estado durar.
5. A proposta gerada fica `rascunho` e `atual` falso. A tela mostra esse rascunho pelo id da resposta, não por `GET .../propostas/atual`.
6. Depois de `falhou` ou `bloqueada`, um novo `POST .../geracoes/roteiro` é a nova tentativa. Uma tentativa que ficou `em_andamento` além da janela de geração em curso (480 s por padrão: prazo da OpenAI + 300 s) passa a `falhou` com `tentativa_interrompida` quando a próxima `POST` começa. **A leitura aplica a mesma regra (Lote G, R4):** `GET /viagens/{id}/geracoes` e `GET /viagens/{id}/geracoes/{id_da_geracao}` já devolvem `status_geracao = "falhou"` e `codigo_erro = "tentativa_interrompida"` para uma geração inicial (`planejamento_inicial`) aberta (`pendente`/`em_andamento`) há mais que a janela. A leitura só apresenta, não grava; o FE deve tratar esse retorno como falha e oferecer **Gerar**. O `data_fim` pode vir nulo nesse caso. Se uma geração muito lenta terminar depois disso, ela grava `concluida` mesmo assim (limitação do §7 de `docs/limites.md`). **Cota (O6):** uma `POST` que apenas devolve a geração já em curso (`201` com `em_andamento`) **não gasta** o uso diário de geração.
7. A conversa continua uma por viagem. `GET /viagens/{id}/conversa` devolve `null` até o primeiro turno. `POST /viagens/{id}/assistente` cria a conversa se ela não existir. Não há mensagem inicial inventada.
8. No turno, o assistente lê o mesmo contexto, agora com permanência, pontos e orçamento por pessoa, e, se não houver proposta vigente, os dias e as paradas do rascunho. As instruções do assistente não mudaram. O plano de alteração continua sem execução.

A requisição de geração permanece aberta até o modelo responder. As questões 7 e 23 continuam sem decidir uma fila. O acompanhamento por `GET` serve para a segunda chamada e para retomar a tela com o id já conhecido.

## 15. Persistência do questionário em 15 de novembro de 2026

O formulário envia o que coleta. O rascunho `viagen-rascunho-planejamento` continua na sessão para a navegação e para uma falha de comunicação. Ele deixa de ser o único lugar dos pontos e do meio de locomoção depois que o cadastro termina.

**Obsoleto desde 18 de novembro de 2026 (Tarefa 9).** `meio_de_locomocao` e `evitar_pedagios` deixaram de ser configuração da viagem. `POST` e `PATCH /viagens` ainda os aceitam, com qualquer valor, para não devolver `422` a cliente antigo, mas **ignoram** os dois: não gravam, não validam e não devolvem. `ViagemSaida` (`GET /viagens/{id}`, lista, `POST`, `PATCH`) não traz mais os dois campos. O front não deve enviá-los nem exibi-los, e deve aceitar registros antigos sem eles. As colunas continuam no banco, sem uso, e não há migration. O corpo de `.../trajetos/calculo` e `.../trajetos/trecho` também aceita e ignora `transporte`, `evitar_pedagios` e `partida`. O deslocamento é **sempre de carro**; viagem antiga com meio nulo, `indeciso`, `moto` ou qualquer outro código passa a calcular em carro (antes respondia `422 calculo_recusado`). O assistente também só mede em carro.

Cada `POST /viagens/{id}/destinos` envia, além de `nome_destino`:

| Campo da tela | Campo da API |
| --- | --- |
| Nome do país | `pais` |
| Sigla ISO | `sigla_do_pais` |
| Nome da cidade | `cidade` e `nome_destino` |
| Place ID da cidade | `id_google_cidade` |
| Dias de permanência | `quantidade_de_dias` |
| Pontos escolhidos | `pontos`, com `nome`, `id_google` e, quando a sugestão os trouxe, `texto`, `local`, `cidade` e `pais` |

A ordem dos destinos continua sendo a ordem dos `POST` bem-sucedidos. Um destino que falha não entra em `chavesDestinosSalvos` e é reenviado na tentativa seguinte. Destino já salvo não é reenviado. A viagem já criada também não é recriada: o meio gravado no primeiro `POST` permanece. O Place ID não vai em `id_lugar`. A seleção não chama `POST /lugares/selecao`.

`GET /viagens/{id}/destinos` devolve os mesmos campos e `pontos`. Destino antigo volta com os campos novos nulos e `pontos` vazio. A página do roteiro continua mostrando o país ligado ao lugar interno, quando esse lugar existe.

## 16. Confirmação única da alteração do assistente em 17 de novembro de 2026

A confirmação é um componente só: o cartão do plano. O texto do assistente nunca pede confirmação.

| Item | Contrato |
| --- | --- |
| Fala do turno com alteração preparada | Desde a Tarefa 10 (B1): frase fixa + o resumo legível do que foi proposto + "Nada foi aplicado ainda." Ex.: "Preparei esta alteração para o seu roteiro. Retirar Mercado do dia 1. Nada foi aplicado ainda." É o que fica no histórico (o modelo passa a saber qual alteração estava pendente). O `resumo` também aparece no cartão: a interface pode esconder a repetição. Nunca é texto livre do modelo. Sem pergunta, sem "confirme" |
| Turno recusado ou pedindo esclarecimento | A fala é o `resumo` da recusa. Não fala em "proposta" nem oferece confirmar |
| `sugestoes` | O backend remove, em todos os turnos, sugestão que peça ou ofereça confirmar/aplicar a alteração ("Confirmar a mudança", "Confirmar o novo horário", "Confirmo", "tem certeza", "pode/posso aplicar"). "Confirmar horário de funcionamento do museu" fica. Em turno de alteração saem também os chips com "propor/proposta" e os que recomeçam a mesma operação (a recusada ou a do cartão); nome interno de campo nunca vai em chip |
| Pendentes | Todo novo pedido de alteração, inclusive o recusado ou que vira esclarecimento, cancela as pendentes anteriores da viagem. "sim" digitado e perguntas não cancelam |
| `avisos` e `informacoes_ausentes` | Em turno de alteração o backend não repassa os avisos do modelo (o plano traz só os determinísticos). Com cartão (`pode_executar`), `informacoes_ausentes` vem vazio e sugestões que pedem informação ("Indicar o dia…") saem. Nos demais turnos, aviso que cita o backend é removido |
| Aviso de rota não calculada | Só aparece quando a pessoa pediu rota, caminho, trajeto, deslocamento ou otimização junto da alteração. Com cartão ele vai em `avisos` (a fala fica exatamente a frase fixa); em turno recusado vai no fim da fala |
| Plano com `pode_executar` | Traz, além dos campos anteriores, `pergunta_de_confirmacao` ("Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?") e `expira_em` (ISO 8601). Os dois são aditivos e nulos nos demais planos |
| Botões | Confirmar alterações: `POST /viagens/{id}/confirmacoes/{id}/execucao`. Cancelar: `POST .../cancelamento`. Os dois sem corpo |
| Uma só pendente | Gravar uma alteração cancela, na mesma transação, as pendentes anteriores da conta nessa viagem. Nunca há dois cartões |
| Validade | `VIAGEN_CONFIRMACAO_MINUTOS` (padrão 30), contada de `data_criacao`. A listagem `GET /viagens/{id}/confirmacoes` oculta as expiradas e as obsoletas |
| "sim", "confirmo", "pode aplicar" digitados | Não executam e não criam cartão. Com pendente válida: "Para aplicar, use o botão Confirmar alterações no cartão. Para desistir, use Cancelar." (`plano.codigo` `confirmacao_pendente`). Sem pendente: "Não há nenhuma alteração aguardando confirmação." (`confirmacao_insuficiente`). Sem sugestões |

O `409` mantém `codigo` `execucao_recusada` e a `mensagem`, e ganha `motivo` (aditivo):

| `motivo` | Quando |
| --- | --- |
| `ja_executada` | A alteração já foi executada. Repetir o pedido não grava de novo |
| `cancelada` | A alteração foi cancelada |
| `expirada` | Passou a validade. Cancelar uma expirada continua permitido |
| `roteiro_mudou` | O roteiro mudou depois do plano |
| `proposta_trocada` | A proposta exibida não é mais a do plano |
| `cronologia` | O resultado ficaria fora da ordem cronológica do dia |
| `horario_invalido` | O horário final não é depois do inicial |
| `horario`, `ordem`, `parada`, `dia`, `cidade`, `lugar`, `invalida` | Demais recusas da execução |

Horário pedido: "das X às Y" vale como início X e fim Y mesmo se o modelo devolver outro fim. Fim igual ao início vira esclarecimento (`plano.codigo` `horario_invalido`) e a execução recusa com o mesmo motivo. Fim **antes** do início (atividade que passa da meia-noite, como "balada das 23h às 3h") vira o esclarecimento `atividade_cruza_meia_noite`, só nessa operação (ver seção 18).

## 17. Tipo e conteúdo da atividade, local confirmado e nova tentativa em 18 de novembro de 2026 (Tarefa 9)

**Contrato da parada (aditivo; todos opcionais e nulos nas paradas anteriores).** `ParadaSaida` (`GET/POST/PATCH .../paradas`) e `ParadaGerada` (resposta da geração) ganham:

| Campo | Tipo | Significado |
| --- | --- | --- |
| `tipo_da_parada` | `"atracao"`, `"restaurante"`, `"hospedagem"`, `"deslocamento"`, `"chegada"`, `"livre"` ou `null` | Que tipo de etapa é. `null` = parada antiga ou criada pelo assistente |
| `atividade_principal` | texto ou `null` | O que a pessoa fará, em uma frase. É o protagonista do card |
| `descricao` | texto ou `null` | Explicação específica do local |
| `destaques` | lista de textos ou `null` | O que vale conhecer. Até 8 na API; a IA gera até 4 |
| `dicas` | lista de textos ou `null` | Como aproveitar. Até 6 na API; a IA gera até 3 |

`CadastroDeParada` e `AtualizacaoDeParada` aceitam os mesmos campos (limites: 200 e 2000 caracteres nos dois textos, 200 e 300 por item). Na atualização, campo ausente conserva e `null` apaga. O objeto `lugar` continua o que já existia (`id_lugar` + consulta do lugar); não foi alterado.

**Regras de exibição.**
- Parada antiga (os cinco campos nulos): usar o card atual (nome + `comentario`).
- `tipo_da_parada` em `atracao`, `restaurante` ou `hospedagem` com `id_lugar` nulo: mostrar o selo **"Local não confirmado"**, sem marcador e fora da rota do Google Maps.
- `deslocamento`, `chegada` e `livre` nunca têm marcador falso; mostrar o lugar só se existir.
- `comentario` continua começando com "Estimativa de planejamento" nas paradas geradas.

**O que a geração faz agora** (`POST /viagens/{id}/geracoes/roteiro`):
1. A OpenAI devolve cada parada com tipo, atividade principal, descrição, destaques e dicas. Almoço e jantar são `restaurante` com estabelecimento concreto; o 1º dia de cada cidade traz uma `hospedagem` concreta.
2. O texto passa por um verificador no backend: trecho com preço, telefone, CEP, nota ou site é **omitido** (a resposta traz um aviso), e o excesso de tamanho é encurtado.
3. O backend confere cada atividade `atracao`/`restaurante`/`hospedagem` no Google Places: o lugar só é associado se o nome combina, a cidade combina, o resultado é único **e o Google o classifica no tipo pedido** (restaurante, hospedagem, atração). Nome parecido não basta, e nada é associado por proximidade.
4. **Uma** nova tentativa: as atividades não confirmadas (no máximo 8) voltam à OpenAI numa segunda chamada, com o mesmo horário. Se a nova sugestão também não for confirmada, a atividade fica **como estava, sem lugar**.
5. Falha ou cota do Google não são engolidas: a resposta traz em `avisos` o texto "O limite de consultas ao mapa foi atingido…" ou "O mapa não respondeu a todas as consultas…" e, ao final, "N atividade(s) ficaram sem local confirmado e aparecem como "Local não confirmado"". Nesses casos não há segunda chamada à OpenAI.
**Tempo máximo do `POST /viagens/{id}/geracoes/roteiro` (correção A2/R2): 280 s.** O `POST` continua síncrono e agora tem um teto conhecido (`app/ia/orcamento.py`): 1ª chamada à OpenAI até 180 s; associação ao Google com prazo de 60 s (depois dele não há consulta nova, e a resposta traz aviso); a 2ª tentativa **só começa** se o tempo já gasto + 60 s (2ª chamada) + 60 s (associação das substitutas) couber em 250 s (ou seja, só se já tiverem passado no máximo 130 s), senão a resposta traz o aviso "O tempo da geração não deixou espaço…" e não há 2ª chamada; mais 30 s de margem (consulta ao Google em voo e gravação). Logo `TEMPO_MAXIMO_DO_POST_DE_GERACAO = 250 + 30 = 280 s`. **Por que 280 s e não mais:** o `fetch` do Node usado pelo BFF corta a resposta aos 300 s (`UND_ERR_HEADERS_TIMEOUT`, confirmado pela sonda `etapas/sonda-r2-headers-timeout.mjs`), qualquer que seja o prazo configurado; o teto do BE precisa ficar abaixo disso. No pior caso de configuração padrão (OpenAI 180 s + associação 60 s = 240 s) a 2ª tentativa é **pulada** com aviso, e o POST termina em até 240 + 30 = 270 s. **Avisos do modelo filtrados:** os avisos, as informações ausentes e as ressalvas escritos pelo modelo passam por `app/ia/avisos.py`: caem as frases que citam termo interno (backend, Google Places, API, JSON…), as que descrevem o processo ("sujeito à validação", "confirmação posterior"), `validação`/`servidor`/`token` só junto de contexto técnico (backend, API, JSON, Places) e os fragmentos soltos (uma palavra, ou sem pontuação final e com menos de 4 palavras); frase curta completa passa; o prompt pede linguagem simples ao viajante. Os avisos do sistema não são filtrados. **Ordem dos `avisos` (R1):** os avisos do sistema (mapa, cota, tempo, texto omitido, "N atividade(s) ficaram sem local…") vêm **antes** dos avisos do modelo em `resposta.avisos`, para não serem cortados pelo limite de exibição do Frontend.

**Prazos no Frontend: BFF `geracao` 290 s, nginx 295 s, navegador 305 s** (todos acima de 280 s e o BFF abaixo dos 300 s do `fetch`). O teto vale com `VIAGEN_OPENAI_TIMEOUT` até 180 s (padrão); com valor maior a 1ª chamada sozinha pode passar disso e o prazo do BFF precisa acompanhar. A segunda chamada fica registrada como a chamada 2 da geração (`motivo = corrigir_roteiro`).

**Regras de segurança do lugar (correção A1).** `chegada`, `deslocamento` e `livre` nunca guardam `id_lugar` (descartado na geração e na alteração), e uma atividade com tipo nunca é ligada ao lugar da cidade da viagem nem a outro lugar só por o nome conter o da cidade ("Chegada a Lisboa", "Hotel Lisboa Plaza"): só a identificação por tipo no Google Places liga o lugar. **Verificador de texto:** além de valor, telefone, CEP, nota e site, omite horário e dias de funcionamento afirmados ("abre às segundas", "fecha aos domingos"), ano/data e preço sem número ("gratuito", "barato"); frase com negação ("horários não verificados") passa. O `comentario` também é verificado (vira só "Estimativa de planejamento." se trouxer dado); a `atividade_principal` ausente, longa ou com dado cai para o nome da parada em vez de bloquear a geração.

**Saneamento por parada (defeito `destino_extra`, 18/11/2026).** Antes, uma única parada com cidade fora das cidades da viagem (por exemplo Canela para um destino Gramado) derrubava a geração paga inteira (`bloqueada`, `destino_extra`). Agora o backend **retira só essa parada** e a geração conclui: o `avisos` traz "N atividade(s) sugeridas pela IA foram retiradas do roteiro por estarem fora da cidade do destino ou com horário inválido." (aviso do sistema, antes dos do modelo). Se a parada tinha tipo e o destino do dia é conhecido, ela vira **vaga da 2ª tentativa** (mesmo horário, cidade do destino, sujeita ao orçamento de 250 s); se a sugestão nova não for confirmada pelo Google, nada é criado (sem marcador, sem local inventado) e o aviso permanece. Cidade vizinha continua proibida. Também deixam de bloquear a geração inteira: horário ausente ou sobreposto em uma parada (a parada sai), comentário sem "Estimativa de planejamento" (corrigido) e parada **sem tipo** (sai, sem vaga: sem tipo o Google não poderia confirmá-la e ela seria associada só por nome). Todos os motivos contam num limite único de 1/3 das paradas. Depois de qualquer retirada ou recuperação, a **ordem de cada dia é renumerada 1..n na sequência do horário** (sem lacuna, o cálculo de trecho não dá 409); a vaga da 2ª tentativa só nasce se o horário não colidir com uma parada mantida; um ponto turístico escolhido que for retirado vira aviso `ponto_nao_incluido` em vez de bloquear a geração. Um dia pode terminar com uma única parada (o aviso do sistema explica). **Continuam bloqueando** (estrutural): mais de 1/3 das paradas com defeito, dia que ficaria sem paradas ou com menos de 2 na resposta do modelo, destino sem nenhuma parada, ponto escolhido omitido sem aviso.

**PATCH manual (M7).** `PATCH .../paradas/{id}` que **muda `nome_da_parada` ou `id_lugar`** limpa `atividade_principal`, `descricao`, `destaques`, `dicas` **e `comentario`** que não vierem no mesmo pedido (descreviam o local anterior; R3). `tipo_da_parada` fica. Mudar só horário, ordem ou comentário não limpa nada.

**Assistente.** Substituir ou adicionar atividade pelo assistente **limpa** o conteúdo do local antigo (atividade, descrição, destaques, dicas e comentário). Na **substituição o `tipo_da_parada` é herdado** da atividade trocada (hotel por hotel continua exigindo que o Google o classifique como hospedagem). Se a primeira confirmação falha por causa do tipo (hotel trocado por balada, por exemplo), o tipo é limpo e há **uma** nova tentativa pela regra de parada sem tipo (pesquisa por nome, mesma cidade, resultado único); se o Google falhou ou a cota acabou, não há nova tentativa. Sem confirmação, fica "Local não confirmado", nunca marcador por semelhança (Tarefa 10, B1/M6). A atividade **adicionada** nasce sem tipo e sem esses textos (a operação confirmada não os carrega: `confirmacoes` não tem colunas para eles). Depois de confirmar, o backend tenta identificar o lugar da atividade nova ou trocada; se não confirmar, a mensagem do resultado cita o nome. Mover, trocar horário e remover outra atividade preservam o conteúdo das demais.


## 18. Assistente: esclarecimento, recomendações e memória em 18 de novembro de 2026 (Tarefa 10, etapa B1)

Tudo abaixo é **aditivo** ou muda só texto. Sem migration.

> Atualização B2 (seção 19): a verificação por "estabelecimentos declarados" foi substituída por referência estruturada a candidatos do servidor e checagem conservadora do texto; o `place_id` do candidato vai dentro do plano e só vira `Lugar` do catálogo na execução (seção 21).

| Tema | Contrato |
| --- | --- |
| `plano.pergunta` e `plano.opcoes` (novos) | Em plano de esclarecimento (`classificacao` `esclarecimento`), o backend monta uma **pergunta objetiva** a partir do que falta e do roteiro: "Mais de uma atividade combina com “Museu”. Qual delas? 1. Museu de Arte (dia 1, 09:00); 2. …". `opcoes` traz as alternativas (atividades ou dias possíveis), vazia quando não há lista. O `resumo` (e a fala do turno) é a própria pergunta seguida de "Nenhuma alteração foi executada." Nulos nos demais planos. `informacoes_ausentes` segue levando o código |
| Códigos de esclarecimento | Os de antes mais `atividade_cruza_meia_noite`. Fim antes do início não derruba mais a resposta inteira (antes virava "Tente de novo em instantes"): só essa operação é recusada, com a pergunta do ajuste (terminar até 23:59 ou dividir em duas atividades) |
| Recomendações | A pesquisa do assistente aceita as categorias `restaurante`, `cafeteria`, `bar`, `balada`, `museu`, `parque`, `compras`, `hospedagem`, `ponto_turistico`, `atracao`, `atividade` e `outros` (as quatro últimas antigas continuam). Desde a B4.4 o `includedType` do Places **não é mais enviado**: o servidor filtra o resultado por família de tipos da categoria (`museu` aceita `art_museum`, `bar` aceita `pub`/`wine_bar`, hotel só em `hospedagem`); busca por nome de lugar não é filtrada; `atividade`, `atracao`, `ponto_turistico` e `outros` não filtram por tipo. Nenhuma mudança de contrato (mesmos campos e valores). A mesma lista vale para `categoria` em `POST /lugares/pesquisa` (aditivo) |
| Onde se pesquisa | Cidade citada no texto, depois a cidade do dia pedido, depois o primeiro destino. Com coordenadas nas atividades do dia, a busca usa o centro do dia e um raio de 2 a 15 km (nunca inventa ponto) |
| Texto da recomendação | Lista numerada do que o Google devolveu: nome, categoria e endereço. Sem nota, preço ou horário: a máscara paga não mudou e o uso desses campos aguarda decisão da responsável. O `place_id` fica no servidor (memória do processo, 30 minutos, por conta e viagem) e **não vai à OpenAI nem ao cliente** |
| Estabelecimento no texto livre | O texto do modelo só é publicado se todo estabelecimento que ele nomeia constar do roteiro, do contexto ou de uma pesquisa desta conversa. Caso contrário a fala vira uma resposta genérica sem nomes ("Diga o tipo de lugar…") e `avisos` traz "Nomes de estabelecimentos não conferidos no mapa foram retirados desta resposta." Limite: depende de o modelo declarar os nomes (campo interno `estabelecimentos_citados`) |
| Inclusão/substituição por lugar pesquisado | O nome que bate com um candidato da pesquisa vale com o nome e o país devolvidos pelo mapa, e o aviso do plano diz que o lugar "veio da pesquisa no mapa". Nome que não veio de pesquisa nem do catálogo avisa que "será conferido no mapa depois da confirmação e pode ficar como local não confirmado" |
| Memória | O modelo recebe o resumo das últimas 5 alterações (pendente, expirada, executada ou cancelada) e as recomendações numeradas, sem identificadores. A fala persistida de uma alteração preparada inclui o resumo (seção 16). A fala de execução (`POST .../execucao`) passa a incluir, na conversa gravada, o desfecho do mapa e dos deslocamentos que antes só vinha na resposta |
| Reenvio | Reenviar o mesmo texto quando o turno anterior falhou (a última fala é da pessoa, sem resposta) **reaproveita** a fala: `mensagem_do_usuario.id` é o da primeira tentativa e a conversa não duplica a fala |
| Mensagens | "Há mais de um dia. Informe numero_do_dia" (que virava "Reformule o que deseja alterar") agora é "A viagem tem mais de um dia. Diga de qual dia você quer saber." O texto de segurança passou a "Não consegui montar uma resposta clara para esta mensagem. Pode reformular ou dar mais detalhes do que você precisa?" |
| Cidade | Plano e confirmação usam a mesma regra de cidade (inclui a cidade dos pontos escolhidos): um plano validado não recebe mais `409` `cidade` por divergência |
| Custo | `chamadas_ia` guarda tokens de entrada, reaproveitados e de saída por chamada; o log `viagen.ia` repete essas contagens (sem texto). `custo_dolar` continua nulo: não há tabela de preços confiável no projeto |


## 19. Assistente com ferramentas em 18 de novembro de 2026 (Tarefa 10, etapa B2)

O turno do assistente passa a ser **uma conversa com ferramentas**: o modelo entende a intenção, pede ferramentas (pesquisar lugares, ver detalhes, propor uma alteração) e o backend as executa e valida. A classificação prévia em duas chamadas deixa de ser o caminho padrão (continua disponível com `VIAGEN_ASSISTENTE_MODO=legado`, só como chave de retorno). A rota e o corpo não mudam: `POST /viagens/{id}/assistente` com `{"texto"}`. Tudo abaixo é **aditivo**.

| Campo novo em `TurnoDoAssistenteSaida` | Contrato |
| --- | --- |
| `intencao` | `pergunta`, `recomendacao`, `alteracao`, `informacao_nova` ou `esclarecimento`. O servidor corrige a intenção quando o fato a contradiz (diz `alteracao` e nada foi preparado → `esclarecimento`; diz `recomendacao` sem lugar verificado → `pergunta`). Nula no modo legado |
| `lugares` | Lista de `LugarRecomendado` (`numero`, `nome`, `endereco`, `categoria`, `avaliacao`, `quantidade_de_avaliacoes`, `faixa_de_preco`, `horarios`, `motivo`). Só dados do Google; campo que a API não trouxe vem nulo ou vazio (nada é inferido). `horarios` só vem se a pessoa pediu o horário. **Sem `place_id`.** `numero` é a posição na lista que a pessoa vê ("a opção 2"). A fala também traz a lista em texto numerado |

Exemplo de resposta para "Gostaria de curtir a noite em baladas que você pode me recomendar" (recortado):

```json
{
  "mensagem_do_assistente": {
    "texto_da_mensagem": "Separei duas opções para a noite.\n\n1. Casa Azul (Casa noturna) — Rua do Pelô, 10\n   nota 4,6 (1234 avaliações) · preço moderado ($$)\n   Horário de funcionamento: segunda-feira: 22:00–05:00\n   Por quê: Casa noturna bem avaliada\n2. Clube Verde (Casa noturna) — Av. Sete, 20"
  },
  "intencao": "recomendacao",
  "lugares": [
    {"numero": 1, "nome": "Casa Azul", "endereco": "Rua do Pelô, 10", "categoria": "Casa noturna",
     "avaliacao": 4.6, "quantidade_de_avaliacoes": 1234, "faixa_de_preco": "moderado ($$)",
     "horarios": ["segunda-feira: 22:00–05:00"], "motivo": "Casa noturna bem avaliada"},
    {"numero": 2, "nome": "Clube Verde", "endereco": "Av. Sete, 20", "categoria": "Casa noturna",
     "avaliacao": null, "quantidade_de_avaliacoes": null, "faixa_de_preco": null, "horarios": [], "motivo": null}
  ],
  "sugestoes": [],
  "plano": {"classificacao": "sugestao", "situacao": "ausente", "pode_executar": false, "executada": false, "...": "..."}
}
```

Regras que a interface pode assumir:

- **Estabelecimento só vem do mapa.** O nome de cada lugar recomendado é escrito pelo servidor a partir do candidato pesquisado. O texto livre do modelo passa por uma checagem de nome próprio: se citar um nome que o servidor não conhece, a fala vira uma resposta genérica sem nomes e `avisos` traz "Nomes de estabelecimentos não conferidos no mapa foram retirados desta resposta." A checagem é conservadora e pode barrar um nome legítimo que o servidor não conhece.
- **Nada de "feito".** Sem cartão (`plano.pode_executar` falso), um texto que declare que algo foi adicionado, removido ou alterado é trocado por "Ainda não alterei o seu roteiro…" e `avisos` traz "Nenhuma alteração foi preparada ou aplicada neste turno." Com cartão, a fala é a frase fixa com o resumo (seção 16).
- **"Adicione a opção 2".** O modelo resolve por `r2`; o servidor guarda os dados do candidato (incl. o `place_id`) no plano e, **só quando a pessoa confirma**, cria ou reaproveita o lugar no catálogo e liga a parada a ele, sem buscar de novo por nome. Se a lista saiu da memória (30 minutos, outro processo, conversa excluída), o assistente pergunta qual é a opção.
- **Reparo e esclarecimento.** O resultado da validação volta ao modelo, que corrige o pedido ou pergunta. A pergunta de esclarecimento é a do backend (`plano.pergunta`, `plano.opcoes`), nunca texto livre.
- **"sim" digitado** não chega ao modelo, não executa e não cria cartão. A confirmação continua sendo o botão.
- **Tetos por turno:** até 4 chamadas ao modelo (a última não admite ferramenta), 6 ferramentas e 2 pesquisas no mapa. `sugestoes` vem sempre vazia nesse modo.
- Uma operação por plano (o plano composto é a etapa B3, com migration).
- Nota, número de avaliações, faixa de preço e horário vêm da pesquisa do assistente, que agora usa uma máscara própria (sem telefone, site e foto). Ver `docs/integracao-google-maps.md`.


## 20. Assistente: plano composto e instruções em 18 de novembro de 2026 (Tarefa 10, etapa B3)

Um plano passa a poder ter **várias operações, uma só confirmação e execução atômica** (tudo ou nada). O modelo pede por `propor_alteracao(operacoes[])` (1 a 8); o backend valida cada operação sobre o estado resultante da anterior e só então mostra o cartão. Tudo é **aditivo**; a confirmação, o hash de estado, o `FOR UPDATE` e o `409` são os de sempre.

| Item | Contrato |
| --- | --- |
| `plano.operacoes` | Lista com N itens (até 8). Cada item traz o seu `explicacao` legível, com o motivo quando é uma mudança decorrente (ex.: "Mover Parque do dia 1 para o dia 2 (não cabe depois da chegada às 15:00; vai para o dia 2 no mesmo horário)."). O cartão deve listar todos |
| `plano.tipo_do_plano` (novo) | Só em plano de várias operações ou montado por instrução: `ajustar_chegada`, `deslocar_a_partir_de`, `ajustar_ritmo` ou `plano_composto`. Nulo no plano de uma operação |
| `plano.resumo` | Cabeçalho + as operações numeradas ("Ajustar o dia 1 para a chegada às 15:00, com 60 minutos de folga. 1. …; 2. …") |
| `plano.impactos` | Inclui "São N mudanças aplicadas juntas: se alguma não puder ser feita na confirmação, nenhuma é aplicada." |
| Execução | `POST …/confirmacoes/{id}/execucao` sem mudança. Uma recusa em qualquer operação responde `409` (mesmos `motivo`) e nada é gravado. O `ResultadoDaExecucao.plano.operacoes` traz as N operações; a fala gravada é uma só para o plano |
| Confirmação antiga | Uma operação, nas colunas de sempre: continua igual |
| Recusa | Plano recusado volta como pergunta (`plano.pergunta`, `plano.opcoes`); em várias operações a pergunta diz "No pedido 2 de 3: …" |

**Instruções** (o modelo as pede; o servidor as expande em operações simples e mostra cada uma no cartão; nada é apagado fora do cartão):

- `ajustar_chegada` ("meu voo chega às 15h no dia 1"): a atividade de chegada passa para o horário de chegada; hospedagem e deslocamento nunca são retirados (começam depois da chegada mais a folga, padrão 60 min); a atividade em andamento é encurtada (mínimo 30 min); **Tarefa 11 (D1):** o servidor reorganiza só o dia citado. Se alguma atividade não couber depois da chegada e houver dia seguinte, devolve a pergunta `chegada_atividade_nao_cabe` (opções "Retirar do roteiro", "Passar para o dia N", "Manter e ajustar a chegada"); só depois da escolha (`se_nao_couber` = `retirar` ou `passar_para_dia`) prepara o cartão, com o motivo. Sem dia seguinte, retira com o motivo. Nunca move atividade de dia por conta própria. Sem nada a mudar, responde que nada precisa mudar.

**Resumo estruturado (Tarefa 11, D3):** o `plano` ganha `resumo_estruturado` (`entendi`, `mudancas` ≤ 4, `afetadas`, `motivo`, `mais_mudancas`) e `resumo` passa a ser um texto curto (≤ 480 caracteres) sem lista numerada. O cliente deve usar `resumo_estruturado` e não analisar o texto. Detalhes em `tarefa11-mapa-assistente-pdf-2026-11-20/etapas/contratos.md`. A prosa do assistente sem cartão é limitada a 600 caracteres, 6 linhas e 4 itens; as recomendações trazem no máximo 4 lugares.

**Escopo e viabilidade (Tarefa 11, D2/D4):** o plano não altera dia nem retira/troca atividade que a mensagem não citou (código `escopo_nao_pedido`, vira pergunta). Atividade em cidade fora da viagem é recusada com `inviavel_geografico` (resposta curta com alternativas); cidade da viagem mas fora do dia entra como aviso do cartão (sem tempo de deslocamento inventado).
- `deslocar_a_partir_de`: empurra a atividade e as seguintes do dia em N minutos (positivo = mais tarde), em cascata e sem sobreposição; passar da meia-noite vira pergunta.
- `ajustar_ritmo`: **tranquilo** retira as atividades principais acima do limite por dia (padrão 3; refeições, chegada, hospedagem e deslocamento não contam e não saem), pelas indicadas pela pessoa e, no resto, pelo critério "sem lugar confirmado, depois a mais curta, depois a mais tardia", dito no cartão. **Movimentado** inclui lugares **verificados no mapa** (candidatos pesquisados) em horários livres (09:00–22:00, folga de 30 min, duração padrão 90 min); sem lugares pesquisados, o assistente oferece pesquisar.
- `adaptar_preferencias` deixou de existir como operação: o caminho legado a trata como pergunta ("mais tranquilo ou mais movimentado?"), sem cartão e sem fala de que algo foi feito.

Exemplo (recortado) para "meu voo chega às 15h no dia 1":

```json
{
  "intencao": "alteracao",
  "mensagem_do_assistente": {"texto_da_mensagem": "Preparei esta alteração para o seu roteiro. Ajustar o dia 1 para a chegada às 15:00, com 60 minutos de folga. 1. Mover Parque do dia 1 para o dia 2 (…). … Nada foi aplicado ainda."},
  "plano": {
    "classificacao": "alteracao", "situacao": "validada", "pode_executar": true, "executada": false,
    "tipo_do_plano": "ajustar_chegada", "id_da_confirmacao": "<uuid>",
    "operacoes": [
      {"tipo": "transferir_entre_dias", "nome_da_parada": "Parque", "numero_do_dia": 1, "numero_do_dia_destino": 2,
       "explicacao": "Mover Parque do dia 1 para o dia 2 (não cabe depois da chegada às 15:00; vai para o dia 2 no mesmo horário)."},
      {"tipo": "alterar_horarios", "nome_da_parada": "Chegada", "hora_de_inicio": "15:00:00", "hora_de_fim": "16:00:00",
       "explicacao": "Mudar o horário de Chegada no dia 1. Horário atual: 08:00–09:00. Horário pedido: 15:00–16:00. (a chegada é às 15:00)."}
    ],
    "resumo": "Ajustar o dia 1 para a chegada às 15:00, com 60 minutos de folga. 1. …; 2. …",
    "pergunta_de_confirmacao": "Tem certeza de que deseja aplicar essas mudanças ao seu roteiro?"
  }
}
```


## 21. Correções da B3.1 em 18 de novembro de 2026

- **Nada é gravado antes do botão.** Preparar o cartão não insere em `lugares` nem em `paradas`. Os dados do candidato verificado (incl. o `place_id`) ficam dentro da operação do plano (`confirmacoes.operacoes[].lugar_verificado`, JSONB) e **não saem na API** (o campo é excluído da resposta). A execução cria ou reaproveita o `Lugar` na mesma transação que aplica o plano; se outra conta criar o mesmo `id_google` ao mesmo tempo, o lugar existente é reaproveitado e a execução segue. Um plano com lugar de candidato é sempre gravado na forma de `operacoes` (`tipo_do_plano` `plano_composto` quando é uma operação só). O aviso do plano passou a dizer: "O lugar veio da pesquisa no mapa e só entra no catálogo quando você confirmar."; o impacto: "O lugar da pesquisa só é cadastrado no catálogo quando você confirmar."
- **Troca de parada `livre`, `chegada` ou `deslocamento` por um lugar verificado:** o lugar fica ligado e a parada deixa de ter "tipo sem lugar" (antes o `place_id` se perdia).
- **Texto do modelo:** nome de uma palavra no começo de frase ou depois de ":" ("Fulano é a melhor balada.", "Recomendo: Skye.") agora também é barrado; `avisos` e `informacoes_ausentes` do modelo passam pela mesma checagem (nome desconhecido ou "feito" saem); a detecção de "afirmou que fez" cobre mais verbos ("coloquei", "inseri", "agendei", "marquei", "já fiz", "está feito"…).
- **Prazo total do turno:** 90 s. Estourado, a rodada seguinte é a final, sem ferramenta. Se o prazo estoura sem plano, a geração fica `falhou` (`prazo_esgotado`) e a conversa recebe uma fala honesta ("Demorei mais do que o esperado… Nenhuma alteração foi feita… Pode tentar de novo?"). Se o plano (ou a pergunta) já estava decidido, o cartão é entregue normalmente.
- **Modelo de raciocínio:** entre as rodadas, TODOS os itens de saída (raciocínio cifrado, chamada de ferramenta com `id`, mensagem) voltam ao modelo, e o pedido inclui `reasoning.encrypted_content` (`OPENAI_RACIOCINIO_CIFRADO=true`, padrão; desligue só para um modelo que não raciocina). Ainda **não validado com a API real** (bateria B).
- **Modo do assistente explícito:** `VIAGEN_ASSISTENTE_MODO=ferramentas` (padrão) ou `legado`; injetar o modelo legado nos testes sem `modo="legado"` é erro. Remoção do legado proposta para 2026-12-18, depois da bateria B.
- Teto de saída por rodada: 6144 tokens (era 16384). Exceção inesperada de uma ferramenta vira erro para o modelo, não derruba o turno.


## 22. Correções da B3.2 em 18 de novembro de 2026

- **Cartão validado não dá mais 409 por dia incoerente:** um plano gravado em `operacoes` (várias operações, instrução, ou uma operação com lugar pesquisado) só é apresentado se os dias afetados terminarem em ordem cronológica, com janelas válidas e sem sobreposição. Senão volta como pergunta (`plano.codigo` `dia_incoerente`).
- **Pergunta de um plano composto:** os pedidos do plano recusado são guardados no servidor (30 min) e entregues ao modelo na resposta da pessoa; responder só com a opção clicada não perde os outros pedidos.
- **Retiradas na chegada tardia:** cada retirada traz no `explicacao` o motivo e a frase "será RETIRADA do roteiro"; o `resumo` abre com "Saem do roteiro: …" e `impactos` informa quantas.
- Prazo do turno: ~90 s mais as buscas no mapa e a rodada final (cerca de 2 min no pior caso).


## 23. Correções da B4 em 18 de novembro de 2026

- **Nunca "preparei" sem cartão:** uma fala que afirma ter preparado, feito ou deixado algo, sem `plano.pode_executar`, é trocada por "Ainda não alterei o seu roteiro…" (com recomendação: "Estas opções vieram da pesquisa no mapa. Nada foi incluído no seu roteiro ainda."). O servidor também faz uma rodada extra obrigando o modelo a chamar a ferramenta de proposta quando ele afirma algo sem tê-la chamado.
- **Só de carro:** frases que oferecem deslocamento a pé ou de transporte público são retiradas e substituídas pela frase do produto; `avisos` traz "O ViaGen só calcula deslocamento de carro.".
- **Busca por proximidade que falha** é repetida pela cidade; o texto diz que o resultado é da cidade inteira.
- **Lugar nomeado fora das opções:** o assistente pesquisa o lugar antes de propor; a pergunta de "lugar ainda não pesquisado" não traz opções.
- **Inclusão sem horário:** nunca cria parada sem horário; pergunta com as folgas reais (`plano.codigo` `inclusao_sem_horario`, `plano.opcoes` com os intervalos).
- **Reexibir uma opção ("a terceira")** mantém o número que a pessoa viu; `lugares[].numero` pode não começar em 1 nesse caso.


## Hospedagem do dia e aeroportos (Tarefa 12, etapa 1)

Tudo aditivo: cliente antigo ignora os campos novos. O contrato completo (regra R2, exemplos, retrocompatibilidade) está em
`tarefa12-hospedagem-rotas-2026-11-23/etapas/e1-contrato.md`. Migration `db/migracoes/2026-11-23-hospedagem-aeroportos-trechos.sql`.

- `GET .../roteiro-completo`: `viagem.aeroporto_de_chegada/aeroporto_de_saida` (`lugar`, `hora`, `antecedencia_*`), `hospedagens[]`,
  `paradas[].origem_da_hospedagem` (`sugerida` | `informada`, só em hospedagem; nulo no banco vale `sugerida`) e, por dia,
  `hospedagem_do_dia`, `origem_do_dia`, `destino_do_dia`, `inicio_do_dia_motivo`, `fim_do_dia_motivo`, `trecho_de_ida`,
  `trecho_de_retorno` (sem polilinha: ela não é gravada).
- `GET /viagens/{id}`: `aeroporto_de_chegada` e `aeroporto_de_saida` (só leitura; o aeroporto só entra pelo assistente).
- `POST .../trajetos/calculo` (`CalculoDoDia`): `origem_do_dia`, `destino_do_dia`, motivos, `trecho_de_ida`, `trecho_de_retorno`
  (com `polilinha`) e `avisos`. A hospedagem e o aeroporto entram na MESMA chamada de rota de cada cadeia (nenhuma requisição a mais);
  com mais de 25 atividades na cadeia o dia é medido como antes e o aviso explica.
- `GET .../acoes-de-deslocamento`: `trechos_extras_previstos` (`ida`, `retorno`).
- Assistente: operações `definir_hospedagem`, `definir_aeroporto_chegada`, `definir_aeroporto_saida` e a instrução `ajustar_saida`
  (plano `tipo_do_plano: "ajustar_saida"`; as demais viajam num `plano_composto`). Campos novos em `operacoes[]`: `hora_do_voo`,
  `antecedencia_em_minutos`, `nome_do_lugar_atual`. Códigos de pergunta novos em `plano.codigo`: `hospedagem_sem_lugar`,
  `hospedagem_invalida`, `hospedagem_ambigua`, `aeroporto_sem_dados`, `aeroporto_invalido`, `saida_sem_horario`,
  `saida_atividade_nao_cabe`, `saida_novo_horario` (todos com `pergunta` e `opcoes`, como os demais esclarecimentos);
  hotel ou aeroporto fora da viagem recusa com `inviavel_geografico`.
- Pesquisa de lugares: categoria nova `aeroporto` (`POST /lugares/pesquisa` e no assistente).

## Assistente: ação estruturada, mensagens naturais e menos perguntas (Tarefa 12, etapa 2)

Contrato completo e decisões: `tarefa12-hospedagem-rotas-2026-11-23/etapas/e2-contrato.md` (§9 traz o que mudou na implementação) e
`etapas/e2-backend.md`. **Sem migration.** Clientes antigos que só mandam `texto` continuam funcionando.

- **`POST /viagens/{id}/assistente`** aceita `texto` **ou** `acao` (exatamente um; os dois juntos ou nenhum → `422`; campo extra → `422`):
  - `{"acao": {"tipo": "incluir_lugar", "id_da_lista": "<uuid>", "numero": 2, "numero_do_dia": null}}` — clique em "incluir" de um lugar
    da lista exibida. `id_da_lista` vem de `TurnoDoAssistenteSaida.id_da_lista` do turno que mostrou a lista; `numero` é o
    `LugarRecomendado.numero` **exibido**. O servidor resolve o lugar (nenhum nome nem place_id sai do cliente).
  - `{"acao": {"tipo": "escolher_opcao", "id_da_pergunta": "<uuid>", "indice": 0, "rotulo": "Retirar do roteiro"}}` — clique numa opção de
    `plano.opcoes`. `id_da_pergunta` vem de `plano.id_da_pergunta`; `rotulo` tem de ser **igual** a `plano.opcoes[indice]`.
- **Turno de ação não grava fala de usuário**: `mensagem_do_usuario` vem **`null`** (a tela não desenha bolha de usuário), `geracao.id_mensagem`
  é `null` e o histórico (`GET .../mensagens`) só ganha a fala do assistente. A tela mostra o chip `acao_registrada.rotulo`
  ("Você escolheu: <nome>"), escrito pelo servidor; ele é só da sessão (não é persistido).
- **Campos novos na resposta** (aditivos): `acao_registrada {tipo, rotulo}` (só em turno de ação), `id_da_lista` (uuid da lista de `lugares`
  deste turno; troca a cada nova lista) e `plano.id_da_pergunta` (uuid da pergunta cujas `opcoes` a tela exibe).
- **Ação obsoleta** (lista/pergunta trocada, respondida, vencida — 30 min — ou de outro processo): `201` com fala fixa e
  `classificacao: "esclarecimento"`, **sem chamar o modelo**: "Essa lista já não está mais disponível. Quer que eu pesquise de novo?" /
  "Essa pergunta já foi respondida ou expirou. Pode me dizer de novo o que prefere?". Limite conhecido: a lista e a pergunta ficam na memória
  do processo (um worker); com vários workers a ação pode cair em outro processo e responder "obsoleta".
- **Opções aplicadas pelo servidor, sem novo turno do modelo** (E2b): "Retirar do roteiro"/"Manter…"/"Passar para o dia N" (voo que não cabe),
  a escolha de um hotel da pergunta `hospedagem_escolha`, a folga escolhida em `inclusao_sem_horario`, o consentimento de `escopo_nao_pedido`
  / `troca_nao_pedida` ("Sim, retirar X", "Trocar X") e as desistências ("Manter como está", "Não, manter como está", "Cancelar"; resposta
  fixa "Tudo bem, não alterei o seu roteiro."). O cartão (`pode_executar`) continua exigindo o botão de confirmar.
- **Hotel de uma lista de área** ("um hotel no Leblon"): `incluir_lugar` do hotel exibido vira o cartão `definir_hospedagem` **desse** hotel
  (a posição é a da lista que a tela mostrou). Mensagem digitada sem verbo ("o segundo") vira a pergunta fixa `opcao_sem_verbo` com as
  opções `["Incluir no roteiro", "Ver detalhes"]` (use `escolher_opcao`).
- **Mensagens de sucesso e cancelamento** (`POST .../execucao`, e a fala gravada): curtas, por tipo de operação — "Pronto! {nome} foi
  adicionado ao dia {n}.", "Pronto! {nome} saiu do seu roteiro.", "Pronto! {antigo} foi trocado por {novo}.", "Pronto! O horário de {nome}
  foi atualizado.", "Pronto! O dia 1 foi ajustado à sua chegada.", "Pronto! As alterações foram aplicadas ao seu roteiro." (mistura);
  cancelar: "Tudo bem, não alterei o seu roteiro." O resumo longo fica só no cartão.
- **Menos perguntas**: pedido completo e válido vira cartão direto; uma só folga no dia vira o horário da inclusão (aviso no cartão);
  "chego às Xh" com o dia já começando depois da chegada só registra a hora do voo (aviso no cartão). Continuam perguntando: hora do
  voo ausente, atividade que não cabe, cidade fora da viagem (`inviavel_geografico`), várias folgas, "sim" digitado (a confirmação é o botão).


## Remoção de "Propor ordem do dia" (Tarefa 12, etapa 3)

- **Removidos no BE:** `POST /viagens/{id}/propostas/{id}/dias/{id}/otimizacao` (agora `404`), `OtimizacaoServico` e o esquema `PropostaDeOrdem`.
- **`GET .../acoes-de-deslocamento` e `GET .../dias/{id}/acoes-de-deslocamento`:** `DisponibilidadeDoDia` **perdeu** `pode_propor`, `codigo_propor` e `segmentos_otimizaveis`. `motivo` agora só fala do cálculo de deslocamentos; `parcial` só vale quando `pode_calcular`. O FE que ainda exige `pode_propor` booleano rejeita a resposta: **o FE deve parar de ler esses campos antes/junto do deploy do BE** (decisão da Etapa 3).
- **Mantidos:** `POST .../trajetos/calculo` (e a recusa `422 acao_indisponivel` dele), `avaliar_dia`, a consulta `propor_ordem` do assistente (só leitura), `mapas/ordem.py` e `mapas/matriz.py`.
- **`GET .../roteiro-completo` (D20):** `DiaDoRoteiro.avisos` ganha, sem campo novo, "Os horários de algumas atividades deste dia se sobrepõem." quando o fim de uma atividade marcada passa do início da seguinte (aviso neutro, sem botão; recupera o que o "Propor ordem do dia" mostrava). Soma com os avisos de hospedagem/aeroporto sem duplicar.
