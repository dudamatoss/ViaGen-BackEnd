# ViaGen Backend — instruções para agentes

O README.md traz a visão geral, a instalação, a execução e os testes; arquitetura, camadas, variáveis de ambiente, endpoints e integrações estão em `docs/arquitetura.md`. Este arquivo só fixa as regras que um agente de código precisa respeitar e aponta os documentos mantidos.

## Onde achar cada coisa

| Assunto | Onde |
| --- | --- |
| Visão geral, instalação, execução, testes | `README.md` |
| Pastas, camadas, variáveis, endpoints, integrações, segurança | `docs/arquitetura.md` |
| Contrato HTTP BE↔FE (BFF, CSRF, cookie, erros) | `docs/integracao-frontend.md` e o OpenAPI (`/docs` com `VIAGEN_AMBIENTE=local`) |
| Regras de negócio de cada serviço | `docs/regras-dos-servicos.md` |
| Sessão, troca de senha/e-mail, exclusão de conta, termos | `docs/sessao-e-conta.md` |
| Limites, cotas e regras de validação dos contratos (`VIAGEN_LIMITE_*`) | `docs/limites.md` |
| Google Maps (APIs, chaves, custo, script operacional) | `docs/integracao-google-maps.md` |
| Banco: modelo, dicionário, decisões DB-nn e regras RN-nn | `docs/database/README.md`, `docs/database/data-dictionary.md`, `docs/database/architecture-decisions.md`; físico em `db/esquema.sql` e `db/migracoes/` (procedimento em `db/README.md`) |
| IA: política de modelos, SDK, bibliotecas, questões abertas | `docs/ai/README.md` |
| IA: geração, assistente, decisões e arquitetura | `docs/ai/05-…`, `docs/ai/06-…`, `docs/ai/10-decisoes-arquiteturais.md`, `docs/ai/13-arquitetura-de-integracao.md` |
| LGPD | `docs/lgpd/mapeamento.md` |

## Antes de implementar IA

1. Ler `docs/ai/README.md` e o documento do assunto que for alterar.
2. Implementar somente decisões com status **aprovada** em `docs/ai/10-decisoes-arquiteturais.md`.
3. Se a mudança depender de uma questão listada como em aberto em `docs/ai/README.md`, parar e pedir decisão. Não escolher no lugar de quem mantém o produto.
4. Não instalar dependência fora do conjunto mínimo definido em `docs/ai/README.md` (LangChain, LangGraph, Agents SDK, banco vetorial) sem nova decisão aprovada.
5. Não apresentar roteiro ao usuário sem a validação descrita em `docs/ai/05-geracao-e-validacao-de-roteiros.md`.
6. Confirmar identificadores de modelo, esforço e preços na documentação oficial antes de fixá-los.
7. Atualizar `docs/ai/` na mesma mudança que alterar uma decisão, um limite ou um fluxo.

## Banco de dados

Antes de alterar o esquema, leia o dicionário de dados e as decisões. Não acrescente tabela, coluna nem migração fora do desenho aprovado sem autorização explícita; migration nova é um par aplicar/reverter em `db/migracoes/` mais a atualização de `db/esquema.sql` e do dicionário. O ORM não cria tabelas (`create_all` não é chamado). Tabelas, colunas e códigos ficam em português e curtos. Nunca aplicar migration no banco `viagen` sem autorização.

## Camadas e código

- Rota fina → serviço (regra + transação) → repositório (uma tabela) → modelo. `app/servicos/` **não** importa `app.ia` (`tests/test_camadas.py`).
- Toda rota exige `obter_usuario_atual`, exceto a lista explícita de públicas em `tests/test_contrato_de_autenticacao.py`.
- Importe do módulo que **define** o nome (`app/ia/composto/` não reexporta; `contexto_da_viagem`, `recomendacoes` e `resumo_da_alteracao` estão em `app/servicos/`).
- Argon2 roda em `app/senhas.py::em_executor_de_senhas`, nunca direto numa função `async`.

## Testes e custo

`python -m pytest -q` (~2 min). Integração usa o banco isolado `viagen_auditoria` (só um executor por vez; trava `!= "viagen"`). Google e OpenAI são simulados; baterias com chamada real são opt-in e custam. Não altere teste para fazê-lo passar.

## Convenções

- Documentação nova em português. Não gravar chave, prompt real de usuário nem corpo integral de roteiro em documento ou exemplo.
- Não tratar recomendação como aprovação.
- Fora do escopo sem autorização explícita: frontend (`ViaGen-FrontEnd`), novos endpoints de negócio, outro modelo de entidade do ORM, mudança de contrato HTTP incompatível.
