# Ambiente Python

Revisado em 6 de novembro de 2026. A aplicação está em `app/main.py`. A infraestrutura do ORM está em `app/persistencia.py`. Os modelos de entidade são `Usuario`, `Preferencia`, `Notificacao`, `Configuracao`, `Viagem`, `Destino`, `Proposta`, `DiaRoteiro`, `Parada`, `Lugar`, `Trajeto`, `Conversa`, `Mensagem`, `Geracao`, `ChamadaIA` e `AvisoRoteiro`. As rotas publicadas estão em [architecture/endpoints.md](architecture/endpoints.md). A entrada para quem vai rodar o projeto está no [README](../README.md).

## Versões

| Peça | Versão | Papel |
| --- | --- | --- |
| Python do projeto | 3.12.15 | Interpretador do backend |
| Python do sistema | 3.9.6 | Command Line Tools. Não usar para este projeto |
| FastAPI | 0.159.1 | Framework da próxima API |
| Uvicorn | 0.54.0 | Servidor que sobe o FastAPI |
| psycopg | 3.3.6, extra `binary` | Driver do PostgreSQL |
| SQLAlchemy | 2.1.6, extra `asyncio` | ORM assíncrono. O extra instalou o greenlet 3.5.6 |
| pydantic-settings | 2.16.1 | Leitura e validação das variáveis de ambiente |
| PyJWT | 2.15.1 | Assinatura e leitura do token de acesso |
| pwdlib | 0.3.1, extra `argon2` | Hash Argon2 da senha. O extra instalou o argon2-cffi 25.1.0 |
| openai | 3.45.0 | Cliente oficial da OpenAI, usado pelo assistente, pela interpretação e pela geração de rascunho. A instalação trouxe o httpx2 2.16.0 |
| httpx | 0.28.1 | Cliente HTTP de `app/mapas/`. Places, o autocomplete de cidades e de pontos turísticos, Routes e a matriz de ordem usam esse cliente |

A justificativa está em E1, E2 e E3 de [ai/10-decisoes-arquiteturais.md](ai/10-decisoes-arquiteturais.md).

O FastAPI 0.159.1 também instalou `opentelemetry-api` porque essa biblioteca passou a depender dele. Isso não é uma decisão de observabilidade do ViaGen. Não há exportador nem coletor configurado.

## Como usar

Na raiz do repositório:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

O diretório `.venv` não entra no Git. Para recriar, é preciso um Python 3.12. O desta máquina foi obtido com `uv` no usuário, sem trocar o `python3` do sistema. O arquivo `.python-version` registra `3.12`.

## Configuração local

Os nomes das variáveis estão em `.env.example`, com valores fictícios. Copie para `.env` na máquina local. O `.env` está no `.gitignore`. A chave do Google Maps e o prazo estão descritos em [integracao-google-maps.md](integracao-google-maps.md).

`VIAGEN_CORS_ORIGENS` lista as origens do navegador, separadas por vírgula. Vazio não envia cabeçalho CORS. O exemplo local aponta para `http://localhost:3000`, a porta usual do Next.js. `*` é recusado. O token continua no cabeçalho `Authorization`; a API não grava cookie de sessão. O plano de sessão no Next.js está em [integracao-frontend.md](integracao-frontend.md).

Não há senha do banco neste repositório. A conexão local atual do PostgreSQL não foi alterada.

