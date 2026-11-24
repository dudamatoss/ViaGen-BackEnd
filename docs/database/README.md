# Modelagem do banco — ViaGen

Modelo lógico do PostgreSQL do ViaGen. O esquema executável está em [`db/esquema.sql`](../../db/esquema.sql), no banco `viagen`.

Data do levantamento: 19 de outubro de 2026. Esquema físico confirmado em 21 de outubro de 2026.

As decisões DB-01 a DB-12 estão **aprovadas** para este desenho. DB-13 e DB-14 registram acréscimos posteriores de colunas, sem tabela nova. As pendências de produto em [architecture-decisions.md](architecture-decisions.md) continuam em aberto. As decisões de IA continuam sem aprovação.

Tabelas, colunas, índices e códigos do ViaGen estão em português e são curtos. O dicionário explica o que cada coluna guarda. Os tipos `uuid`, `text`, `timestamptz` e os demais permanecem como o PostgreSQL os nomeia. Marcas de serviço, como o identificador de um modelo, também não são traduzidas.

## Como ler

1. [requirements-matrix.md](requirements-matrix.md) separa o que está no frontend, o que está na proposta e o que foi inferido.
2. [conceptual-model.md](conceptual-model.md) explica os domínios e as alternativas descartadas.
3. [logical-model.md](logical-model.md) fixa entidades, chaves e cardinalidades.
4. [relationships-and-cardinalities.md](relationships-and-cardinalities.md) concentra os relacionamentos.
5. [data-dictionary.md](data-dictionary.md) é a lista normativa de tabelas e colunas.
6. [business-rules.md](business-rules.md) diz o que o banco garante e o que fica no backend.
7. [security-and-privacy.md](security-and-privacy.md) trata propriedade, exclusão e minimização.
8. [architecture-decisions.md](architecture-decisions.md) registra as escolhas aprovadas e as pendências que continuam em aberto.
9. [auditoria.md](auditoria.md) compara o banco `viagen` já criado com o dicionário, os diagramas e os requisitos. A auditoria de 21 de outubro de 2026 não altera tabelas.

Os diagramas ficam em [diagrams/](diagrams/).

## Diagramas

| Arquivo | Papel |
| --- | --- |
| [visao-dos-dominios.mmd](diagrams/visao-dos-dominios.mmd) | Mapa dos domínios, sem o detalhe das colunas |
| [usuarios-e-preferencias.mmd](diagrams/usuarios-e-preferencias.mmd) | Conta, perfil e preferências |
| [viagens-e-roteiros.mmd](diagrams/viagens-e-roteiros.mmd) | Viagem, versões, dias e atividades |
| [lugares-e-trajetos.mmd](diagrams/lugares-e-trajetos.mmd) | Lugares reconhecidos no Google e trajetos entre paradas |
| [favoritos-e-recomendacoes.mmd](diagrams/favoritos-e-recomendacoes.mmd) | Por que não há tabela de favoritos |
| [assistente-e-ia.mmd](diagrams/assistente-e-ia.mmd) | Conversa, tentativa de gerar, chamada ao modelo e validação |
| [modelo-relacional-completo.mmd](diagrams/modelo-relacional-completo.mmd) | Todas as tabelas, só com chaves e estado |

O diagrama completo não repete todos os atributos. O dicionário e os diagramas por domínio fazem isso. A separação existe para a visão geral continuar legível.

## Como visualizar

Os arquivos `.mmd` são [Mermaid ER Diagram](https://mermaid.js.org/syntax/entityRelationshipDiagram.html). Dá para abri-los no GitHub, na pré-visualização Markdown do editor ou em <https://mermaid.live>, colando o conteúdo.

Para atualizar um diagrama, edite o `.mmd` e o dicionário no mesmo trabalho. Nome de tabela, chave e cardinalidade precisam permanecer iguais nos dois.

Nesta máquina não havia `mmdc`, `pdftotext` nem outro renderizador Mermaid já instalado. Não foi instalada dependência para gerar SVG ou PDF. A exportação visual fica para quem tiver o renderizador.

## Fontes usadas

- Frontend `ViaGen-FrontEnd`, somente leitura.
- Proposta em `/Users/eduardamatos/Downloads/PROPOSTA_VIAGEN_REVISADA_COMPLETA.docx`, de 15 de agosto de 2026. Esse arquivo não está dentro do repositório.
- O PDF `/Users/eduardamatos/Downloads/Proposta_PDS_Eduarda (3).pdf`, de 19 de outubro de 2026, não teve o texto extraído: a fonte está embutida e a extração devolveu glifos ilegíveis. O conteúdo dele não entrou no modelo.
- `docs/ai/`, em especial as decisões recomendadas e as questões em aberto. Nenhuma decisão de IA está aprovada.
- O repositório irmão `Back-End` (.NET) foi inspecionado como modelo anterior. O esquema dele não foi copiado. Motivo em [architecture-decisions.md](architecture-decisions.md).

## Esquema físico

O arquivo [`db/esquema.sql`](../../db/esquema.sql) cria as 19 tabelas no banco `viagen`. A décima oitava, `confirmacoes`, foi autorizada em DB-16, em 15 de novembro de 2026. A décima nona, `trechos_da_hospedagem`, é da Tarefa 12 (migration de 23 de novembro de 2026, aplicada em `viagen_auditoria`, `viagen_validacao` e `viagen` (desenvolvimento, com autorização da responsável)). Como subir o servidor local está em [`db/README.md`](../../db/README.md).

## O que este modelo não faz

- Não escolhe a ferramenta de migração. O driver está em E2 e a infraestrutura do ORM em E3, ambas em `docs/ai/10-decisoes-arquiteturais.md`.
- Não altera o frontend.
- Não marca como confirmada uma função que só aparece em texto de marketing ou no backend .NET antigo.

## Reverter a migration da Tarefa 12

`db/migracoes/2026-11-23-hospedagem-aeroportos-trechos-reverter.sql` desfaz a migration, mas **fica bloqueado depois do primeiro registro real** de hora de voo ou aeroporto (e todo `ajustar_chegada` no dia 1 já grava `viagens.hora_de_chegada`), de hospedagem `informada` ou de confirmação pendente com operação nova. É uma trava de proteção da escolha da pessoa, não um defeito. Os trechos da hospedagem (cache recalculável) não bloqueiam e caem com a tabela. As confirmações já encerradas ficam com `definir_hospedagem`/`definir_aeroporto_*` dentro do JSONB `operacoes` (o tipo `ajustar_saida` vira `plano_composto`): o código anterior à Tarefa 12 só lê as pendentes e não as vê, mas qualquer leitura do histórico por ele falharia na validação do tipo da operação. Exporte esse histórico antes de reverter em um banco com uso real. O script não foi executado em nenhum banco.
