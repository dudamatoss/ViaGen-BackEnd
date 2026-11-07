# Ambiente Python

Preparado em 21 de outubro de 2026. A aplicação está em `app/main.py`. A infraestrutura do ORM está em `app/persistencia.py`. Os modelos de entidade são `Usuario`, `Preferencia`, `Notificacao`, `Configuracao`, `Viagem`, `Destino`, `Proposta`, `DiaRoteiro`, `Parada`, `Lugar`, `Trajeto`, `Conversa`, `Mensagem`, `Geracao`, `ChamadaIA` e `AvisoRoteiro`. Não há endpoint de negócio.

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
| openai | 3.45.0 | Cliente oficial da OpenAI. A etapa de 4 de novembro de 2026 autoriza só a verificação. A instalação trouxe o httpx2 2.16.0 |
| httpx | 0.28.1 | Cliente HTTP de `app/mapas/`. A etapa de 6 de novembro de 2026 não chama Places nem Routes |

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

Não há senha do banco neste repositório. A conexão local atual do PostgreSQL não foi alterada.

O token de acesso usa `VIAGEN_JWT_SEGREDO`, `VIAGEN_JWT_ALGORITMO` e `VIAGEN_JWT_MINUTOS`. O algoritmo aceito é `HS256`. O prazo padrão é 30 minutos, no máximo 1440. Em `local`, o segredo pode ficar vazio e a aplicação sobe, mas nenhum token é assinado. Fora de `local`, o segredo é obrigatório e precisa ter pelo menos 32 caracteres. O arquivo de exemplo deixa esse valor vazio.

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

Com `VIAGEN_AMBIENTE=local`, a documentação automática fica em <http://127.0.0.1:8000/docs>. Fora desse ambiente, `/docs` e `/openapi.json` não são publicados. A rota técnica é <http://127.0.0.1:8000/health> e responde `{"status": "ok"}`. O cadastro da conta é `POST /usuarios` e `POST /auth/registrar`. O login é `POST /auth/login`. A conta autenticada é `GET /auth/me`. Perfil, preferências, avisos e configuração da própria conta ficam em `/usuarios/{identificador}` e exigem o token. Viagem, destino, proposta, dia, parada e trajeto ficam em `/viagens` e também exigem o token. O catálogo de lugares está em `/lugares` e exige o token, sem filtrar a leitura pela conta. Conversa, mensagem, geração, chamada à IA e aviso de roteiro ficam em `/viagens` e exigem o token. A composição das rotas está em `app/rotas/` e o comportamento está em [architecture/endpoints.md](architecture/endpoints.md).

O ciclo de vida configura o log, cria o motor do ORM e o descarta no desligamento. Importar os módulos e subir a aplicação não abrem conexão. Cada uso abre e fecha a própria conexão.

A organização dos modelos, a sessão e o motivo de não criar tabelas pelo ORM estão em [persistencia.md](persistencia.md). A camada entre o endpoint e os repositórios está em [architecture/servicos.md](architecture/servicos.md). O serviço da conta está em `app/servicos/usuario.py`. O serviço das preferências está em `app/servicos/preferencia.py`. O serviço das viagens está em `app/servicos/viagem.py`. O serviço dos destinos está em `app/servicos/destino.py`. O serviço das propostas está em `app/servicos/proposta.py`. O serviço dos dias de roteiro está em `app/servicos/dia_roteiro.py`. O serviço das paradas está em `app/servicos/parada.py`. O serviço dos lugares está em `app/servicos/lugar.py`. O serviço dos trajetos está em `app/servicos/trajeto.py`. O serviço das conversas está em `app/servicos/conversa.py`. O serviço das mensagens está em `app/servicos/mensagem.py`. O serviço das gerações está em `app/servicos/geracao.py`. O serviço das chamadas à IA está em `app/servicos/chamada_ia.py`. O serviço dos avisos do roteiro está em `app/servicos/aviso_roteiro.py`. O serviço das notificações está em `app/servicos/notificacao.py`. O serviço das configurações da conta está em `app/servicos/configuracao.py`.

Validação e erros da API estão em [validacao-e-erros.md](validacao-e-erros.md). Os contratos estão em [architecture/schemas.md](architecture/schemas.md). As rotas estão em [architecture/endpoints.md](architecture/endpoints.md).

Os testes da aplicação e de `tests/test_persistencia.py` não usam o banco. Os testes de integração da conexão estão em `tests/test_verificacao_integracao.py` e `tests/test_persistencia_integracao.py`. Não há linter configurado no repositório.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

O próximo passo, depois de aprovação, é o primeiro modelo de entidade. Esta etapa não o inicia.

## O que esta etapa não fez

- Não criou modelo de usuário, viagem ou roteiro.
- Não criou migração. A ferramenta de migração continua em aberto.
- Não chamou `Base.metadata.create_all()`.
- Instalou `openai` 3.45.0 só para o cliente de verificação. Não instalou LangChain, LangGraph nem Agents SDK.
- Não instalou o extra `pool` do psycopg.
