# Auditoria do banco existente

Data: 21 de outubro de 2026. Esta auditoria só leu a estrutura. Nenhuma tabela, coluna, índice ou registro foi alterado.

O banco consultado é o `viagen`, no PostgreSQL 18.4 local, porta `5432`. O catálogo `public` tem 16 tabelas, 133 colunas e 22 chaves estrangeiras. As 16 tabelas estavam vazias. A única extensão instalada é `plpgsql`, que já vem com o PostgreSQL. Não há `postgis`, `citext`, `pgvector`, `jsonb`, gatilho nem row level security.

O script que criou esse banco é [`db/esquema.sql`](../../db/esquema.sql). Ele foi aplicado com `psql` sobre um cluster iniciado com `initdb` do PostgreSQL 18, no usuário do sistema. Não há ORM, Alembic, Docker nem outra ferramenta de migração neste repositório. O diretório de dados fica fora do Git, em `~/Library/Application Support/ViaGen/pgdata`. A conexão local não usa senha gravada no repositório.

A lista normativa de colunas continua sendo [data-dictionary.md](data-dictionary.md). O banco lido coincide com esse dicionário e com o script. Os desencontros encontrados estão nos diagramas e no contrato com a tela, não nas tabelas.

## 1. Resumo da estrutura encontrada

Quatro grupos:

| Grupo | Tabelas |
| --- | --- |
| Conta | `usuarios`, `preferencias`, `notificacoes`, `configuracoes` |
| Viagem | `viagens`, `destinos`, `propostas`, `dias_roteiro`, `paradas` |
| Lugar | `lugares`, `trajetos` |
| Assistente e IA | `conversas`, `mensagens`, `geracoes`, `chamadas_ia`, `avisos_roteiro` |

Toda chave primária é `uuid`, com `gen_random_uuid()`. Instantes são `timestamptz`. A data da viagem e a data de cada dia são `date`. O horário da parada é `time` sem fuso. Coordenadas são `numeric(9,6)`. Custo de chamada é `numeric(12,6)`. Moeda é `char(3)`, padrão `BRL`. Sigla de país é `char(2)`.

Não há tabela de favoritos, voos, hospedagem, preço, sessão, auditoria administrativa, polilinha nem checkpoint de biblioteca.

## 2. Tabelas e relacionamentos

A cardinalidade abaixo é a que o banco garante. Onde a aplicação precisa ser mais estrita, isso já está em [relationships-and-cardinalities.md](relationships-and-cardinalities.md).

| Origem | Destino | No banco | Ao apagar o pai |
| --- | --- | --- | --- |
| `usuarios` | `preferencias`, `notificacoes`, `configuracoes` | 1 para 0..1 | `CASCADE` |
| `usuarios` | `viagens` | 1 para 0..N | `CASCADE` |
| `viagens` | `destinos`, `propostas`, `geracoes` | 1 para 0..N | `CASCADE` |
| `viagens` | `conversas` | 1 para 0..1 | `CASCADE` |
| `viagens`, `destinos`, `paradas` | `lugares` | muitos para 0..1 | `RESTRICT` |
| `propostas` | `dias_roteiro`, `avisos_roteiro` | 1 para 0..N | `CASCADE` |
| `dias_roteiro` | `paradas` | 1 para 0..N | `CASCADE` |
| `paradas` | `trajetos` pela saída e pela chegada | 1 para 0..1 em cada ponta | `CASCADE` |
| `conversas` | `mensagens` | 1 para 0..N | `CASCADE` |
| `geracoes` | `mensagens` | 0..N para 0..1 | `SET NULL` |
| `geracoes` | `propostas` | 0..1 para 0..1 | `SET NULL` |
| `geracoes` | `chamadas_ia` | 1 para 0..N | `CASCADE` |
| `avisos_roteiro` | `chamadas_ia` | 0..N para 0..1 | `SET NULL` |
| `avisos_roteiro` | `paradas` | 0..N para 0..1 | `CASCADE` |

