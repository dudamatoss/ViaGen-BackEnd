# Decisões da modelagem

Status: **aprovada em 21 de outubro de 2026**. A confirmação autoriza o esquema físico deste desenho, em `db/esquema.sql`, no banco `viagen`.

As decisões D1–D18 de `docs/ai/10-decisoes-arquiteturais.md` continuam sem aprovação. Onde o banco precisa de uma forma, ele segue a recomendação daquela pasta e deixa o conflito explícito nas pendências. As pendências abaixo continuam em aberto. Uma resposta diferente exige decisão nova antes de alterar tabelas.

## Adotadas nesta proposta

### DB-01. Dezesseis tabelas, quatro domínios com persistência

Conta, viagem, lugar e assistente/IA. Favoritos não têm tabela. A recomendação é a versão do roteiro.

### DB-02. Viagem estável e versões

O pedido fica em `viagens`. Cada geração ou ajuste cria `propostas`. A interface lista a proposta em que `atual` é verdadeiro. Tentativa bloqueada não substitui essa proposta.

### DB-03. Dias e atividades normalizados

Ordem por inteiro. Sem JSON do roteiro inteiro. O backend .NET anterior guardava o conteúdo em `ConteudoJson`. Esse formato não impede dia duplicado nem atividade sem cidade. Foi rejeitado para este modelo.

### DB-04. Lugar compartilhado e opcional

`lugares` não tem `id_do_usuario`. A atividade guarda `nome_da_parada` mesmo sem código do Google. Apagar lugar referenciado é recusado.

### DB-05. Sem PostGIS

Coordenadas em `numeric(9,6)`. Distância e duração vêm da Routes API e ficam na perna. Não há polilinha.

### DB-06. Sem JSONB de negócio

Faixas, papéis e status são `text` com `CHECK`. Texto livre continua `text`. JSONB não substitui dia, atividade ou achado.

### DB-07. Histórico visível separado da telemetria

`mensagens.texto_da_mensagem` é a fala exibida. `chamadas_ia` guarda fornecedor, qual IA foi usada, quanto ela pensou, pedaços de texto, custo e o nome curto do erro. Não guarda prompt nem resposta integral.

### DB-08. Provedor e modelo desacoplados

`fornecedor` e `modelo` são texto. Não existe tabela de respostas do fornecedor nem tabela de checkpoint de LangGraph.

### DB-09. Exclusão física em cascata

A interface diz que apagar conta ou roteiro não pode ser desfeito. Não há `data_hora_excluido`. Lugares compartilhados ficam.

### DB-10. Códigos estáveis para listas da interface

Tabelas, colunas e códigos de domínio estão em português. Estilo, acomodação, aparência, faixa de orçamento, situação e papéis usam códigos sem acento (`economico`, `nao_definido`, `aprovado_com_ressalvas`). O rótulo com acento fica na tela. O mapeamento está no dicionário. Tipos do PostgreSQL, como `uuid` e `timestamptz`, e marcas de fornecedor, como `openai` e o identificador do modelo, não são traduzidos.

### DB-11. `uuid` e `timestamptz`

O identificador público não é sequencial. Datas de evento usam fuso. A data escolhida no calendário e a hora local da atração não usam `timestamptz`.

### DB-12. Preferências de perfil fora da viagem

O pedido não copia estilo e acomodação. A leitura da geração junta as duas fontes. Mudar o perfil não reescreve versões antigas.

### DB-13. País, cidade e permanência no destino

Autorizada em 13 de novembro de 2026. `destinos` ganha `pais`, `sigla_do_pais`, `cidade`, `id_google_cidade` e `quantidade_de_dias`, todos opcionais, para o formulário gravar cada destino sem obrigar as linhas antigas. Não há tabela nova e `lugares` não recebe cidade fictícia. `id_google_cidade` é o Place ID externo e não substitui `id_lugar`. `nome_destino` continua obrigatório. A duração da viagem e a da proposta permanecem nas tabelas em que já estavam. A questão 25 continua aberta: a mudança entra por script SQL em `db/migracoes/`, sem instalar ferramenta de migração.

### DB-14. Orçamento por pessoa

Autorizada em 14 de novembro de 2026. `viagens` ganha `orcamento_por_pessoa numeric(12, 2)`, opcional. A faixa predefinida continua um código em `faixa_de_orcamento`, sem valor monetário inventado para representá-la. `personalizado` guarda o valor exato informado, em reais, por pessoa, na moeda já usada pelo contrato, `BRL`. Esse valor não é o total da viagem e não é multiplicado pela quantidade de viajantes. Os códigos antigos permanecem no `CHECK`. As faixas novas da tela, `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000` e `acima_10000`, entram na mesma lista. A questão 25 continua aberta: a mudança entra por script SQL em `db/migracoes/`, sem instalar ferramenta de migração. O recorte enviado ao modelo continua com o código da faixa; o valor exato ainda não entra nesse recorte.

### DB-15. Questionário: locomoção da viagem e pontos do destino

Autorizada em 15 de novembro de 2026. `viagens` ganha `meio_de_locomocao`, opcional, com os sete códigos do questionário: `carro`, `a_pe`, `bicicleta`, `transporte_publico`, `aplicativo_ou_taxi`, `moto` e `indeciso`. É uma preferência da viagem, não de cada dia nem de cada destino. Viagem antiga fica nula. A preferência de pedágio ficou para DB-17.

