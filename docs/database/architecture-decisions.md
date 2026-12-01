# Decisões da modelagem

Status: **aprovada em 21 de outubro de 2026**. A confirmação autoriza o esquema físico deste desenho, em `db/esquema.sql`, no banco `viagen`.

As decisões D1–D18 de `docs/ai/10-decisoes-arquiteturais.md` continuam sem aprovação. Onde o banco precisa de uma forma, ele segue a recomendação daquela pasta e deixa o conflito explícito nas pendências. As pendências abaixo continuam em aberto. Uma resposta diferente exige decisão nova antes de alterar tabelas.

## Adotadas nesta proposta

### DB-01. Quatro domínios com persistência

Conta, viagem, lugar e assistente/IA. A proposta original tinha 16 tabelas; DB-13 a DB-21 chegaram a 19 (`pontos_destino`, `confirmacoes` e `trechos_da_hospedagem`). Favoritos não têm tabela. A recomendação é a versão do roteiro.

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

### DB-20. Sessão e termos na conta (Lote E)

17 de novembro de 2026. `usuarios.versao_do_token integer NOT NULL DEFAULT 0` (`CHECK >= 0`) revoga sessões: o token traz a versão no claim `ver`, e trocar a senha, sair e excluir a incrementam. `usuarios.versao_dos_termos text NOT NULL DEFAULT 'legado'` (`CHECK` em `^[0-9A-Za-z._-]{1,40}$`) guarda a versão do texto aceito; `'legado'` marca quem aceitou antes de existir texto versionado. O `DEFAULT 'legado'` fica para código antigo que rode contra o banco novo. Não há tabela de sessão. Scripts `2026-11-17-usuarios-versao-do-token.sql` e `2026-11-17-usuarios-versao-dos-termos.sql`.

### DB-21. Tamanho da fonte e plano composto

18 de novembro de 2026. `configuracoes.tamanho_da_fonte` (`pequeno`, `padrao`, `grande`, `muito_grande`, padrão `padrao`) e `confirmacoes.operacoes jsonb` (plano composto: array de 1 a 8 operações executadas em ordem numa só transação; nulo na confirmação de uma operação). Scripts `2026-11-18-configuracoes-tamanho-da-fonte.sql` e `2026-11-18-confirmacoes-plano-composto.sql`.

### DB-22. Hospedagem, aeroportos e trechos (Tarefa 12)

23 de novembro de 2026, script `2026-11-23-hospedagem-aeroportos-trechos.sql`. `viagens` ganha `id_lugar_aeroporto_chegada`, `hora_de_chegada`, `id_lugar_aeroporto_saida`, `hora_de_saida` e `antecedencia_da_saida_em_minutos` (`CHECK` entre 0 e 1440), todos nulos em viagem antiga; os aeroportos são `lugares` (FK `RESTRICT`), identificados pelo Google, e a hora de voo nunca é presumida. `paradas` ganha `origem_da_hospedagem` (`sugerida` ou `informada`). Nasce `trechos_da_hospedagem`, com os trechos `ida` e `retorno` que fecham cada dia (hospedagem ou aeroporto até a primeira ou da última parada); não cabe em `trajetos`, que liga duas paradas e tem chaves únicas por parada. O trecho é cache recalculável: o backend o apaga e recalcula quando ordem, horário ou hotel do dia mudam. `confirmacoes.tipo` aceita `ajustar_saida`; as operações `definir_hospedagem`, `definir_aeroporto_chegada` e `definir_aeroporto_saida` viajam dentro de `operacoes`, sem coluna própria.

DB-23. Tarefa 17: chegada, assinatura e fontes

30 de novembro de 2026, script `2026-11-30-t17-chegada-assinatura-fontes.sql` (aditivo; só `viagen_auditoria` até confirmação). `trechos_da_hospedagem.papel` aceita `chegada` (aeroporto de chegada até o hotel do dia 1); `trajetos` e `trechos_da_hospedagem` ganham `assinatura` (16 hex, nula nas medidas anteriores) para a leitura saber se a medida ainda vale para a rota atual do dia; `mensagens` ganha `fontes` (jsonb, 1 a 3 itens `{titulo, url, origem}`) e `fontes_consultadas_em`, só em fala do assistente. Ordem em banco com servidor rodando: migration, conferir colunas, depois o código. Reverter: voltar o código, exportar `fontes`, reverter (recusa se houver fontes).