Não há relacionamento muitos-para-muitos. Atualizar uma chave primária fica em `NO ACTION`. O `uuid` não muda.

Integridade conferida no catálogo:

- E-mail único por `lower(email)`, no índice `indice_unico_email_do_usuario`. Não é uma restrição `UNIQUE` na coluna crua.
- No máximo uma proposta com `atual` verdadeiro por viagem, no índice parcial `indice_uma_proposta_atual_por_viagem`.
- Proposta visível só se `status_exibicao` for `aprovado` ou `aprovado_com_ressalvas`, no `CHECK propostas_atual_so_se_aprovada`.
- Dias e viajantes maiores que zero. Ordens e números maiores que zero.
- Faixa, estilo, acomodação, aparência, idioma, status, motivo, resultado, conferência e decisão limitados por `CHECK`.
- Latitude entre -90 e 90. Longitude entre -180 e 180.
- Saída e chegada do trajeto diferentes. Cada uma única na tabela.
- Distância, tempo, pedaços e custo, quando preenchidos, não negativos.
- `id_google` único. Uma conversa por viagem. Uma proposta gerada por tentativa.

O banco não obriga a linha de `notificacoes` nem a de `configuracoes` a nascer junto com a conta. Também não obriga ao menos um destino, a sequência de dias sem buraco, o par de coordenadas preenchido junto, nem o trajeto entre paradas consecutivas do mesmo dia. Essas regras continuam na aplicação, como [business-rules.md](business-rules.md) já descreve.

## 3. Comparação com os requisitos

A origem de cada item está em [requirements-matrix.md](requirements-matrix.md). Funcionalidade que só aparece em texto de marketing da home, ou no backend .NET antigo, não foi tratada como requisito confirmado.