O token de acesso usa `VIAGEN_JWT_SEGREDO`, `VIAGEN_JWT_ALGORITMO` e `VIAGEN_JWT_MINUTOS`. O algoritmo aceito é `HS256`. O token também leva `ver`, `iss`, `aud` e `jti` (Lote E); `VIAGEN_JWT_EMISSOR` (padrão `viagen-api`) e `VIAGEN_JWT_AUDIENCIA` (padrão `viagen-bff`) definem os dois últimos, e `VIAGEN_VERSAO_DOS_TERMOS` (padrão `2026-11-17`) a versão vigente dos termos. Ver [sessao-e-conta.md](sessao-e-conta.md). O prazo padrão é 30 minutos, no máximo 1440. Em `local`, o segredo pode ficar vazio e a aplicação sobe, mas nenhum token é assinado: o login responde `500` até o segredo existir no processo. Fora de `local`, o segredo é obrigatório e precisa ter pelo menos 32 caracteres. O arquivo de exemplo deixa esse valor vazio. Depois de preencher, reinicie o Uvicorn. Gere o valor na máquina, por exemplo `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. Não grave o segredo no Git nem neste documento.

A OpenAI usa `OPENAI_API_KEY`, `OPENAI_MODEL` e `OPENAI_TIMEOUT`. A chave e o modelo nascem vazios. Sem eles, a aplicação sobe e a verificação em `python -m app.ia.verificar` informa a falha, sem chamar a API quando a chave ou o modelo faltam. O prazo padrão é 30 segundos, aceito de 1 a 600. O exemplo versionado não traz chave. O uso do cliente está em [ai/13-arquitetura-de-integracao.md](ai/13-arquitetura-de-integracao.md).

## Conexão

O módulo `app/banco.py` abre uma conexão assíncrona do psycopg e a fecha ao fim do uso. A configuração vem de `app/configuracao.py`, pelas variáveis `VIAGEN_BANCO_*`. Senha vazia não é enviada ao servidor. Uma falha de conexão gera uma mensagem sem usuário e sem senha.

Para confirmar o banco local:

```bash
source .venv/bin/activate
python -m app.verificar_banco
```

O comando executa `SELECT 1`. Não grava registros. `usar_conexao` fica disponível para uma rota futura que precise do banco. `GET /health` não consulta o PostgreSQL.

## Aplicação

A configuração permanece em `app/configuracao.py`. A verificação da conexão fica em `app/banco.py` e o motor do ORM em `app/persistencia.py`. Os dois usam as mesmas variáveis. Não há uma segunda configuração.

Para subir em desenvolvimento, na raiz do repositório:

```bash
source .venv/bin/activate
uvicorn app.main:criar_aplicacao --factory --reload
```

Com `VIAGEN_AMBIENTE=local` **explícito**, a documentação automática fica em <http://127.0.0.1:8000/docs>. Sem a variável o padrão é `producao` (AUD-19): `/docs`, `/redoc` e `/openapi.json` não são publicados e o segredo JWT passa a ser obrigatório. Limites de uso, de tamanho e de negócio (variáveis `VIAGEN_LIMITE_*`, contador em memória, o que configurar nos consoles da OpenAI e do Google Cloud): [limites.md](limites.md). A rota técnica é <http://127.0.0.1:8000/health> e responde `{"status": "ok"}`. O cadastro da conta é `POST /usuarios` e `POST /auth/registrar`. O login é `POST /auth/login`. A conta autenticada é `GET /auth/me`. Perfil, preferências, avisos e configuração da própria conta ficam em `/usuarios/{identificador}` e exigem o token. Viagem, destino, proposta, dia, parada e trajeto ficam em `/viagens` e também exigem o token. O catálogo de lugares está em `/lugares` e exige o token, sem filtrar a leitura pela conta; é só de leitura, pesquisa e seleção, e só o servidor o grava. Conversa, mensagem, geração, chamada à IA e aviso de roteiro ficam em `/viagens` e exigem o token; mensagem, geração, chamada e aviso são só de leitura. A composição das rotas está em `app/rotas/` e o comportamento está em [architecture/endpoints.md](architecture/endpoints.md).

O ciclo de vida configura o log em `INFO` na saída padrão, cria o motor do ORM e o descarta no desligamento. Não há variável de debug. Importar os módulos e subir a aplicação não abrem conexão. Cada uso abre e fecha a própria conexão. Fora de `local`, `VIAGEN_JWT_SEGREDO` é obrigatório. Não há token de renovação: expirado, o cliente entra de novo.

A organização dos modelos, a sessão e o motivo de não criar tabelas pelo ORM estão em [persistencia.md](persistencia.md). A camada entre o endpoint e os repositórios está em [architecture/servicos.md](architecture/servicos.md). O serviço da conta está em `app/servicos/usuario.py`. O serviço das preferências está em `app/servicos/preferencia.py`. O serviço da proposta de ordem está em `app/servicos/otimizacao.py`. O serviço do deslocamento está em `app/servicos/deslocamento.py`. O serviço das viagens está em `app/servicos/viagem.py`. O serviço dos destinos está em `app/servicos/destino.py`. O serviço das propostas está em `app/servicos/proposta.py`. O serviço dos dias de roteiro está em `app/servicos/dia_roteiro.py`. O serviço das paradas está em `app/servicos/parada.py`. O serviço dos lugares está em `app/servicos/lugar.py`. O serviço dos trajetos está em `app/servicos/trajeto.py`. O serviço das conversas está em `app/servicos/conversa.py`. O serviço das mensagens está em `app/servicos/mensagem.py`. O serviço das gerações está em `app/servicos/geracao.py`. O serviço das chamadas à IA está em `app/servicos/chamada_ia.py`. O serviço dos avisos do roteiro está em `app/servicos/aviso_roteiro.py`. O serviço das notificações está em `app/servicos/notificacao.py`. O serviço das configurações da conta está em `app/servicos/configuracao.py`.

Validação e erros da API estão em [validacao-e-erros.md](validacao-e-erros.md). Os contratos estão em [architecture/schemas.md](architecture/schemas.md). As rotas estão em [architecture/endpoints.md](architecture/endpoints.md).

Parte dos testes usa o banco isolado `viagen_auditoria` e não grava no banco de desenvolvimento `viagen`. Google e OpenAI ficam simulados na suíte. Não há linter, formatador nem verificador de tipos configurados no repositório.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

## Limites que continuam

- Não há ferramenta de migração escolhida. O esquema entra por `db/esquema.sql` num banco vazio. Banco já criado recebe o script incremental em `db/migracoes/`. A questão 25 continua aberta. O ORM não chama `Base.metadata.create_all()`.
- Não há Docker nem arquivo de implantação. O processo de produção previsto é o Uvicorn sem `--reload`, com as variáveis do ambiente.
- A geração de rascunho não consulta Places nem Routes.
- A proposta de ordem e a alteração interpretada pelo assistente não são gravadas. D14 e as questões 16 e 30 continuam sem aprovação.
- Não há LangChain, LangGraph nem Agents SDK.
- Não há linter configurado.