A reversão (`...-reverter.sql`) fica bloqueada depois do primeiro registro real de hora de voo ou aeroporto (todo `ajustar_chegada` no dia 1 já grava `viagens.hora_de_chegada`), de hospedagem `informada` ou de confirmação pendente com operação nova. É uma trava de proteção da escolha da pessoa, não um defeito. Os trechos (cache) não bloqueiam e caem com a tabela. Confirmações já encerradas ficam com `definir_hospedagem` e `definir_aeroporto_*` dentro do JSONB (o tipo `ajustar_saida` vira `plano_composto`): o código anterior à Tarefa 12 só lê as pendentes, mas qualquer leitura do histórico por ele falharia na validação do tipo. Exporte esse histórico antes de reverter em banco com uso real. O script de reversão não foi executado em nenhum banco.

### Achados que ainda valem (auditoria de 21 de outubro de 2026)

- O banco não filtra por dono: toda consulta de viagem, mensagem, geração e confirmação precisa filtrar pelo usuário autenticado (ver RN-02). `uuid` não é autorização. Row level security pode reforçar depois e não é requisito.
- O banco guarda códigos sem acento (`economico`, `hotel`); o rótulo com acento é só da tela. Quem grava perfil traduz o rótulo antes do `INSERT`, senão o `CHECK` recusa.
- `db/esquema.sql` cria o banco vazio e falha se rodado de novo sobre um banco existente. Mudança estrutural entra por script incremental em `db/migracoes/`, com par `...-reverter.sql`.
- O banco não obriga a linha de `notificacoes` e a de `configuracoes` a nascer com a conta, nem ao menos um destino, dias sem buraco, par de coordenadas ou trajeto entre paradas consecutivas: ficam na aplicação (seção de integridade abaixo).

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
6. Qual meio de transporte padrão gravar em `transporte`? Respondida em 18 de novembro de 2026 (DB-18): `carro` nos trechos novos; a lista continua aberta no banco, sem `CHECK`.
7. Logs de custo sobrevivem anonimizados à exclusão da conta? Hoje a cascata os apaga junto com o pedido.
8. O PDF `Proposta_PDS_Eduarda (3).pdf` pode conter requisitos que este modelo não viu.
9. A execução de uma alteração do assistente precisa de uma linha de confirmação de uso único? Respondida em 15 de novembro de 2026, em DB-16: sim. A tabela é `confirmacoes`. Não há prazo de expiração.

O esquema em `db/esquema.sql` executa este desenho, inclusive as premissas das pendências. Uma resposta diferente a uma pendência exige decisão nova antes de alterar tabelas.

## Regras de integridade

Cada regra diz onde vive: banco, aplicação ou os dois. Os identificadores RN-nn são citados em outros documentos e não foram renumerados.

### Posse

| ID | Regra | Onde |
| --- | --- | --- |
| RN-01 | Toda viagem tem um `id_do_usuario`. Destino, ponto, proposta, dia, parada, conversa, tentativa e confirmação chegam ao dono por chaves estrangeiras | Banco, pela cadeia de FKs |
| RN-02 | A consulta de produto filtra pelo usuário autenticado. A FK sozinha não esconde a linha de outra sessão | Aplicação |
| RN-03 | Lugar do Google não tem dono. A posse não se aplica a `lugares` | Banco |

### Viagem