| ID | Requisito | Classificação | Leitura |
| --- | --- | --- | --- |
| RF-U01 | Cadastro | Atendido | `usuarios` guarda nome, e-mail, hash e aceite dos termos |
| RF-U02 | Login | Atendido | E-mail comparável sem maiúsculas. A senha digitada não é coluna |
| RF-U03 | Perfil | Atendido | Telefone, país e caminho da foto são opcionais, como a tela |
| RF-U04 | Preferências de viagem | Parcialmente atendido | A tabela existe. Os valores que a tela envia hoje não passam no `CHECK` |
| RF-U05 | Notificações | Atendido | Três booleanos. Padrão do banco igual ao perfil de exemplo: roteiro e lembrete ligados, novidades desligadas |
| RF-U06 | Idioma e aparência | Atendido | Só `pt-BR`. Aparência `claro`, `escuro` ou `sistema`. A aparência também fica no `localStorage` |
| RF-U07 | Troca de senha | Parcialmente atendido | Só o hash novo cabe na coluna. O mínimo de 8 caracteres é regra da tela, não do banco |
| RF-U08 | Excluir conta | Atendido na estrutura | A cascata apaga a conta e os filhos. A ação na interface ainda responde que a exclusão não está disponível |
| RF-U09 | Sessão | Pendente de confirmação | O botão de sair existe. Não há tabela de sessão. JWT sem estado não exige uma |
| RF-U10 | CPF, endereço e nascimento | Pendente de confirmação | Só existiam no backend .NET antigo. Continuam de fora |
| RF-V01 | Pedido de planejamento | Atendido | `viagens` e `destinos` cobrem o formulário |
| RF-V02 | Vários destinos | Parcialmente atendido | A tabela ordena vários nomes. A regra de separar o texto, inclusive “Washington, D.C.”, continua aberta |
| RF-V03 | Cartão do roteiro | Parcialmente atendido | Capa, resumo, dias e viajantes cabem. O cartão da tela ainda é um destino só |
| RF-V04 | Lista, detalhe e exclusão | Atendido na estrutura | Identificador estável e exclusão física em cascata |
| RF-V05 | Roteiro por dia | Atendido na estrutura | `dias_roteiro` e `paradas` existem. A página de detalhe ainda não mostra os dias |
| RF-V06 | Versões do roteiro | Atendido | `propostas`, com no máximo uma `atual` |
| RF-V07 | Faixa de orçamento | Parcialmente atendido na auditoria de 21 de outubro | Os seis códigos daquela tela estão no `CHECK`. Em 14 de novembro de 2026, DB-14 acrescentou as faixas novas, `personalizado` e `orcamento_por_pessoa`. A moeda do pedido é `BRL` |
| RF-V08 | Voos, hospedagem e preço | Pendente de confirmação | A home promete. O formulário e a proposta de agosto não confirmam. Não há tabela, e isso está coerente com a decisão atual |
| RF-V09 | Roteiros populares da home | Atendido | Conteúdo fixo da interface. Não precisa de tabela |
| RF-G01 | Parada em um lugar | Atendido na estrutura | Nome, cidade, país e horário local. Lugar do Google é opcional |
| RF-G02 | Identificador do Google | Atendido | `lugares.id_google` único, com coordenadas e tipo de busca |
| RF-G03 | Trajeto entre paradas | Parcialmente atendido | Distância e tempo cabem. O meio de transporte não tem lista fechada. A ligação entre ordens consecutivas do mesmo dia fica na aplicação |
| RF-G04 | Otimizar a ordem | Pendente de confirmação | A ordem gravada é `ordem_no_dia`. A otimização automática é a decisão de IA D14, ainda sem aprovação |
| RF-G05 | Horário de funcionamento | Parcialmente atendido | O resultado da checagem fica em `horario_visita`. A grade semanal do Google não é copiada. O prazo de reconsulta continua aberto |
| RF-G06 | Polilinha | Pendente de confirmação | Não há mapa na tela nem coluna de geometria |
| RF-R01 | Recomendação | Atendido | A recomendação persistida é a proposta em que `atual` é verdadeiro |
| RF-R02 | Favoritos | Pendente de confirmação | Não há tela, tipo nem texto de proposta. A ausência da tabela segue DB-01 |
| RF-A01 | Assistente do roteiro | Atendido | Uma conversa por viagem e mensagens visíveis |
| RF-A02 | Quem escreveu | Atendido | `usuario` ou `assistente`, com ordem única |
| RF-A03 | Sugestões prontas | Atendido | Textos fixos da interface. Ao serem enviadas, viram mensagem |
| RF-A04 | Tentativa de gerar | Atendido na estrutura | `geracoes` existe. O fluxo de IA ainda não está aprovado |
| RF-A05 | Chamada ao modelo | Atendido na estrutura | Metadados, custo e contagem. Sem prompt e sem resposta integral |
| RF-A06 | Validação antes de mostrar | Atendido na estrutura | `status_exibicao` e `avisos_roteiro` |
| RF-A07 | Prompt completo e checkpoint | Atendido pela ausência | DB-07 e DB-08 recusam essas colunas |
| RF-S01 | Isolamento entre usuários | Parcialmente atendido | A posse começa em `viagens.id_do_usuario`. O banco não impede uma consulta sem esse filtro |
| RF-S02 | Minimização | Atendido | Hash, texto visível, código curto de erro e números de custo. Sem corpo do modelo |
| RF-S03 | Auditoria administrativa | Pendente de confirmação | Não há requisito confirmado nem tabela |
| RF-S04 | Páginas institucionais | Atendido | Sem formulário e sem tabela |

Nenhum requisito confirmado ficou sem lugar para gravar o dado. Os itens parciais esperam regra de aplicação, decisão de produto ou correção de diagrama. Nenhum item confirmado foi classificado como não atendido.

## 4. Problemas identificados

