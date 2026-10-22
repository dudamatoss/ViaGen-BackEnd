# Ambiente Python

Preparado em 21 de outubro de 2026. Não há aplicação, endpoint nem modelo de ORM.

## Versões

| Peça | Versão | Papel |
| --- | --- | --- |
| Python do projeto | 3.12.15 | Interpretador do backend |
| Python do sistema | 3.9.6 | Command Line Tools. Não usar para este projeto |
| FastAPI | 0.159.1 | Framework da próxima API |
| Uvicorn | 0.54.0 | Servidor que sobe o FastAPI |
| psycopg | 3.3.6, extra `binary` | Driver do PostgreSQL |

A justificativa está em E1 e E2 de [ai/10-decisoes-arquiteturais.md](ai/10-decisoes-arquiteturais.md).

O FastAPI 0.159.1 também instalou `opentelemetry-api` porque essa biblioteca passou a depender dele. Isso não é uma decisão de observabilidade do ViaGen. Não há exportador nem coletor configurado.

## Como usar

Na raiz do repositório:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

O diretório `.venv` não entra no Git. Para recriar, é preciso um Python 3.12. O desta máquina foi obtido com `uv` no usuário, sem trocar o `python3` do sistema. O arquivo `.python-version` registra `3.12`.

## Configuração local

Os nomes das variáveis estão em `.env.example`, com valores fictícios. Copie para `.env` na máquina local. O `.env` está no `.gitignore`.

Não há senha do banco neste repositório. A conexão local atual do PostgreSQL não foi alterada.

## O que esta etapa não fez

- Não criou endpoint.
- Não criou modelo SQLAlchemy.
- Não criou migração. A ferramenta de migração continua em aberto.
- Não instalou `openai`, LangChain, LangGraph nem Agents SDK.
- Não instalou o extra `pool` do psycopg.