| ID | Regra | Onde |
| --- | --- | --- |
| RN-04 | Quantidade de dias e de viajantes são inteiros maiores que zero. Data de início é obrigatória | Banco, `CHECK` e `NOT NULL` |
| RN-06 | A faixa de orçamento pertence à lista gravada: as seis faixas antigas, as cinco faixas por pessoa e `personalizado` | Banco, `CHECK` |
| RN-44 | `orcamento_por_pessoa` é o valor em reais por pessoa, obrigatório e maior que zero só com `personalizado`; nas outras faixas fica nulo. Não é o total da viagem e a aplicação não o multiplica pelos viajantes. Mais de duas casas decimais é recusado antes de gravar | Banco no `CHECK` e no `numeric(12, 2)`. Aplicação na escala, no zero, no negativo e na coerência com a faixa |
| RN-22 | Faixa diferente de `personalizado`, inclusive `nao_definido`, não ganha valor monetário inventado | Aplicação e `CHECK` `viagens_orcamento` |
| RN-07 | Há ao menos um destino antes de publicar proposta | Aplicação |
| RN-08 | `ordem_do_destino` é única e começa em 1, sem buraco | Banco na unicidade. Aplicação no início e na sequência |
| RN-09 | O texto "Paris, Londres" vira várias linhas e "Washington, D.C." pode ser partido à toa. `nome_destino` guarda o trecho aceito. A regra de separação continua pendente | Aplicação |
| RN-10 | `resumo_do_roteiro` e `link_da_imagem_de_capa` alimentam o cartão e podem ficar vazios | Banco, colunas nulas |
| RN-23 | País, sigla, cidade, Place ID da cidade e dias ficam no destino. A sigla tem duas letras maiúsculas (a aplicação exige o catálogo ISO local); os dias, quando vêm, são maiores que zero. O Place ID não é chave de `lugares`. Registro antigo pode deixar tudo vazio | Banco nos `CHECK` de sigla e dias. Aplicação no catálogo e na separação do UUID |
| RN-46 | Aeroporto e hora de voo só existem quando a pessoa os informa; nunca são presumidos. `antecedencia_da_saida_em_minutos` fica entre 0 e 1440; nulo é o padrão do sistema (180 minutos). Não há data de voo: o dia 1 é `data_de_inicio` e o último é o último dia da proposta | Banco no `CHECK` da antecedência. Aplicação no resto |

### Proposta, dia e parada

| ID | Regra | Onde |
| --- | --- | --- |
| RN-11 | `numero_da_proposta` é único na viagem e cresce a partir de 1 | Banco na unicidade. Aplicação no incremento |
| RN-12 | No máximo uma proposta com `atual` por viagem | Banco, índice único parcial |
| RN-13 | A proposta visível só pode estar `aprovado` ou `aprovado_com_ressalvas` | Banco, `CHECK` |
| RN-14 | `bloqueado` e `rascunho` não aparecem como roteiro pronto: `bloqueado` a pessoa não pode ver, `rascunho` ainda está em preparo | Aplicação, ao montar lista e detalhe |
| RN-15 | Proposta aprovada tem `quantidade_de_dias` dias, numerados de 1 até a duração, sem buraco | Aplicação |
| RN-16 | `data_dia = data_inicio + numero_do_dia - 1` | Aplicação. Um `CHECK` não lê a proposta pai |
| RN-17 | `numero_do_dia` e `data_dia` são únicos na proposta | Banco |
| RN-18 | Parada tem ordem única no dia, nome, cidade e país | Banco |
| RN-19 | Horários do mesmo dia não se sobrepõem | Aplicação |
| RN-20 | Com os dois horários e sem cruzar a meia-noite, o fim é posterior ao início. A travessia da meia-noite está pendente, então o banco não compara os horários | Aplicação |
| RN-21 | Atrações pedidas aparecem no roteiro ou a proposta traz aviso `mostrar_com_aviso` dizendo que não couberam | Aplicação |
| RN-47 | `destaques` e `dicas` são arrays `jsonb` de até 8 e 6 itens; o tipo dos itens é validado pela API. `origem_da_hospedagem` só tem sentido em parada `hospedagem` e o backend a limpa quando o tipo muda | Banco nos `CHECK` de tamanho e valores. Aplicação no restante |

### Lugar, trajeto e trecho da hospedagem

