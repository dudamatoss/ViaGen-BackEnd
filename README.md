# ViaGen — Backend

API do ViaGen, plataforma de planejamento de viagens. A pessoa cadastra a viagem (destinos, datas, viajantes, orçamento e preferências) e recebe um roteiro organizado por dia, gerado com IA. Os locais sugeridos são conferidos no Google Places, os deslocamentos são medidos com a Google Routes API e um assistente conversacional propõe alterações que só são gravadas depois de confirmadas.

O frontend (`ViaGen-FrontEnd`, Next.js) acessa esta API pelo servidor (camada BFF), não diretamente pelo navegador.

## Tecnologias

- Python 3.12, FastAPI e Uvicorn
- PostgreSQL, com SQLAlchemy 2 (assíncrono) e psycopg 3
- Pydantic para validação dos dados
- PyJWT (autenticação) e Argon2 (senhas)
- SDK da OpenAI e `httpx` (Google Maps Platform)
- pytest (testes)

As versões estão em `requirements.txt` e `requirements-dev.txt`.

## Estrutura

```
app/
  rotas/         endpoints HTTP
  servicos/      regras de negócio
  repositorios/  acesso ao banco
  modelos/       tabelas (ORM)
  esquemas/      contratos de entrada e saída
  ia/            integração com a OpenAI (geração e assistente)
  mapas/         integração com o Google Maps Platform
db/              esquema do banco (esquema.sql) e migrações
docs/            documentação técnica
tests/           testes automatizados
```

## Pré-requisitos

- Python 3.12
- PostgreSQL

## Configuração

1. Crie e ative o ambiente virtual e instale as dependências:

   ```bash
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt -r requirements-dev.txt
   ```

2. Copie o arquivo de exemplo e preencha os valores na sua máquina:

   ```bash
   cp .env.example .env
   ```

   Principais variáveis (os valores nunca devem ir para o Git):

   | Variável | Para que serve |
   | --- | --- |
   | `VIAGEN_AMBIENTE` | Use `local` em desenvolvimento |
   | `VIAGEN_BANCO_*` | Conexão com o PostgreSQL |
   | `VIAGEN_JWT_SEGREDO` | Segredo do token de login (texto aleatório com 32 caracteres ou mais) |
   | `OPENAI_API_KEY`, `OPENAI_MODEL` | Acesso à OpenAI |
   | `GOOGLE_MAPS_API_KEY` | Acesso ao Google Places e Routes (chave do servidor) |

   Sem as chaves da OpenAI e do Google, a API funciona, mas a geração de roteiros, o assistente e os mapas ficam indisponíveis.

## Banco de dados

Crie um banco vazio e aplique o esquema:

```bash
createdb viagen
psql -d viagen -f db/esquema.sql
```

Mudanças posteriores ficam em `db/migracoes/` e são aplicadas em ordem de data (ver `db/README.md`).

## Como rodar

```bash
source .venv/bin/activate
uvicorn app.main:criar_aplicacao --factory --reload
```

A API sobe em `http://127.0.0.1:8000`. Com `VIAGEN_AMBIENTE=local`, a documentação interativa fica em `http://127.0.0.1:8000/docs`.

## Testes

```bash
source .venv/bin/activate
python -m pytest -q
```

A suíte não chama a OpenAI nem o Google, que são substituídos por simuladores. Os testes de integração usam um banco PostgreSQL separado (`viagen_auditoria`), criado pela própria suíte.

## Documentação

- Arquitetura, padrões, variáveis de ambiente e rotas: `docs/arquitetura.md`
- Integração com o frontend: `docs/integracao-frontend.md`
- Banco de dados: `db/README.md` e `docs/database/`
