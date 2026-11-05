# ViaGen Backend

A aplicação FastAPI está em `app/main.py`. A composição das rotas está em `app/rotas/` e em `docs/architecture/endpoints.md`. As rotas publicadas são `GET /health`, `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login`, `GET /auth/me`, a própria conta em `/usuarios/{identificador}` (perfil, preferências, avisos e configuração), o planejamento em `/viagens` (viagem, destino, proposta, dia, parada e trajeto), o catálogo autenticado em `/lugares` e o assistente em `/viagens` (conversa, mensagem, geração, chamada à IA e aviso de roteiro). Validação e erros da API estão em `app/validacao.py`, `app/erros.py` e `docs/validacao-e-erros.md`. O padrão comum dos contratos está em `app/esquemas/base.py`, `app/esquemas/tipos.py` e `docs/architecture/schemas.md`. A base de inteligência artificial está em `docs/ai/`. O ambiente Python está em `.venv`. A conexão com o PostgreSQL está em `app/banco.py`. A infraestrutura do SQLAlchemy está em `app/persistencia.py` e o uso está em `docs/ambiente.md` e `docs/persistencia.md`. O acesso à tabela `usuarios` está em `app/repositorios/usuario.py`. O acesso à tabela `preferencias` está em `app/repositorios/preferencia.py`. O acesso à tabela `notificacoes` está em `app/repositorios/notificacao.py`. O acesso à tabela `configuracoes` está em `app/repositorios/configuracao.py`. O acesso à tabela `viagens` está em `app/repositorios/viagem.py`. O acesso à tabela `destinos` está em `app/repositorios/destino.py`. O acesso à tabela `propostas` está em `app/repositorios/proposta.py`. O acesso à tabela `dias_roteiro` está em `app/repositorios/dia_roteiro.py`. O acesso à tabela `paradas` está em `app/repositorios/parada.py`. O acesso à tabela `lugares` está em `app/repositorios/lugar.py`. O acesso à tabela `trajetos` está em `app/repositorios/trajeto.py`. O acesso à tabela `conversas` está em `app/repositorios/conversa.py`. O acesso à tabela `mensagens` está em `app/repositorios/mensagem.py`. O acesso à tabela `geracoes` está em `app/repositorios/geracao.py`. O acesso à tabela `chamadas_ia` está em `app/repositorios/chamada_ia.py`. O acesso à tabela `avisos_roteiro` está em `app/repositorios/aviso_roteiro.py`. A coordenação dos serviços está em `app/servicos/base.py` e em `docs/architecture/servicos.md`. O serviço da conta está em `app/servicos/usuario.py`. Os contratos dessa conta estão em `app/esquemas/usuario.py`. O serviço das preferências está em `app/servicos/preferencia.py`. Os contratos das preferências estão em `app/esquemas/preferencia.py`. O serviço das viagens está em `app/servicos/viagem.py`. Os contratos das viagens estão em `app/esquemas/viagem.py`. O serviço dos destinos está em `app/servicos/destino.py`. Os contratos dos destinos estão em `app/esquemas/destino.py`. O serviço das propostas está em `app/servicos/proposta.py`. Os contratos das propostas estão em `app/esquemas/proposta.py`. O serviço dos dias de roteiro está em `app/servicos/dia_roteiro.py`. Os contratos dos dias estão em `app/esquemas/dia_roteiro.py`. O serviço das paradas está em `app/servicos/parada.py`. Os contratos das paradas estão em `app/esquemas/parada.py`. O serviço dos lugares está em `app/servicos/lugar.py`. Os contratos dos lugares estão em `app/esquemas/lugar.py`. O serviço dos trajetos está em `app/servicos/trajeto.py`. Os contratos dos trajetos estão em `app/esquemas/trajeto.py`. O serviço das conversas está em `app/servicos/conversa.py`. Os contratos das conversas estão em `app/esquemas/conversa.py`. O serviço das mensagens está em `app/servicos/mensagem.py`. Os contratos das mensagens estão em `app/esquemas/mensagem.py`. O serviço das gerações está em `app/servicos/geracao.py`. Os contratos das gerações estão em `app/esquemas/geracao.py`. O serviço das chamadas à IA está em `app/servicos/chamada_ia.py`. Os contratos das chamadas estão em `app/esquemas/chamada_ia.py`. O serviço dos avisos do roteiro está em `app/servicos/aviso_roteiro.py`. Os contratos dos avisos estão em `app/esquemas/aviso_roteiro.py`. O serviço das notificações está em `app/servicos/notificacao.py`. Os contratos das notificações estão em `app/esquemas/notificacao.py`. O serviço das configurações da conta está em `app/servicos/configuracao.py`.