| ID | Regra | Onde |
| --- | --- | --- |
| RN-45 | O código do lugar no Google (`id_google`) é único no catálogo | Banco |
| RN-24 | Coordenada fora do intervalo é recusada. As duas coordenadas são nulas juntas ou preenchidas juntas | Banco no `CHECK` do intervalo. Aplicação na paridade |
| RN-25 | Parada pode existir sem lugar reconhecido. Publicar sem reconhecimento compatível com cidade e país é bloqueio | Aplicação |
| RN-26 | Um trajeto liga paradas diferentes | Banco, `CHECK` |
| RN-27 | Cada parada tem no máximo um trajeto de saída e um de chegada | Banco, unicidade |
| RN-28 | O trajeto liga a ordem `n` à ordem `n + 1` do mesmo dia | Aplicação |
| RN-29 | Tempo do trajeto maior que a folga entre as paradas impede mostrar a proposta | Aplicação |
| RN-30 | Visita `fora_do_horario` impede mostrar sem aviso. `horario_desconhecido` permite `aprovado_com_ressalvas` | Aplicação |
| RN-31 | Distância e tempo, quando presentes, são não negativos (`trajetos` e `trechos_da_hospedagem`) | Banco |
| RN-48 | Cada dia tem no máximo um trecho `ida` e um `retorno`. O backend recalcula o trecho quando ordem, horário ou hotel do dia mudam | Banco na unicidade `(id_do_dia, papel)`. Aplicação no recálculo |

### Assistente, geração e confirmação

| ID | Regra | Onde |
| --- | --- | --- |
| RN-32 | Uma conversa por viagem | Banco, `id_da_viagem` único |
| RN-33 | `quem_escreveu` é `usuario` ou `assistente` | Banco, `CHECK` |
| RN-34 | `ordem_da_mensagem` é única e crescente na conversa | Banco na unicidade. Aplicação no incremento |
| RN-35 | Ajuste do assistente só publica outra proposta depois da conferência | Aplicação |
| RN-36 | Tentativa `concluida` tem `id_proposta_gerada`. Tentativa `bloqueada` ou `falhou` não vira a proposta que a pessoa vê | Aplicação |
| RN-37 | `codigo_erro` não contém texto livre do usuário | Aplicação |
| RN-38 | A chamada registra o modelo usado. A política de qual modelo chamar não é restrição de banco | Aplicação |
| RN-39 | `texto_enviado_para_ia`, `texto_reusado`, `texto_resposta` e custo, quando presentes, são não negativos. São contagens de pedaços (tokens), não texto | Banco |
| RN-49 | Confirmação de uso único: o cliente devolve só o `id`; executar aplica a operação e marca `executada` no mesmo `commit`; cancelar marca `cancelada` sem mudar parada; falha de escrita desfaz o roteiro e deixa `pendente`. A execução recusa se `estado` não confere mais com o roteiro. Dia, parada e lugar citados não são FK e, se sumirem, a execução recusa. `operacoes` é nulo só nos seis tipos de operação única e tem 1 a 8 itens nos cinco tipos de plano | Banco no `CHECK` de `situacao`/datas e de `operacoes`. Aplicação na conferência do estado |

### Exclusão

| ID | Regra | Onde |
| --- | --- | --- |
| RN-40 | Apagar usuário remove conta, preferências, notificações, configurações, viagens, propostas, conversas, tentativas, chamadas, avisos e confirmações | Banco, `CASCADE` |
| RN-41 | Apagar viagem remove destinos, pontos, roteiro, trechos, conversa e confirmações | Banco, `CASCADE` |
| RN-42 | Lugar compartilhado não é apagado por essas operações; apagar lugar referenciado é recusado | Banco, `RESTRICT` |
| RN-43 | Não há lixeira (sem coluna de exclusão lógica) | Banco |

### O que o banco não tenta resolver

Sobreposição de horários, fidelidade aos destinos pedidos, qualidade do código do Google, meio de transporte padrão, teto de custo diário e texto de erro mostrado na tela. Dependem de serviço externo ou de decisão aberta, e um procedimento grande os tornaria opacos.
