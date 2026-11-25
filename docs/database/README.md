# Modelo de dados — ViaGen

Modelo do PostgreSQL do ViaGen (banco `viagen`, 19 tabelas). A fonte física é [`db/esquema.sql`](../../db/esquema.sql) mais os scripts de [`db/migracoes/`](../../db/migracoes/); como subir o servidor local está em [`db/README.md`](../../db/README.md). Em divergência entre este texto e o banco, vale o banco.

Tabelas, colunas, índices e códigos estão em português e são curtos. Os tipos (`uuid`, `text`, `timestamptz`...) continuam como o PostgreSQL os nomeia, e marcas de serviço (como `openai` e o identificador de um modelo) não são traduzidas.

## Documentos

| Arquivo | Conteúdo |
| --- | --- |
| Este README | Visão por domínio, tabelas, relacionamentos, cardinalidades e mapa requisito para tabela |
| [data-dictionary.md](data-dictionary.md) | Lista normativa de tabelas, colunas, tipos, padrões, `CHECK`, índices e códigos gravados |
| [architecture-decisions.md](architecture-decisions.md) | Decisões DB-01 a DB-22, rejeitadas, pendências e regras de integridade (RN-nn) |
| [diagrams/](diagrams/) | Diagramas Mermaid ER (tabela abaixo) |
| [../lgpd/mapeamento.md](../lgpd/mapeamento.md) | Dados pessoais, retenção, exclusão e a seção de segurança e privacidade do modelo |

## Domínios

| Domínio | Responsabilidade | Tabelas |
| --- | --- | --- |
| Conta | Identidade, senha, perfil, preferências, avisos, aparência e versão da sessão e dos termos | `usuarios`, `preferencias`, `notificacoes`, `configuracoes` |
| Viagem | Pedido, destinos, pontos escolhidos, propostas versionadas, dias e paradas, trechos de hospedagem | `viagens`, `destinos`, `pontos_destino`, `propostas`, `dias_roteiro`, `paradas`, `trechos_da_hospedagem` |
| Lugar | Catálogo geográfico compartilhado e trajetos entre paradas | `lugares`, `trajetos` |
| Assistente e IA | Conversa visível, tentativa de gerar, chamada ao modelo, avisos de validação e confirmação de alteração | `conversas`, `mensagens`, `geracoes`, `chamadas_ia`, `avisos_roteiro`, `confirmacoes` |

Chaves primárias são `uuid` (`gen_random_uuid()`). Instantes são `timestamptz`; data da viagem e do dia são `date`; horário da parada é `time` sem fuso; coordenadas são `numeric(9,6)`; custo de chamada é `numeric(12,6)`; moeda é `char(3)` com padrão `BRL`.

## Ideias centrais do modelo

- **Viagem e proposta são coisas diferentes.** `viagens` guarda o que a pessoa pediu e permanece estável. Cada geração ou ajuste cria uma `propostas` (versão do roteiro, com `status_exibicao`). A lista mostra a proposta com `atual` verdadeiro, no máximo uma por viagem, e só `aprovado` ou `aprovado_com_ressalvas` pode ser `atual`. Uma tentativa bloqueada ou que falhou não substitui a proposta visível. Alternativas descartadas: linha única substituída a cada geração (perde o histórico do assistente) e JSON único do roteiro (esconde dia, ordem e lugar das restrições do banco; foi o formato do backend .NET anterior).
- **Dias e paradas normalizados.** Cada proposta tem dias numerados de 1, e cada dia tem paradas numeradas de 1. A ordem é a posição, não a ordem física das linhas. `data_dia` é gravada no dia (início da proposta mais o número do dia menos 1) para não recalcular o passado se a data da viagem mudar. A coerência é regra de aplicação (RN-16).
- **Horário da parada é hora local do destino** (`time`, sem fuso). A cidade e o país ficam na parada mesmo sem Place ID.
- **Lugar é catálogo compartilhado e opcional.** `lugares` não tem dono; várias viagens apontam para o mesmo `id_google`. A parada continua existindo se o reconhecimento falhar (`id_lugar` nulo, `nome_da_parada` obrigatório). O Place ID de `destinos.id_google_cidade` e de `pontos_destino.id_google` é identificador externo, não chave de `lugares`. A grade semanal de funcionamento do Google não é copiada: a parada guarda só o resultado da checagem (`horario_visita`). Sem PostGIS: a distância vem da Routes API, não de consulta espacial. Sem polilinha.
- **Preferências do perfil não são copiadas para a viagem.** A geração junta as duas fontes; mudar o perfil não reescreve propostas antigas. Interesses e destinos a evitar são texto livre.
- **Orçamento por pessoa.** A faixa é um código; só `personalizado` guarda valor em `orcamento_por_pessoa`. Não há preço de voo ou hotel.
- **Histórico visível separado da telemetria.** `mensagens` é a fala exibida; `chamadas_ia` guarda fornecedor, modelo, esforço, contagens, custo e código curto de erro, sem prompt nem resposta integral. Fornecedor e modelo são texto, sem tabela de checkpoint de biblioteca.
- **Exclusão física em cascata**, sem lixeira. Lugares compartilhados ficam (`RESTRICT`).
- **Hospedagem e aeroportos (Tarefa 12).** Aeroportos da viagem são `lugares`; `trechos_da_hospedagem` guarda a ida e o retorno que fecham cada dia e é cache recalculável (decisão DB-22).

