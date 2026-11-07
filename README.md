# ViaGen Backend

API do planejamento de viagens. A pessoa autentica a conta, grava a viagem e o roteiro, e pode pedir um rascunho à IA, uma leitura de lugares ou deslocamento, e uma proposta de ordem para um dia. A sugestão externa não substitui o que já está gravado.

O estado abaixo descreve o repositório em 6 de novembro de 2026. Decisões ainda abertas não estão tratadas como aprovadas.

## Estado

| Área | Estado |
| --- | --- |
| Conta, login e JWT | Concluída para o token de acesso. Não há renovação nem exclusão da conta |
| Viagem, destino, proposta, dia, parada, lugar e trajeto | Concluída nas rotas publicadas |
| Places, Routes e proposta de ordem de um dia | Concluída como leitura. A ordem sugerida não é gravada |
| Assistente e geração de rascunho | Parcial. A alteração interpretada não é executada. A geração não consulta o Google |
| Publicação do roteiro e otimização automática | Pendente. D4, D14 e as questões 16 e 30 continuam sem aprovação |
| Migração e implantação | Pendente. O esquema entra por `db/esquema.sql`. Não há Docker |

## Tecnologias

Python 3.12, FastAPI, Uvicorn, SQLAlchemy assíncrono, PostgreSQL com psycopg 3, Pydantic, JWT HS256, Argon2, o SDK `openai` e `httpx` para o Google Maps Platform. As versões fixadas estão em `requirements.txt` e em [docs/ambiente.md](docs/ambiente.md).

## Organização

| Pasta | Papel |
| --- | --- |
| `app/rotas/` | Endpoints |
| `app/esquemas/` | Contratos de entrada e saída |
| `app/servicos/` | Regras e transação |
| `app/repositorios/` | Acesso a uma tabela |
| `app/modelos/` | Mapeamento das 16 tabelas |
| `app/ia/` | Contexto, prompts, assistente, alteração e geração |
| `app/mapas/` | Places, Routes e a matriz de ordem |
| `db/esquema.sql` | Esquema físico |
| `docs/` | Arquitetura, banco, IA e mapas |
| `tests/` | Suíte automatizada |

## Ambiente local

É preciso Python 3.12 e um PostgreSQL com o banco `viagen` vazio antes do script.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
createdb viagen
psql -d viagen -f db/esquema.sql
python -m app.verificar_banco
uvicorn app.main:criar_aplicacao --factory --reload
```

O `.env` não entra no Git. Os valores de `.env.example` são fictícios. Em `local`, com segredo JWT vazio, a aplicação sobe e nenhum token é assinado. Para entrar na conta, preencha `VIAGEN_JWT_SEGREDO` com pelo menos 32 caracteres. A documentação interativa fica em <http://127.0.0.1:8000/docs>. `GET /health` responde `{"status": "ok"}` e não consulta o banco.

`VIAGEN_CORS_ORIGENS` autoriza o navegador. O exemplo usa `http://localhost:3000`. Vazio não envia CORS. `*` é recusado.

A chave do Google no backend é privada e fica só no servidor. A chave do mapa no Next.js é outra, pública, restrita por referenciador. Sem `OPENAI_API_KEY` e `OPENAI_MODEL`, a API sobe e a chamada à IA responde indisponível, sem inventar roteiro.

## Testes

```bash
source .venv/bin/activate
python -m pytest
```

A integração usa o banco `viagen_auditoria`, criado pela própria suíte, e desfaz o que grava. Ela não limpa o banco `viagen`. Google e OpenAI são simulados. Não há linter, formatador nem verificador de tipos neste repositório.

## Contrato com o frontend

O Next.js em `ViaGen-FrontEnd` ainda não chama esta API. O formulário de planejamento guarda os campos no navegador, em camelCase, e junta vários destinos num texto só. A API espera um destino por requisição, nomes em snake_case e data `AAAA-MM-DD`. Os códigos de faixa (`nao_definido`, `ate_3000` e os demais) coincidem com as opções da tela.

Para o navegador em outra origem, `VIAGEN_CORS_ORIGENS` precisa incluir essa origem. O cliente envia `Authorization: Bearer`. O login devolve `token_de_acesso`, `tipo_do_token`, `expira_em` e `usuario`. Não há token de renovação. A página usa `limite` e `deslocamento`. O erro é `{"codigo", "mensagem"}`; a validação acrescenta `campos`. Identificadores são UUID. Recurso de outra conta responde `404`, o mesmo código de recurso inexistente.

## Produção

Não há receita de deploy neste repositório. O processo previsto, quando o ambiente existir, é:

```bash
uvicorn app.main:criar_aplicacao --factory --host 0.0.0.0 --port 8000
```

`VIAGEN_AMBIENTE` diferente de `local` exige o segredo JWT e oculta `/docs`. O banco remoto usa as mesmas variáveis `VIAGEN_BANCO_*`. O esquema atual se aplica uma vez, com `psql -f db/esquema.sql`, num banco vazio. Não há ferramenta de migração. A questão 25 precisa de decisão antes de introduzir uma.

Os logs saem em texto, no nível `INFO`, sem senha e sem chave. Uma falha inesperada responde `erro_interno` e não devolve o detalhe interno.

## Onde continuar

- Rotas: [docs/architecture/endpoints.md](docs/architecture/endpoints.md)
- Serviços: [docs/architecture/servicos.md](docs/architecture/servicos.md)
- Erros: [docs/validacao-e-erros.md](docs/validacao-e-erros.md)
- Banco: [docs/database/README.md](docs/database/README.md) e [db/README.md](db/README.md)
- IA: [docs/ai/README.md](docs/ai/README.md)
- Mapas: [docs/integracao-google-maps.md](docs/integracao-google-maps.md)
- Decisões em aberto: [docs/ai/12-questoes-em-aberto.md](docs/ai/12-questoes-em-aberto.md)