1. O diagrama [assistente-e-ia.mmd](diagrams/assistente-e-ia.mmd) nomeia três colunas que o banco não tem: `texto_enviado_para_IA`, `texto_reusado` e `texto_resposta`. No `viagen` e no dicionário os nomes são `pedacos_enviados`, `pedacos_reusados` e `pedacos_recebidos`. São contagens, não o texto enviado. Quem desenhar a API a partir só desse diagrama grava a coluna errada.

2. O diagrama [usuarios-e-preferencias.mmd](diagrams/usuarios-e-preferencias.mmd) chama a coluna de `destinos_para_evitar`. No banco e no dicionário o nome é `destinos_que_quer_evitar`.

3. Estilo e acomodação da tela não são os códigos aceitos pelo banco. Em `ViaGen-FrontEnd/src/constantes/perfil.constantes.ts`, o valor enviado é `Relaxante`, `Econômico`, `Hotel` e os demais rótulos, com maiúscula e acento. O `CHECK` de `preferencias` só aceita `relaxante`, `economico`, `hotel` e os códigos sem acento listados no dicionário. Orçamento, idioma e aparência já usam o código que o banco espera. Inserir o valor cru da tela de preferências falha.

4. [logical-model.md](logical-model.md) dizia que estilo e acomodação usam “os códigos da tela”. O dicionário, que prevalece, guarda códigos sem acento. A frase do modelo lógico empurrava para o desencontro do item 3.

Esses quatro pontos não pediam mudança de tabela. Os itens 1, 2 e 4 eram documentação. O item 3 continua na futura tradução da API, se o código sem acento permanecer o valor gravado.

### Correção posterior

Ainda em 21 de outubro de 2026, depois desta auditoria, foram corrigidos só os textos dos itens 1, 2 e 4:

- `usuarios-e-preferencias.mmd`: `destinos_para_evitar` passou a `destinos_que_quer_evitar`.
- `assistente-e-ia.mmd`: as três colunas passaram a `pedacos_enviados`, `pedacos_reusados` e `pedacos_recebidos`.
- `logical-model.md`: a frase passou a separar o rótulo da tela e o código gravado.

O banco e `db/esquema.sql` não foram alterados. O item 3 permanece, porque a tela ainda envia o rótulo.

Na mesma data, a decisão do diagrama de assistente foi revista. Em seguida o banco foi atualizado para os nomes escolhidos. `chamadas_ia` passou a ter `texto_enviado_para_ia`, `texto_reusado` e `texto_resposta`, ainda como `integer`. O script e o dicionário acompanharam. O PostgreSQL guarda o nome sem aspas em minúsculas, por isso `IA` ficou `ia`.

## 5. Melhorias recomendadas

Alta, só documentação e contrato:

- Igualar os dois diagramas ao dicionário. Feito. O de assistente usa `texto_enviado_para_ia`, `texto_reusado` e `texto_resposta`, os mesmos nomes do banco depois da renomeação.
- Ajustar a frase do modelo lógico para dizer que a tela mostra o rótulo e o banco guarda o código sem acento. Feito na mesma correção.
- Na primeira gravação de perfil, traduzir `Econômico` para `economico` e `Hotel` para `hotel` antes do `INSERT`. Ainda não feito. O banco não muda por causa disso.

Média, antes de qualquer uso fora desta máquina:

- A conexão local aceita entrada sem senha. Isso serve ao desenvolvimento nesta máquina. Um servidor alcançável por outra pessoa precisa de autenticação própria.
- Toda consulta de viagem, mensagem e geração precisa filtrar pelo usuário autenticado. O `uuid` não faz esse filtro. Row level security pode reforçar depois. Não é requisito desta fase.

Baixa:

- [visao-dos-dominios.mmd](diagrams/visao-dos-dominios.mmd) omite conta detalhada, destinos e mensagens. O diagrama completo cobre essas tabelas. Uma nota no mapa evitaria a leitura de que elas não existem.
- `db/esquema.sql` cria o banco vazio. Rodá-lo de novo no `viagen` atual falha, porque as tabelas já existem. A forma de migração ainda é a questão 25 de `docs/ai/12-questoes-em-aberto.md`. Em 13 de novembro de 2026, as colunas novas de `destinos` entram pelo script incremental em `db/migracoes/`, sem escolher essa ferramenta. Em 14 de novembro de 2026, `orcamento_por_pessoa` entra pelo mesmo tipo de script.

## 6. Pendências que exigem decisão

Continuam abertas em [architecture-decisions.md](architecture-decisions.md) e em `docs/ai/12-questoes-em-aberto.md`. Nenhuma foi fechada nesta auditoria.

1. Vários destinos continuam um roteiro só?
2. A moeda da viagem permanece `BRL`. Confirmado para o orçamento do pedido em DB-14, em 14 de novembro de 2026.
3. Proposta com ressalva pode ser a que aparece na lista? O banco já permite.
4. Geração incompleta aparece na lista?
5. O assistente pode mudar destino e data, ou só dias e paradas?
6. Qual meio de transporte padrão gravar em `transporte`?
7. O log de custo sobrevive anonimizado à exclusão da conta? Hoje a cascata apaga a tentativa junto com a viagem.
8. O PDF `Proposta_PDS_Eduarda (3).pdf`, de 19 de outubro de 2026, continua sem texto extraído. Pode haver requisito que este banco não viu.
9. As decisões de IA D1 a D18 continuam sem aprovação. As tabelas de geração existem. O fluxo que as preenche não está autorizado.
10. Versão de Python e driver do PostgreSQL continuam nas questões 24 e 25.
11. O remoto `https://github.com/dudamatoss/ViaGen-BackEnd.git` não foi lido nesta auditoria.

## 7. Estado da documentação e dos diagramas

| Peça | Estado |
| --- | --- |
| Dicionário, regras, decisões e script | Coerentes com o banco lido |
| [viagens-e-roteiros.mmd](diagrams/viagens-e-roteiros.mmd) | Colunas conferidas com o banco |
| [lugares-e-trajetos.mmd](diagrams/lugares-e-trajetos.mmd) | Colunas conferidas com o banco |
| [favoritos-e-recomendacoes.mmd](diagrams/favoritos-e-recomendacoes.mmd) | Coerente: não há tabela de favoritos |
| [modelo-relacional-completo.mmd](diagrams/modelo-relacional-completo.mmd) | Chaves e status conferidos. Não repete todas as colunas, de propósito |
| [assistente-e-ia.mmd](diagrams/assistente-e-ia.mmd) | Alinhado ao banco: `texto_enviado_para_ia`, `texto_reusado` e `texto_resposta`, tipo `integer` |
| [usuarios-e-preferencias.mmd](diagrams/usuarios-e-preferencias.mmd) | Estava desencontrado no nome da coluna de destinos evitados. Corrigido depois da auditoria. O achado permanece na seção 4 |
| [visao-dos-dominios.mmd](diagrams/visao-dos-dominios.mmd) | Mapa parcial. Não substitui o diagrama completo |

O dicionário prevalece sobre o diagrama, como a regra do repositório já diz.

## 8. Próxima menor etapa do backend

Ainda não há aplicação Python neste repositório. A etapa menor, depois da aprovação desta auditoria, é decidir a versão de Python e o driver do PostgreSQL e, em seguida, criar só o esqueleto que confirma a conexão com o banco `viagen`.

Essa etapa não inclui cadastro, endpoint de roteiro, modelo de ORM nem migração nova. Também não preenche as tabelas de IA enquanto D1 a D18 seguirem sem aprovação.

A frase do modelo lógico, o diagrama de usuários e as três colunas de `chamadas_ia` estão alinhados. A tradução do rótulo da tela para o código gravado continua para a primeira gravação de perfil.