## Relacionamentos e cardinalidades

Onde a aplicação é mais estrita que o banco, a diferença está na última coluna.

| Origem | Destino | Cardinalidade | Ao apagar o pai | Observação |
| --- | --- | --- | --- | --- |
| `usuarios` | `preferencias` | 1 para 0..1 | `CASCADE` | PK compartilhada; existe só depois que a pessoa salva a seção |
| `usuarios` | `notificacoes`, `configuracoes` | 1 para 1 na aplicação, 0..1 no banco | `CASCADE` | PK compartilhada; a linha nasce no cadastro (o banco não obriga) |
| `usuarios` | `viagens` | 1 para 0..N | `CASCADE` | Posse |
| `usuarios` | `confirmacoes` | 1 para 0..N | `CASCADE` | Outra conta não lê a linha |
| `viagens` | `lugares` (partida, aeroporto de chegada, aeroporto de saída) | 0..N para 0..1 cada | `RESTRICT` | Partida e aeroportos podem ficar só com texto ou nulos |
| `viagens` | `destinos` | 1 para 1..N na aplicação, 0..N no banco | `CASCADE` | `ordem_do_destino` ordena, único na viagem |
| `destinos` | `lugares` | 0..N para 0..1 | `RESTRICT` | Reconhecimento posterior |
| `destinos` | `pontos_destino` | 1 para 0..N | `CASCADE` | Único `(id_do_destino, ordem)` e `(id_do_destino, id_google)`; destino antigo não tem pontos |
| `viagens` | `propostas` | 1 para 0..N | `CASCADE` | Zero até a primeira geração publicar; no máximo uma `atual` |
| `propostas` | `dias_roteiro` | 1 para 0..N | `CASCADE` | Publicada exige um dia por `quantidade_de_dias` |
| `dias_roteiro` | `paradas` | 1 para 0..N | `CASCADE` | `ordem_no_dia` ordena |
| `paradas` | `lugares` | 0..N para 0..1 | `RESTRICT` | A parada vale sem código do Google |
| `paradas` | `trajetos` (saída e chegada) | 1 para 0..1 em cada ponta | `CASCADE` | `id_saida` e `id_chegada` únicos; a última do dia não tem saída |
| `dias_roteiro` | `trechos_da_hospedagem` | 1 para 0..2 | `CASCADE` | Único `(id_do_dia, papel)`: uma `ida` e um `retorno` |
| `paradas`, `lugares` | `trechos_da_hospedagem` | 1 para 0..N cada | `CASCADE` (parada), `RESTRICT` (lugar) | Primeira ou última parada; hotel ou aeroporto |
| `viagens` | `conversas` | 1 para 0..1 | `CASCADE` | `id_da_viagem` único; nasce ao abrir o assistente |
| `conversas` | `mensagens` | 1 para 0..N | `CASCADE` | `ordem_da_mensagem` ordena |
| `viagens` | `geracoes` | 1 para 0..N | `CASCADE` | A tentativa precede a proposta |
| `geracoes` | `mensagens` | 0..N para 0..1 | `SET NULL` | Só o ajuste do assistente aponta mensagem |
| `geracoes` | `propostas` | 0..1 para 0..1 | `SET NULL` | `id_proposta_gerada` único; bloqueada ou falha não tem proposta |
| `geracoes` | `chamadas_ia` | 1 para 0..N | `CASCADE` | `ordem_da_chamada` único na tentativa |
| `propostas` | `avisos_roteiro` | 1 para 0..N | `CASCADE` | Aprovado sem aviso pode ter zero |
| `avisos_roteiro` | `paradas` | 0..N para 0..1 | `CASCADE` | Problema de forma pode não ter parada |
| `avisos_roteiro` | `chamadas_ia` | 0..N para 0..1 | `SET NULL` | A checagem de mapa pode não ser chamada de modelo |
| `viagens`, `propostas` | `confirmacoes` | 1 para 0..N cada | `CASCADE` | A execução exige a proposta vigente e `estado` igual |
| `geracoes` | `confirmacoes` | 0..1 para 0..N | `SET NULL` | Turno que apresentou o plano |

