# ViaGen — Backend

API do planejamento de viagens do ViaGen. A pessoa cria a conta, cadastra a viagem (destinos, datas, orçamento, preferências) e recebe um roteiro dia a dia. A IA gera um rascunho e um assistente conversacional propõe alterações que só são gravadas depois de confirmadas. O Google Maps Platform identifica lugares (Places) e mede deslocamentos (Routes). A sugestão externa nunca substitui, sozinha, o que já está gravado.

O frontend (`ViaGen-FrontEnd`, Next.js) fala com esta API **pelo servidor** (BFF), não pelo navegador. O contrato por rota está em [docs/integracao-frontend.md](docs/integracao-frontend.md).

## Sumário

1. [Tecnologias](#tecnologias)
2. [Arquitetura e pastas](#arquitetura-e-pastas)
3. [Camadas e padrões](#camadas-e-padrões)
4. [Pré-requisitos e instalação](#pré-requisitos-e-instalação)
5. [Variáveis de ambiente](#variáveis-de-ambiente)
6. [Banco de dados e migrations](#banco-de-dados-e-migrations)
7. [Execução](#execução)
8. [Testes](#testes)
9. [Endpoints e módulos](#endpoints-e-módulos)
10. [Integrações externas](#integrações-externas)
11. [Segurança](#segurança)
12. [Padrões de desenvolvimento](#padrões-de-desenvolvimento)
13. [Mapa da documentação](#mapa-da-documentação)
14. [Pendências e decisões em aberto](#pendências-e-decisões-em-aberto)

## Tecnologias

Python 3.12 (`.python-version`), FastAPI, Uvicorn, SQLAlchemy 2 assíncrono com psycopg 3, PostgreSQL, Pydantic / pydantic-settings, PyJWT (HS256), pwdlib com Argon2, SDK `openai` e `httpx` (Google Maps Platform). As versões exatas estão fixadas em `requirements.txt` (produção) e `requirements-dev.txt` (testes). Não há LangChain, LangGraph nem Agents SDK (ver [docs/ai/README.md](docs/ai/README.md)). O `opentelemetry-api` aparece só porque o FastAPI depende dele: não há exportador nem coletor.

## Arquitetura e pastas

```
app/
  main.py            criar_aplicacao() e o ciclo de vida (log, motor do ORM, desligamento)
  configuracao.py    Configuracao (variáveis de ambiente) e Limites (VIAGEN_LIMITE_*)
  autenticacao.py    obter_usuario_atual (token + versão da sessão)      tokens.py, senhas.py
  erros.py           exceções de domínio e tratadores HTTP               validacao.py (ModeloApi)
  limitador.py       limites em memória (login, cadastro, cotas)         limite_de_corpo.py
  banco.py           verificação da conexão (SELECT 1)                   persistencia.py (motor, sessão, Base)
  rotas/             endpoints; rotas/planejamento/ é um pacote (viagens, destinos, propostas, dias, paradas, trajetos)
  esquemas/          contratos de entrada e saída (Pydantic)
  servicos/          regras de negócio e transação (ver docs/regras-dos-servicos.md)
  repositorios/      acesso a uma tabela cada; paginacao.py junta páginas de qualquer listar()
  modelos/           mapeamento ORM das 19 tabelas
  ia/                OpenAI: assistente, alteração, geração de rascunho, validação; composto/ = plano de N operações
  mapas/             Google Places/Routes: pesquisa, resolução de lugar, deslocamento, matriz de ordem
  localidades/       catálogo local de países
db/                  esquema.sql (esquema físico) e migracoes/ (SQL incremental + reverter)
docs/                documentação mantida (ver "Mapa da documentação")
scripts/             re_resolver_lugares.py (utilitário operacional; ver docs/integracao-google-maps.md)
tests/               suíte automatizada (pytest)
```

Dentro de `app/ia/composto/`: `tipos`, `contexto_em_memoria`, `expansoes`, `horarios`, `linguagem`, `escopo`, `hospedagem` e `planejamento` (`planejar_operacoes`, o ponto de entrada). O pacote não reexporta nada: importe do submódulo que define o nome. O contexto da viagem, as recomendações e o resumo da alteração ficam em `app/servicos/` (`contexto_da_viagem.py`, `recomendacoes.py`, `resumo_da_alteracao.py`) porque a camada de serviços não importa `app.ia` (`tests/test_camadas.py` garante).

## Camadas e padrões

| Camada | Onde | Responsabilidade |
| --- | --- | --- |
| Rota | `app/rotas/` | Recebe o HTTP, declara o contrato, chama **um** serviço e devolve a resposta. Não abre sessão, não instancia repositório, não chama `commit` |
| Contrato | `app/esquemas/` | Tipo, tamanho, faixa e valores permitidos. Herda `ModeloApi` (`app/validacao.py`): campo desconhecido é recusado, texto vem aparado, NUL é recusado |
| Serviço | `app/servicos/` (subclasse de `Servico`) | Regra de negócio, ordem dos passos, autorização por posse e **a transação** |
| Repositório | `app/repositorios/` | Consulta e gravação pendente de uma tabela; chama `flush`, nunca `commit`/`rollback` |
| Modelo | `app/modelos/` | Tabela, coluna e relacionamento do SQLAlchemy |

Padrões que valem para todo serviço:

- **Sessão única por pedido.** `obter_sessao` abre uma `AsyncSession` por requisição e a fecha no fim (também quando falha). O endpoint pede o serviço com `Depends(dependencia_do_servico(XServico))`; dentro do serviço, repositórios e outros serviços saem de `self.na_sessao(...)`, sempre na mesma sessão.
- **Transação.** Só o serviço da borda do pedido grava, com um único `await self.concluir()` depois de todos os passos. Operação de leitura não chama `concluir`; serviço usado por outro serviço também não. Se algo levanta exceção antes de `concluir`, não há `rollback` manual: o fechamento da sessão desfaz.
- **Posse.** Toda operação recebe o id de quem pede (o do token) e confere a posse do recurso; recurso de outra conta responde `404`, igual ao inexistente. Os helpers estão em `app/servicos/acesso.py` (`exigir_a_propria_conta`, `exigir_viagem_da_conta`, `exigir_dia_da_conta`).
- **Erros.** Formato e tipo ficam no contrato (`422`); o serviço valida o que depende de registro gravado. `IntegrityError` não é traduzido no serviço: o tratador responde `409`. Falha de conexão responde `503`. Mensagens não carregam senha, SQL, e-mail nem valor recebido. Tabela de códigos abaixo.
- **Relacionamentos.** A sessão é assíncrona: o serviço lê pelos métodos do repositório, nunca por coleção lazy. O ORM não usa `cascade="delete"`: o `ON DELETE` do PostgreSQL decide. Nos relacionamentos de `CASCADE`/`RESTRICT` o lado pai usa `passive_deletes="all"` (com `True` o SQLAlchemy anularia a chave estrangeira dos filhos já carregados e furaria o `RESTRICT`); `True` fica só onde o banco faz `SET NULL`.
- **Persistência.** Motor `postgresql+psycopg` assíncrono, `NullPool` (cada uso abre e fecha conexão), tempo limite de 5 s. O ORM **não cria tabelas** (`create_all`/`drop_all` não são chamados): o banco nasce de `db/esquema.sql`. `registrar_modelos()` é o único lugar que importa os modelos.
- **Paginação.** Listas usam `limite` (1 a 100) e `deslocamento`. Para ler tudo, `app/repositorios/paginacao.py::listar_todas`. Leituras que dependem de N itens usam cargas em lote (`listar_dos_dias`, `listar_por_saidas`, `buscar_por_ids`), não uma consulta por item.
- **CPU fora do laço.** Hash e conferência de senha (Argon2) rodam num pool dedicado de 3 threads (`app/senhas.py::em_executor_de_senhas`, desligado no ciclo de vida), para não parar o laço de eventos nem competir com a resolução de DNS do banco.
- **Autenticação.** `obter_usuario_atual` valida o token e a versão da sessão a cada requisição. Um teste de contrato (`tests/test_contrato_de_autenticacao.py`) exige essa dependência em **toda** rota, exceto uma lista explícita de públicas.
- **Transação e Google.** A espera da OpenAI nunca segura sessão do banco. A identificação de lugares do Google **na confirmação de uma alteração** (`servicos/execucao_de_alteracao.py::_identificar`) e **no cálculo de deslocamentos** (`servicos/deslocamento.py`, inclusive o Routes) roda **sem transação aberta**: a sessão é confirmada antes de cada chamada (`IdentificacaoDeParada(..., sem_transacao_no_google=True)`) e a ligação do lugar é um `UPDATE ... WHERE id_lugar` igual ao lido (T14-06, entrega 1). **Entrega 2:** a geração do rascunho (`ia/orquestrador.py::_gravar`) confirma o rascunho (geração ainda `em_andamento`) **antes** de identificar os lugares, confirma de novo a última ligação **antes** de pedir a proposta (senão a sessão seguraria `paradas` e formaria ciclo com a exclusão do rascunho) e só então fecha a geração numa transação curta que trava a proposta; a 2ª rodada (`_aplicar_substitutas`) resolve o lugar de **cópias** fora do banco (`IdentificacaoDeParada(..., so_resolver=True)`) e grava numa transação curta e travada. Consequência: durante o Google o rascunho já aparece na lista (`rascunho`, `atual=false`, sem lugares) e, se o processo cair no meio, sobra um rascunho sem lugares com a geração `em_andamento`/`tentativa_interrompida`. Há teto de tempo (`TETO_DA_ASSOCIACAO_EM_SEGUNDOS`) e `GOOGLE_MAPS_TIMEOUT`.
- **Lock da proposta (T14-71).** Escritas no roteiro (execução de confirmação, edição manual de parada/dia/trajeto/proposta e gravação do cálculo de deslocamentos) tomam `SELECT ... FOR UPDATE` na linha da proposta (`servicos/acesso.py::bloquear_proposta`), na ordem conversas → confirmações → propostas (quem apaga a proposta trava antes as confirmações dela, porque o `DELETE` cascateia: T14-86), e **nunca durante uma chamada ao Google**; o cálculo de deslocamentos relê o dia depois do lock e devolve `409` (`execucao_recusada`, motivo `roteiro_mudou`) se ele mudou durante o Google (o cálculo trava só depois do Routes). A 2ª rodada da geração e a reordenação final também travam a proposta e **só gravam se o rascunho continua exatamente como a geração o deixou e ainda é `rascunho` não vigente** (T14-74: edição, horários, aprovação e vigência contam): se a pessoa o editou, nada é gravado e a resposta traz `rascunho_editado_durante_a_geracao = true` com um aviso (efêmero, só no POST). Se a pessoa excluiu o rascunho durante a identificação, a geração fecha `falhou`/`rascunho_removido`; se foi a viagem, o caminho é o de viagem indisponível (404).
- **Fala da pessoa com a OpenAI fora (T14-50).** Falha ou ausência da OpenAI no assistente não deixa a fala da pessoa na conversa (`fala_descartada = true`, `mensagem_do_usuario = null`); o cliente reenvia o mesmo texto. No `prazo_esgotado` o texto honesto vem em `avisos[0]`, sem mensagem gravada. A fala é gravada antes da chamada e apagada ao falhar: queda do processo no meio deixa a fala (a geração aparece como `tentativa_interrompida`; o reenvio do mesmo texto é absorvido pela regra M4); fala reaproveitada por outro turno em voo não é apagada.
- **Serviço novo.** Herda `Servico`, obtém repositórios com `na_sessao`, implementa só a regra autorizada, chama `concluir` só na operação que grava e só no serviço chamado pelo endpoint, traz teste sem banco (inclusive a ausência de `commit` quando falha) e atualiza [docs/regras-dos-servicos.md](docs/regras-dos-servicos.md).

Formato de erro: `{"codigo", "mensagem"}`; a validação acrescenta `campos: [{campo, mensagem}]` (a mensagem nunca devolve o valor recebido). Mensagens de `campos[].mensagem`: `formato inválido` (UUID, data, hora, instante ou decimal ilegível), `tipo inválido`, `valor inválido` (instante sem fuso, hora com fuso), `valor fora do limite` (escala/dígitos do decimal, faixa), `caractere inválido` (NUL), `senha muito comum ou previsível`, `data fora da faixa permitida` (criação de viagem: a partir de **ontem**, tolerância de fuso, até hoje + 2 anos, no calendário; `app/esquemas/tipos.py::dia_na_faixa_de_criacao`) e `endereço inválido` (`link_da_imagem_de_capa`, `caminho_da_foto`); o catálogo está em `app/erros.py` (tratadores registrados por `registrar_tratadores`). `409` e `500` não incluem SQL nem texto da exceção; o `503` da conexão não leva usuário nem senha.

| Situação | HTTP | `codigo` |
| --- | --- | --- |
| Dados incompatíveis com o contrato; texto com NUL; número fora de `integer` | 422 | `dados_invalidos` |
| Passou de um limite de negócio (ex.: 11º destino) | 422 | `limite_de_negocio` |
| Rota/recurso inexistente ou de outra conta | 404 | `nao_encontrado` |
| Unicidade/chave estrangeira violada | 409 | `conflito` |
| Token ausente, inválido, expirado, versão revogada | 401 | `nao_autenticado` (`WWW-Authenticate: Bearer`) |
| E-mail/senha de login não conferem | 401 | `credenciais_invalidas` |
| Senha atual incorreta (troca de senha/e-mail, exclusão) | 403 | `senha_atual_incorreta` (não é sessão inválida) |
| Limite de uso/tentativas/cota (traz `Retry-After`) | 429 | `limite_excedido` |
| Corpo maior que `VIAGEN_LIMITE_CORPO_BYTES` (64 KiB) | 413 | `corpo_grande` |
| Banco indisponível | 503 | `dependencia_indisponivel` |
| Falha da OpenAI que alcança o FastAPI | 503 | `integracao_indisponivel` |
| Falha inesperada (sem detalhe interno) | 500 | `erro_interno` |

## Pré-requisitos e instalação

Python 3.12 (o `python3` do sistema pode ser mais antigo e **não serve**) e PostgreSQL com um banco vazio.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env          # preencha os valores na sua máquina; o .env não entra no Git
createdb viagen
psql -d viagen -f db/esquema.sql
python -m app.verificar_banco # SELECT 1; não grava nada
```

O `.venv` não entra no Git. Não há Docker nem receita de deploy neste repositório.

## Variáveis de ambiente

Só os **nomes** e o papel de cada uma; os valores ficam no `.env` local (copie de `.env.example`). `app/configuracao.py` (`Configuracao`) é a única leitura de ambiente.

| Grupo | Variáveis | Observações |
| --- | --- | --- |
| Ambiente | `VIAGEN_AMBIENTE` | Padrão `producao`. Só `local` explícito liga `/docs`, `/redoc` e `/openapi.json` e permite segredo JWT vazio |
| Banco | `VIAGEN_BANCO_HOST`, `_PORTA`, `_NOME`, `_USUARIO`, `_SENHA` | Senha vazia não é enviada ao servidor |
| Token | `VIAGEN_JWT_SEGREDO`, `_ALGORITMO` (só `HS256`), `_MINUTOS` (padrão 30, máx. 1440), `_EMISSOR`, `_AUDIENCIA`, `VIAGEN_VERSAO_DOS_TERMOS` | Fora de `local` o segredo é obrigatório (≥ 32 caracteres). Em `local` com segredo vazio a API sobe, mas o login responde `500` |
| CORS | `VIAGEN_CORS_ORIGENS` | Lista separada por vírgula; vazio não envia CORS; `*` é recusado. O BFF do Next.js não usa CORS |
| Rede | `VIAGEN_PROXIES_CONFIAVEIS` | Quais proxies podem informar o IP do cliente |
| OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_TIMEOUT` (padrão 30 s, 1–600), `OPENAI_RACIOCINIO_CIFRADO`, `VIAGEN_ASSISTENTE_MODO` | Sem chave/modelo a API sobe e a IA responde indisponível, sem inventar roteiro |
| Google | `GOOGLE_MAPS_API_KEY`, `GOOGLE_MAPS_TIMEOUT` (padrão 10 s, 1–60) | Chave **só do servidor** (Places New + Routes). A chave do navegador (`NEXT_PUBLIC_GOOGLE_MAPS_API_KEY`) é outra e fica no frontend |
| Confirmação | `VIAGEN_CONFIRMACAO_MINUTOS` | Validade do cartão de alteração do assistente (padrão 30) |
| Limites | `VIAGEN_LIMITE_*` | Tamanho, negócio, tentativas e cotas diárias; padrões e faixas em [docs/limites.md](docs/limites.md) |

Os logs saem em texto, nível `INFO`, sem senha nem chave.

## Banco de dados e migrations

PostgreSQL é o banco principal. O esquema físico é `db/esquema.sql` (19 tabelas) e cada mudança posterior é um par de scripts em `db/migracoes/` (`AAAA-MM-DD-assunto.sql` e `...-reverter.sql`). **Não há ferramenta de migração** (nem Alembic): banco novo recebe `esquema.sql`; banco existente recebe, com `psql -f`, os scripts incrementais na ordem das datas. Procedimento de aplicar/reverter e colunas obsoletas: [db/README.md](db/README.md). Modelo de dados, dicionário e decisões: [docs/database/README.md](docs/database/README.md), [docs/database/data-dictionary.md](docs/database/data-dictionary.md) e [docs/database/architecture-decisions.md](docs/database/architecture-decisions.md). LGPD: [docs/lgpd/mapeamento.md](docs/lgpd/mapeamento.md).

Regras de ouro: nunca aplicar migration no banco de desenvolvimento/produção sem autorização; nunca apagar dados reais; tabela, coluna ou migração fora do desenho aprovado pede decisão explícita.

## Execução

```bash
source .venv/bin/activate
uvicorn app.main:criar_aplicacao --factory --reload     # desenvolvimento
```

Com `VIAGEN_AMBIENTE=local`, a documentação interativa fica em `http://127.0.0.1:8000/docs`. `GET /health` responde `{"status": "ok"}` e **não** consulta o banco.

Produção (previsto): `uvicorn app.main:criar_aplicacao --factory --host 127.0.0.1 --port 8000`, sem `--reload`, atrás do BFF. A API não deve ficar exposta à internet: só rede interna (`127.0.0.1` se o Next.js roda na mesma máquina); não use `--host 0.0.0.0` sem firewall que limite o acesso ao BFF. O contador de limites é em memória, por processo.

## Testes

```bash
source .venv/bin/activate
python -m pytest -q
```

- Baseline atual: ~3.640 testes (~2 min). A maioria usa repositórios/sessões simulados (`AsyncMock`).
- **Banco de testes isolado `viagen_auditoria`:** os testes de integração com PostgreSQL usam esse banco (criado pela própria suíte a partir de `db/esquema.sql` e das migrações), gravam só dentro de transação e terminam em `rollback`; há uma trava (`assert BANCO != "viagen"`) que impede escrever no banco de desenvolvimento. **Só um agente/pessoa deve rodar a suíte por vez** nesse banco.
- **Google e OpenAI são simulados**: `tests/conftest.py` bloqueia autocomplete e busca de alternativas por padrão, e a suíte inteira roda sem rede (verificado com sonda de rede: nenhuma tentativa de conexão externa). Baterias com chamadas reais ficam em `tests/assistente_bateria/` e `tests/test_b8_rodada_real.py`, são opt-in, têm custo e **não** fazem parte da execução normal.
- Contratos que a suíte fixa: camadas (`tests/test_camadas.py`), autenticação em todas as rotas (`tests/test_contrato_de_autenticacao.py`), contagem de consultas (`tests/test_desempenho_consultas.py`), Argon2 fora do laço (`tests/test_argon2_fora_do_laco.py`).
- Não há linter, formatador nem verificador de tipos configurados (decisão pendente, ver abaixo).

## Endpoints e módulos

O OpenAPI (`/docs` com `VIAGEN_AMBIENTE=local`) é a fonte de verdade; o contrato por rota para o frontend está em [docs/integracao-frontend.md](docs/integracao-frontend.md). Todas as rotas exigem o token (`Authorization: Bearer`), exceto as públicas: `GET /health`, `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login` (e, só com `VIAGEN_AMBIENTE=local`, `/docs`, `/redoc`, `/openapi.json`).

| Recurso | Rotas | Módulo (rotas → serviço) |
| --- | --- | --- |
| Saúde | `GET /health` | `rotas/saude.py` |
| Conta e sessão | `POST /usuarios` e `POST /auth/registrar` (cadastro), `POST /auth/login`, `GET /auth/me`, `POST /auth/logout`, `POST /auth/senha` | `rotas/conta.py` → `servicos/usuario.py` |
| Dados da conta | `GET/PATCH/DELETE /usuarios/{id}` e `.../preferencias`, `.../notificacoes`, `.../configuracao` (cada um: POST/GET/PATCH/DELETE) | `rotas/dados_da_conta.py` → `servicos/{usuario,preferencia,notificacao,configuracao}.py` |
| Viagens | `POST/GET /usuarios/{id}/viagens`, `GET/PATCH/DELETE /viagens/{id}` | `rotas/planejamento/viagens.py` → `servicos/viagem.py` (`rotas/viagem.py` só monta o roteador de `/viagens`) |
| Destinos | `/viagens/{id}/destinos` (CRUD, `PUT .../destinos/ordem`) | `rotas/planejamento/destinos.py` → `servicos/destino.py` |
| Propostas | `/viagens/{id}/propostas` (CRUD, `/atual`, `PUT .../{id}/atual`, `/detalhe`, `/roteiro-completo`) | `rotas/planejamento/propostas.py` → `servicos/proposta.py`, `servicos/roteiro_completo.py` |
| Dias e paradas | `.../propostas/{id}/dias` e `.../dias/{id}/paradas` (CRUD) | `rotas/planejamento/{dias,paradas}.py` → `servicos/{dia_roteiro,parada}.py` |
| Trajetos e deslocamento | `.../dias/{id}/trajetos` (CRUD, `/trecho`, `/calculo`), `.../trajeto-de-saida`/`-de-chegada`, `.../acoes-de-deslocamento` | `rotas/planejamento/trajetos.py` → `servicos/{trajeto,deslocamento,disponibilidade_de_deslocamento}.py` |
| Lugares | `GET /lugares/{id}` (catálogo só de leitura; a pesquisa e a seleção foram aposentadas na pós-entrega da Tarefa 14) | `rotas/lugar.py` → `servicos/lugar.py` |
| Localidades | `POST /paises/pesquisa` (lista ISO local), `POST /cidades/pesquisa`, `POST /pontos-turisticos/pesquisa` (autocomplete do Google, sem gravar) | `rotas/localidade.py` → `mapas/` |
| Conversa e assistente | `/viagens/{id}/conversa` (+ `/mensagens`), `POST /viagens/{id}/assistente` | `rotas/assistente.py` → `ia/assistente.py` |
| Geração | `POST /viagens/{id}/geracoes/roteiro` (rascunho, `atual` falso), `GET .../geracoes` (+ `/chamadas-ia`) | `rotas/assistente.py` → `ia/orquestrador.py` |
| Avisos | `GET .../propostas/{id}/avisos` | `rotas/assistente.py` → `servicos/aviso_roteiro.py` |
| Confirmações | `GET /viagens/{id}/confirmacoes`, `POST .../{id}/execucao`, `POST .../{id}/cancelamento` | `rotas/confirmacao.py` → `servicos/{confirmacao_de_alteracao,execucao_de_alteracao}.py` |

Regras de negócio por serviço: [docs/regras-dos-servicos.md](docs/regras-dos-servicos.md). Sessão, troca de senha/e-mail, exclusão de conta e termos: [docs/sessao-e-conta.md](docs/sessao-e-conta.md). Cotas, limites e regras de validação dos contratos: [docs/limites.md](docs/limites.md).

## Integrações externas

**OpenAI** (`app/ia/`). SDK `openai`; modelo, chave e prazo vêm do ambiente. Estrutura: contexto da viagem (`servicos/contexto_da_viagem.py`) → prompts (`ia/prompts/`) → chamada (`ia/cliente.py`) → validação da resposta (`ia/validacao.py`, `ia/verificacao.py`) → gravação. A resposta é sempre validada antes de virar objeto interno; saída inválida ou incompleta não é "consertada com invenção". Geração de rascunho (`ia/orquestrador.py`) e assistente com ferramentas (`ia/assistente.py`) usam sessões curtas e não seguram transação durante a espera. Alteração do roteiro: o assistente propõe, o backend valida e grava um cartão em `confirmacoes`; só a execução confirmada altera o roteiro (`servicos/execucao_de_alteracao.py`). Cada chamada é registrada em `chamadas_ia` (modelo, esforço, contagens, custo estimado) sem guardar o texto do usuário. Verificação manual de configuração: `python -m app.ia.verificar` (não chama a API se faltar chave/modelo). Arquitetura e decisões: [docs/ai/README.md](docs/ai/README.md), [docs/ai/13-arquitetura-de-integracao.md](docs/ai/13-arquitetura-de-integracao.md).

**Google Maps Platform** (`app/mapas/`). Places API (New): autocomplete de cidades e pontos, busca de texto e detalhe do lugar escolhido. Routes API: `computeRoutes` (deslocamento) e `computeRouteMatrix` (apenas a consulta de ordem do assistente). O deslocamento é **sempre calculado de carro** (`TRANSPORTE_PADRAO` em `servicos/locomocao_da_viagem.py`); `viagens.meio_de_locomocao` e `evitar_pedagios` estão obsoletos (aceitos e ignorados; ver `db/README.md`). Um lugar só é gravado a partir de candidato verificado do Places (`id_google` é a chave; não confundir com o `id` interno). Coordenadas e distâncias nunca são inventadas. Prazo por chamada: `GOOGLE_MAPS_TIMEOUT`. **Chamadas ao Google e à OpenAI têm custo**: há cotas diárias e de simultaneidade por conta (`VIAGEN_LIMITE_*`, em [docs/limites.md](docs/limites.md)) e a suíte normal não faz nenhuma. Custo, chaves e o script operacional `scripts/re_resolver_lugares.py`: [docs/integracao-google-maps.md](docs/integracao-google-maps.md).

## Segurança

- JWT HS256 com `sub`, `iat`, `exp`, `ver`, `iss`, `aud`, `jti`. A revogação é por versão da conta (`usuarios.versao_do_token`): sair derruba todas as sessões; trocar a senha ou o e-mail derruba as outras e devolve token novo para a atual. Sem token de renovação. Detalhes: [docs/sessao-e-conta.md](docs/sessao-e-conta.md).
- Senhas com Argon2 (hash legado `scrypt` ainda é aceito na conferência); login de e-mail inexistente confere um hash descartável para igualar o tempo.
- Limitador de login por e-mail+IP (5 falhas/15 min por padrão, atraso crescente com `Retry-After`) e teto por e-mail; limites de cadastro por IP/e-mail/global; cotas diárias de geração, assistente e Google. Contadores em memória, por processo.
- Posse validada em toda operação; recurso alheio responde `404`. Corpo limitado a 64 KiB. Entradas externas são tratadas como não confiáveis (tamanho, NUL, faixas).
- Segredos só em variáveis de ambiente; logs sem senha, chave nem PII. Mapeamento LGPD: [docs/lgpd/mapeamento.md](docs/lgpd/mapeamento.md).

## Padrões de desenvolvimento

- Código, tabelas e colunas em português, nomes curtos; módulo no singular; classe de serviço termina em `Servico`, de repositório em `Repository`.
- Rota fina → serviço com regra → repositório com consulta. Sem regra de negócio na rota; sem `commit` fora do serviço da borda.
- Mudou contrato HTTP? Atualize [docs/integracao-frontend.md](docs/integracao-frontend.md) e avise o frontend. Mudou o esquema? Migration nova (par aplicar/reverter) + `db/esquema.sql` + dicionário de dados, com autorização.
- Teste junto com a mudança; não altere teste para fazê-lo passar. **Regra de `patch`/`monkeypatch.setattr("caminho")`:** o alvo é o módulo que **usa** o nome (onde a chamada é resolvida), não o que o define. Exemplo real: `app/servicos/deslocamento.py` faz `from app.mapas.deslocamento import calcular_no_google`; por isso os testes usam `monkeypatch.setattr("app.servicos.deslocamento.calcular_no_google", medir)` (`tests/test_deslocamento.py`). Patchar `app.mapas.deslocamento.calcular_no_google` não interceptaria essa chamada e o teste chamaria o Google de verdade. (Já a regra de **import** é a contrária: importe do módulo que define.)
- Não grave chave, prompt real de usuário nem roteiro integral em documento ou exemplo.
- Documentação: o README é a fonte principal; só há documento extra quando o assunto não cabe aqui (contrato, decisões, fluxos, procedimentos).

## Mapa da documentação

| Documento | Assunto |
| --- | --- |
| `README.md` (este) | Visão geral, arquitetura, execução, testes |
| `AGENTS.md`, `.cursor/rules/` | Regras para agentes de código (apontam para os docs abaixo) |
| `docs/integracao-frontend.md` | Contrato BE↔FE por rota, fluxo do BFF, CSRF, cookie, erros |
| `docs/regras-dos-servicos.md` | Regras de negócio de cada serviço |
| `docs/sessao-e-conta.md` | Token, versão de sessão, senha, e-mail, exclusão, termos |
| `docs/limites.md` | Limites de tamanho, taxa e cotas, e regras de validação dos contratos |
| `docs/integracao-google-maps.md` | Places/Routes, custo, chaves, script operacional |
| `docs/ai/` | Base de IA: README (política, decisões, SDK), geração (05), assistente (06), decisões (10), arquitetura (13) |
| `docs/database/`, `db/README.md` | Modelo de dados, dicionário, decisões do banco, migrations |
| `docs/lgpd/mapeamento.md` | Dados pessoais e conformidade |

## Pendências e decisões em aberto

- Ferramenta de migração (Alembic ou similar) — questão 25; hoje só SQL incremental.
- Linter/cobertura (`ruff`, `pytest-cov`) e auditoria de dependências (`pip-audit`) ainda não adotados: dependem de aprovação.
- Índices nas chaves estrangeiras de `confirmacoes` (`id_do_usuario`, `id_proposta`, `id_geracao`): exigem migration e autorização.
- **Aposentadas na pós-entrega (decisão da responsável):** `POST /lugares/pesquisa`, `POST /lugares/selecao` e `POST .../trajetos/trecho` (sem tela e sem consumidor). Ficam `GET /lugares/{id}`, `pesquisar_no_google`/`detalhar_lugar` (assistente e identificação) e `TrechoCalculado` (cálculo do dia).
- Chamadas ao Google são sequenciais e sem cache por (origem, destino, modo) ou `id_google`; paralelizar/cachear depende de decisão de custo.
- Publicação do roteiro e otimização automática de ordem (D4, D14, questão 16) continuam sem aprovação.
- Achados da auditoria de serviços de 30/10 ainda abertos (conferidos em 25/11): `bloqueado` e `rascunho` visíveis ao dono (`servicos/proposta.py:64-100`; RN-14 do banco diz o contrário — precisa de decisão); `PropostaServico.definir_atual` não valida o roteiro antes de publicar (`servicos/proposta.py:161-180`); `UsuarioRepository.listar` devolve entidade com `senha_protegida` (`repositorios/usuario.py:42`, sem chamador); repositórios e `ConfiguracaoServico` ainda levantam `ValueError` em paginação/entrada interna inválida (risco só de chamada interna, as rotas validam antes).
- `app/banco.py::usar_conexao` está disponível para uma rota futura e hoje não tem chamador.