## Antes de implementar IA

1. Ler `docs/ai/README.md`.
2. Ler o estudo do assunto que for alterar.
3. Implementar somente decisões com status **aprovada** em `docs/ai/10-decisoes-arquiteturais.md`.
4. Se a mudança depender de `docs/ai/12-questoes-em-aberto.md`, parar e pedir decisão. Não escolher no lugar de quem mantém o produto.
5. Não instalar dependência que `docs/ai/09-comparacao-de-bibliotecas.md` deixa fora do conjunto mínimo, salvo nova decisão aprovada.
6. Não apresentar roteiro ao usuário sem a validação descrita em `docs/ai/05-geracao-e-validacao-de-roteiros.md`.
7. Confirmar identificadores de modelo, esforço aceito e preços na documentação oficial antes de fixá-los. O recorte de 19 de outubro de 2026 pode ter envelhecido.
8. Atualizar `docs/ai/` na mesma mudança que alterar uma decisão, um limite ou um fluxo.

## Banco de dados

A modelagem lógica está em `docs/database/README.md`. As decisões DB-01 a DB-12 foram confirmadas em 21 de outubro de 2026 para o desenho das 16 tabelas. O esquema físico está em `db/esquema.sql`, no banco `viagen`. Tabelas, colunas e códigos do modelo ficam em português e curtos.

Antes de alterar o esquema, leia o dicionário e as decisões. Não acrescente tabela, coluna nem migração fora desse desenho sem autorização explícita. As pendências de produto em `docs/database/architecture-decisions.md` continuam em aberto.

## Ambiente

Python 3.12 e o driver psycopg 3 estão aceitos em E1 e E2 de `docs/ai/10-decisoes-arquiteturais.md`. A infraestrutura assíncrona do SQLAlchemy está aceita em E3. A forma de migração continua em aberto. O SDK `openai` 3.45.0 está instalado para o cliente em `app/ia/`. O contexto da viagem está em `app/ia/contexto.py`. A estrutura de prompts está em `app/ia/prompts/`. A geração de um rascunho está em `app/ia/orquestrador.py` e em `POST /viagens/{id_da_viagem}/geracoes/roteiro`. Ela não publica a proposta. O turno do assistente está em `app/ia/assistente.py` e em `POST /viagens/{id_da_viagem}/assistente`. A interpretação de uma alteração está em `app/ia/alteracao.py` e volta no mesmo turno. Ela não executa a alteração. Não instalar LangChain, LangGraph nem Agents SDK. Não acrescentar execução automática de roteiro nem outra chamada de produto sem decisão aprovada.

## Fora desta fase até autorização explícita

- Frontend, inclusive o repositório `ViaGen-FrontEnd`
- Endpoints de negócio, como cadastro, viagem e roteiro
- Outro modelo de entidade do ORM, além de `Usuario`, `Preferencia`, `Notificacao`, `Configuracao`, `Viagem`, `Destino`, `Proposta`, `DiaRoteiro`, `Parada`, `Lugar`, `Trajeto`, `Conversa`, `Mensagem`, `Geracao`, `ChamadaIA` e `AvisoRoteiro`
- Tabela, coluna ou migração além de `db/esquema.sql`

## Convenções

- Escrever documentação nova de IA e de banco em português, neste diretório. Nomes de tabela, coluna e código do modelo também ficam em português e curtos.
- Não gravar chave, prompt real de usuário nem corpo integral de roteiro em documento ou exemplo commitado.
- Não tratar recomendação como aprovação.