Não há muitos-para-muitos. A atualização de chave primária fica em `NO ACTION` (o `uuid` não muda). Não há ciclo obrigatório entre proposta e tentativa: a tentativa aponta para a proposta, e a proposta não aponta de volta.

Índices além das chaves primárias (nomes de `db/esquema.sql`; os `UNIQUE` de cada tabela têm nome `indice_unico_*`/`indice_unica_*` e estão no dicionário): `indice_unico_email_do_usuario` (`lower(email)`); `indice_viagens_do_usuario_por_data`, `indice_lugar_de_partida`, `indice_aeroporto_de_chegada`, `indice_aeroporto_de_saida` (viagens); `indice_lugar_do_destino`; `indice_uma_proposta_atual_por_viagem` (único parcial: `WHERE atual`); `indice_lugar_da_parada`; `indice_trecho_da_hospedagem_parada`, `indice_trecho_da_hospedagem_lugar`; `indice_geracoes_da_viagem_por_data`, `indice_geracoes_em_aberto` (parcial: `pendente`/`em_andamento`), `indice_mensagem_da_geracao`; `indice_chamadas_por_data_inicio`; `indice_avisos_da_proposta`, `indice_avisos_da_chamada`, `indice_avisos_da_parada`; `indice_confirmacoes_pendentes` (parcial: `situacao = 'pendente'`). `confirmacoes.id_do_usuario`, `.id_proposta` e `.id_geracao` **não têm índice próprio** (decisão pendente, ver README raiz).

## Requisito para tabela

Só o que ainda orienta o desenho. Status: confirmado (campo ou ação na interface/proposta), inferido (necessário para a função se gravar de forma consistente), pendente (sem tabela de propósito).

| Funcionalidade | Tabelas | Status |
| --- | --- | --- |
| Cadastro, login, perfil, troca de senha, sessão por versão do token | `usuarios` | Confirmado |
| Preferências de viagem | `preferencias` | Confirmado |
| Avisos; idioma, aparência e tamanho da fonte | `notificacoes`; `configuracoes` | Confirmado |
| Excluir conta (irreversível) | cascata a partir de `usuarios` | Confirmado |
| Pedido de planejamento, vários destinos, pontos escolhidos | `viagens`, `destinos`, `pontos_destino` | Confirmado |
| Orçamento por pessoa | `viagens.faixa_de_orcamento`, `orcamento_por_pessoa`, `moeda` | Confirmado |
| Voo (aeroportos e horas), hospedagem e trechos | `viagens`, `paradas`, `trechos_da_hospedagem` | Confirmado (Tarefa 12). Cotação de voo, hotel e preço de pacote continuam sem tabela |
| Roteiro por dia e versões | `propostas`, `dias_roteiro`, `paradas` | Confirmado e inferido |
| Lugar do Google, trajeto e horário de funcionamento | `lugares`, `trajetos`, `paradas.horario_visita` | Inferido |
| Assistente (conversa, mensagens) | `conversas`, `mensagens` | Confirmado |
| Tentativa de gerar, chamada ao modelo, validação | `geracoes`, `chamadas_ia`, `propostas`, `avisos_roteiro` | Inferido |
| Alteração do assistente com confirmação de uso único | `confirmacoes` | Confirmado (DB-16) |
| Isolamento entre usuários, minimização | cadeia de FKs a partir de `viagens.id_do_usuario`; sem prompt nem resposta bruta | Confirmado e inferido |

### O que não tem tabela, de propósito

- **Favoritos.** Não há tela, tipo nem texto de proposta. A recomendação é a própria proposta `atual`; não existe entidade paralela.
- Voos, hospedagem cotada e preço "a partir de" (texto da home, sem campo no formulário nem na proposta).
- CPF, endereço e nascimento (só no backend .NET anterior), PDF do roteiro e polilinha da rota (não há mapa na interface).
- Sessão persistida (a revogação usa `usuarios.versao_do_token`), trilha de auditoria administrativa, prompt completo e checkpoint de biblioteca de orquestração.
- Roteiros populares e sugestões prontas do assistente são conteúdo fixo da interface.

