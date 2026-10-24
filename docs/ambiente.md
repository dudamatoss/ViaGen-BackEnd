# Ambiente Python

Preparado em 21 de outubro de 2026. A aplicação está em `app/main.py`. Não há modelo de ORM nem endpoint de negócio.

## Versões

| Peça | Versão | Papel |
| --- | --- | --- |
| Python do projeto | 3.12.15 | Interpretador do backend |
| Python do sistema | 3.9.6 | Command Line Tools. Não usar para este projeto |
| FastAPI | 0.159.1 | Framework da próxima API |
| Uvicorn | 0.54.0 | Servidor que sobe o FastAPI |
| psycopg | 3.3.6, extra `binary` | Driver do PostgreSQL |
| pydantic-settings | 2.16.1 | Leitura e validação das variáveis de ambiente |

A justificativa está em E1 e E2 de [ai/10-decisoes-arquiteturais.md](ai/10-decisoes-arquiteturais.md).

O FastAPI 0.159.1 também instalou `opentelemetry-api` porque essa biblioteca passou a depender dele. Isso não é uma decisão de observabilidade do ViaGen. Não há exportador nem coletor configurado.

## Como usar

Na raiz do repositório:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

O diretório `.venv` não entra no Git. Para recriar, é preciso um Python 3.12. O desta máquina foi obtido com `uv` no usuário, sem trocar o `python3` do sistema. O arquivo `.python-version` registra `3.12`.

## Configuração local

Os nomes das variáveis estão em `.env.example`, com valores fictícios. Copie para `.env` na máquina local. O `.env` está no `.gitignore`.

Não há senha do banco neste repositório. A conexão local atual do PostgreSQL não foi alterada.

## Conexão

O módulo `app/banco.py` abre uma conexão assíncrona do psycopg e a fecha ao fim do uso. A configuração vem de `app/configuracao.py`, pelas variáveis `VIAGEN_BANCO_*`. Senha vazia não é enviada ao servidor. Uma falha de conexão gera uma mensagem sem usuário e sem senha.

Para confirmar o banco local:

```bash
source .venv/bin/activate
python -m app.verificar_banco
```

O comando executa `SELECT 1`. Não grava registros. `usar_conexao` fica disponível para uma rota futura que precise do banco. `GET /health` não consulta o PostgreSQL.

## Aplicação

A configuração permanece em `app/configuracao.py` e a conexão em `app/banco.py`. Os módulos novos são `app/main.py`, `app/registro.py` e `app/rotas.py`. Não há uma segunda configuração nem uma segunda conexão.

Para subir em desenvolvimento, na raiz do repositório:

```bash
source .venv/bin/activate
uvicorn app.main:criar_aplicacao --factory --reload
```

Com `VIAGEN_AMBIENTE=local`, a documentação automática fica em <http://127.0.0.1:8000/docs>. Fora desse ambiente, `/docs` e `/openapi.json` não são publicados. A rota técnica é <http://127.0.0.1:8000/health> e responde `{"status": "ok"}`.

O ciclo de vida configura o log e não abre conexão ao importar os módulos nem ao subir a aplicação. Cada uso futuro abre e fecha a própria conexão.

Validação e erros da API estão em [validacao-e-erros.md](validacao-e-erros.md). `ModeloApi` é a base dos contratos futuros. Ainda não há schema de cadastro, viagem ou roteiro.

Os testes da aplicação não usam o banco. O teste de integração da conexão está em `tests/test_verificacao_integracao.py`. Não há linter configurado no repositório.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

O próximo passo, depois de aprovação, é o primeiro módulo de negócio. Esta etapa não o inicia.

## O que esta etapa não fez

- Não criou modelo SQLAlchemy.
- Não criou migração. A ferramenta de migração continua em aberto.
- Não instalou `openai`, LangChain, LangGraph nem Agents SDK.
- Não instalou o extra `pool` do psycopg.
