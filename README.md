# ViaGen Backend

API do planejamento de viagens. A pessoa autentica a conta, grava a viagem e o roteiro, e pode pedir um rascunho à IA, uma leitura de lugares ou deslocamento, e uma proposta de ordem para um dia. A sugestão externa não substitui o que já está gravado.

O estado abaixo descreve o backend em 6 de novembro de 2026. A ligação com o frontend foi revista em 7 de novembro de 2026 (etapa 134). Decisões ainda abertas não estão tratadas como aprovadas.

## Estado

| Área | Estado |
| --- | --- |
| Conta, login e JWT | Concluída para o token de acesso. Não há renovação nem exclusão da conta |
| Viagem, destino, proposta, dia, parada, lugar e trajeto | Concluída nas rotas publicadas |
| Places, Routes e proposta de ordem de um dia | Concluída como leitura. A ordem sugerida não é gravada |
| Assistente e geração de rascunho | Parcial. A alteração executável espera confirmação e então grava. A geração não consulta o Google |
| Publicação do roteiro e otimização automática | Pendente. D4, D14 e a questão 16 continuam sem aprovação |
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
| `app/modelos/` | Mapeamento das 18 tabelas |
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

O `.env` não entra no Git. Os valores de `.env.example` são fictícios. Em `local`, com segredo JWT vazio, a aplicação sobe e nenhum token é assinado. Para entrar na conta, preencha `VIAGEN_JWT_SEGREDO` com pelo menos 32 caracteres. A documentação interativa só existe com `VIAGEN_AMBIENTE=local` (o `.env.example` já define) e fica em <http://127.0.0.1:8000/docs>. `GET /health` responde `{"status": "ok"}` e não consulta o banco.

`VIAGEN_CORS_ORIGENS` autoriza o navegador. O exemplo usa `http://localhost:3000`. Vazio não envia CORS. `*` é recusado.

A chave do Google no backend é privada e fica só no servidor. A chave do mapa no Next.js é outra, pública, restrita por referenciador. Sem `OPENAI_API_KEY` e `OPENAI_MODEL`, a API sobe e a chamada à IA responde indisponível, sem inventar roteiro.

## Testes

```bash
source .venv/bin/activate
python -m pytest
```

A integração usa o banco `viagen_auditoria`, criado pela própria suíte, e desfaz o que grava. Ela não limpa o banco `viagen`. Google e OpenAI são simulados. Não há linter, formatador nem verificador de tipos neste repositório.

## Contrato com o frontend

O Next.js em `ViaGen-FrontEnd` chama esta API pelo servidor, não pelo navegador. O estado atual da ligação está no repositório irmão, em `docs/integracao-frontend.md`. A auditoria inicial (etapa 121) permanece neste repositório, no mesmo caminho, como registro do plano.

O navegador fala com rotas `/api` do Next.js. O Next.js envia `Authorization: Bearer` e traduz camelCase da tela para snake_case desta API. Destinos entram um por requisição. A data é `AAAA-MM-DD`. Os códigos de faixa (`nao_definido`, `ate_3000` e os demais) coincidem com as opções da tela.

`VIAGEN_CORS_ORIGENS` só importa se o navegador chamar esta API direto. O BFF do Next.js não usa CORS. O login devolve `token_de_acesso`, `tipo_do_token`, `expira_em` e `usuario`. Não há token de renovação. Listas usam `limite` e `deslocamento`. O erro é `{"codigo", "mensagem"}`; a validação acrescenta `campos`. Identificadores são UUID. Recurso de outra conta responde `404`, o mesmo código de recurso inexistente.

## Produção

Não há receita de deploy neste repositório. O processo previsto, quando o ambiente existir, é:

```bash
uvicorn app.main:criar_aplicacao --factory --host 127.0.0.1 --port 8000
```

A API não deve ficar exposta à internet. Rode-a só na rede interna: `127.0.0.1` quando o Next.js (BFF) roda na mesma máquina, ou o endereço de uma rede privada atrás do BFF. Não use `--host 0.0.0.0` sem firewall que limite o acesso ao BFF. O navegador fala com o BFF, não com esta API.

`VIAGEN_AMBIENTE` tem padrão `producao`: sem a variável, o segredo JWT é obrigatório e `/docs`, `/redoc` e `/openapi.json` ficam desligados. Só `VIAGEN_AMBIENTE=local` explícito liga a documentação. O banco remoto usa as mesmas variáveis `VIAGEN_BANCO_*`. O esquema atual se aplica uma vez, com `psql -f db/esquema.sql`, num banco vazio. Não há ferramenta de migração. A questão 25 precisa de decisão antes de introduzir uma.

Os logs saem em texto, no nível `INFO`, sem senha e sem chave. Uma falha inesperada responde `erro_interno` e não devolve o detalhe interno.

## Onde continuar

- Limites e cotas: [docs/limites.md](docs/limites.md)
- Rotas: [docs/architecture/endpoints.md](docs/architecture/endpoints.md)
- Serviços: [docs/architecture/servicos.md](docs/architecture/servicos.md)
- Erros: [docs/validacao-e-erros.md](docs/validacao-e-erros.md)
- Banco: [docs/database/README.md](docs/database/README.md) e [db/README.md](db/README.md)
- IA: [docs/ai/README.md](docs/ai/README.md)
- Mapas: [docs/integracao-google-maps.md](docs/integracao-google-maps.md)
- Frontend: [docs/integracao-frontend.md](docs/integracao-frontend.md)
- Decisões em aberto: [docs/ai/12-questoes-em-aberto.md](docs/ai/12-questoes-em-aberto.md)