## Diagramas

Arquivos [Mermaid ER Diagram](https://mermaid.js.org/syntax/entityRelationshipDiagram.html), abertos no GitHub, na pré-visualização Markdown do editor ou em <https://mermaid.live>.

| Arquivo | Papel |
| --- | --- |
| [visao-dos-dominios.mmd](diagrams/visao-dos-dominios.mmd) | Mapa parcial dos domínios, sem destinos, mensagens, confirmações nem trechos |
| [usuarios-e-preferencias.mmd](diagrams/usuarios-e-preferencias.mmd) | Conta, preferências, avisos e configurações |
| [viagens-e-roteiros.mmd](diagrams/viagens-e-roteiros.mmd) | Viagem, destinos, pontos, propostas, dias e paradas |
| [lugares-e-trajetos.mmd](diagrams/lugares-e-trajetos.mmd) | Lugares, aeroportos, trajetos e trechos da hospedagem |
| [assistente-e-ia.mmd](diagrams/assistente-e-ia.mmd) | Conversa, tentativa, chamada ao modelo, validação e confirmações |
| [modelo-relacional-completo.mmd](diagrams/modelo-relacional-completo.mmd) | As 19 tabelas, só com chaves e estado |

O diagrama completo não repete todos os atributos; o dicionário e os diagramas por domínio o fazem. Para atualizar um diagrama, edite o `.mmd` e o dicionário no mesmo trabalho: nome de tabela, chave e cardinalidade precisam permanecer iguais. O dicionário prevalece sobre o diagrama. Não há renderizador Mermaid instalado nesta máquina (`mmdc`); a exportação para SVG ou PDF fica para quem o tiver.

## O que este modelo não faz

- Não escolhe a ferramenta de migração. Mudanças entram por script SQL incremental em `db/migracoes/`, com par `...-reverter.sql`, sem instalar ORM de migração (questão 25 de `docs/ai/README.md#questões-em-aberto`).
- Não implementa controle de acesso: a autorização é do backend (RN-02).
- Não marca como confirmada função que só aparece em texto de marketing ou no backend .NET antigo. O esquema desse repositório irmão não foi copiado (ver [architecture-decisions.md](architecture-decisions.md)).

A reversão da migration da Tarefa 12 tem trava de proteção; os detalhes estão em DB-22 de [architecture-decisions.md](architecture-decisions.md).

## Correspondência de IDs antigos

Para quem tiver links ou citações anteriores à consolidação da Tarefa 14 (Etapa 4):

| ID antigo | Onde está o fato hoje |
| --- | --- |
| `RN-05` (data de início obrigatória) | Incorporado ao `RN-04` em `architecture-decisions.md` (seção "Regras de integridade": inteiros maiores que zero **e** data de início obrigatória, `CHECK`/`NOT NULL`) |
| `RN-23` do lugar (`id_google` único) | Renumerado `RN-45` (o `RN-23` ficou só para o destino); `RN-45` a `RN-49` são novos |
| `RF-U01` … `RF-xx` (38 requisitos da matriz antiga `requirements-matrix.md`) | Condensados na tabela "Requisito para tabela" deste documento; a coluna "evidência no frontend" (nomes de tipos do FE) foi descartada por não ser verificável daqui |
| `AUD-19` (padrão `producao`, docs só em `local`) | README raiz, "Variáveis de ambiente" (`VIAGEN_AMBIENTE`); teste em `tests/test_aplicacao.py`; comentário em `app/configuracao.py` |
| `D20` (aviso de horários sobrepostos no `roteiro-completo`) | `docs/integracao-frontend.md` (seção do `roteiro-completo`, `dias[].avisos`); regra `RN-19` (horários do dia não se sobrepõem) em `architecture-decisions.md` |
| `R3` / `M7` (PATCH manual que muda nome ou lugar da parada limpa o conteúdo anterior) | `docs/integracao-frontend.md`, "Conteúdo da atividade" |
| Documentos antigos de `docs/database/`: `business-rules`, `conceptual-model`, `logical-model`, `relationships-and-cardinalities`, `requirements-matrix`, `auditoria`, `security-and-privacy` | Ver a tabela de destino no relatório da Etapa 4 (`etapas/e4-be.md`) e as seções deste documento, `architecture-decisions.md` e `docs/lgpd/mapeamento.md` §17 |