A seleção de pontos turísticos ganha a tabela `pontos_destino`, filha de `destinos` com `ON DELETE CASCADE`. Cada linha guarda o nome, o Place ID em `id_google`, a ordem da seleção e, quando a sugestão os trouxe, `texto`, `local`, `cidade` e `pais`. O Place ID não é chave estrangeira de `lugares.id` e a seleção não cria lugar. O mesmo Place ID pode repetir em destinos diferentes e não se repete no mesmo destino. Latitude e longitude ficam de fora porque a sugestão não as devolve. Destino antigo continua sem ponto.

A questão 25 continua aberta. A mudança entra por script SQL em `db/migracoes/`, sem instalar ferramenta de migração. Esta decisão não autoriza ler esses campos na geração nem executar alteração do assistente.

### DB-16. Confirmação de uso único da alteração do assistente

Autorizada em 15 de novembro de 2026. A tabela `confirmacoes` guarda uma linha por plano validado que o backend sabe executar. O cliente devolve só o `id`. A operação fica em colunas, sem JSON. Não há prazo: a linha permanece `pendente` até ser executada ou cancelada, e a execução recusa se o resumo `estado` do roteiro não confere mais. Confirmar aplica a operação e marca `executada` no mesmo `commit`. Cancelar marca `cancelada` e não muda parada. Falha de escrita desfaz o roteiro e deixa a linha `pendente`. `adaptar_preferencias` não ganha linha. Dia e parada citados na operação não são chave estrangeira: se sumirem, a execução recusa. A questão 25 continua aberta. A mudança entra por `db/migracoes/2026-11-15-confirmacoes-de-alteracao.sql`.

### DB-17. Evitar pedágio na viagem

Autorizada em 15 de novembro de 2026, no pedido de correção da validação integrada. `viagens` ganha `evitar_pedagios boolean not null default false`. O questionário é o único lugar em que o usuário marca essa preferência. Viagem antiga fica falsa. O cálculo de rota só envia a regra quando o meio mapeado é `carro`; os outros meios continuam os escolhidos. A geração lê o valor e não publica o rascunho. A questão 25 continua aberta. A mudança entra por `db/migracoes/2026-11-15-evitar-pedagios.sql`.

### DB-18. Locomoção e pedágio descontinuados (sem migration)

18 de novembro de 2026, Tarefa 9, decisão da responsável. `viagens.meio_de_locomocao` (DB-15) e `viagens.evitar_pedagios` (DB-17) deixam de ser preferência da viagem. As colunas **permanecem** no banco, sem uso, para não apagar dado histórico nem exigir migration; o `CHECK viagens_meio` continua aceitando nulo e os sete códigos. O backend aceita e ignora os dois campos na entrada, não os devolve em `ViagemSaida` e calcula todo deslocamento em carro. Um `DROP COLUMN` físico, se um dia for desejado, é uma migration à parte e perde os valores históricos.

### DB-19. Tipo e conteúdo da parada

18 de novembro de 2026, Tarefa 9, decisão da responsável. `paradas` ganha cinco colunas nulas: `tipo_da_parada` (`CHECK paradas_tipo`: `atracao`, `restaurante`, `hospedagem`, `deslocamento`, `chegada`, `livre`), `atividade_principal`, `descricao`, `destaques` e `dicas` (`jsonb`, arrays de texto com até 8 e 6 itens). `jsonb` em vez de `text[]` para a lista poder virar objetos sem nova migration; o ORM usa `JSONB(none_as_null=True)` para gravar SQL NULL (o JSON `null` violaria o CHECK). Parada antiga fica nula e a tela usa `comentario`. Aplicada pelo Maestro em `viagen_auditoria`, `viagen_validacao` e `viagen` (desenvolvimento, com autorização da responsável) em 18/11/2026. Script `db/migracoes/2026-11-18-paradas-tipo-e-conteudo.sql`, reversão `...-reverter.sql` (recusa se houver conteúdo gravado).

## Rejeitadas para esta proposta

- Tabela de favoritos.
- Tabela de voos, hotéis ou preço de pacote.
- Tabela de sessão.
- Tabela de auditoria administrativa.
- Extensão `citext`. O e-mail único usa índice em `lower(email)`.
- Extensão `pgvector`.
- Copiar o esquema do repositório `Back-End` em .NET.

## Pendências que mudam o desenho se a revisão divergir

1. Vários destinos continuam um roteiro só? O modelo assume que sim.
2. A moeda da viagem permanece `BRL`. DB-14, em 14 de novembro de 2026, confirmou esse código para o orçamento do pedido. Outra moeda continua fora deste contrato.
3. Versão com ressalva pode ser corrente?
4. A geração incompleta aparece na lista?
5. O assistente pode mudar destino e data da viagem, ou só dias e atividades?
6. Qual meio de transporte padrão gravar em `transporte`?
7. Logs de custo sobrevivem anonimizados à exclusão da conta? Hoje a cascata os apaga junto com o pedido.
8. O PDF `Proposta_PDS_Eduarda (3).pdf` pode conter requisitos que este modelo não viu.
9. A execução de uma alteração do assistente precisa de uma linha de confirmação de uso único? Respondida em 15 de novembro de 2026, em DB-16: sim. A tabela é `confirmacoes`. Não há prazo de expiração.

O esquema em `db/esquema.sql` executa este desenho, inclusive as premissas das pendências. Uma resposta diferente a uma pendência exige decisão nova antes de alterar tabelas.
