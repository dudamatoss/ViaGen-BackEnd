# Dicionário de dados

Tabelas, colunas e códigos do ViaGen estão em português e são curtos. O dicionário explica cada nome. A fonte física é [`db/esquema.sql`](../../db/esquema.sql) mais os scripts de [`db/migracoes/`](../../db/migracoes/); em divergência, vale o banco.

São 19 tabelas: `usuarios`, `preferencias`, `notificacoes`, `configuracoes`, `lugares`, `viagens`, `destinos`, `pontos_destino`, `propostas`, `dias_roteiro`, `paradas`, `trajetos`, `trechos_da_hospedagem`, `conversas`, `mensagens`, `geracoes`, `chamadas_ia`, `avisos_roteiro` e `confirmacoes`. Os relacionamentos e as cardinalidades estão no [README](README.md).

Os tipos continuam como o PostgreSQL os nomeia: `uuid`, `text`, `boolean`, `integer`, `date`, `time`, `timestamptz`, `numeric` e `char`.

Obrigatoriedade `sim` significa `NOT NULL`. Padrão vazio significa que a aplicação informa o valor. `gen_random_uuid()` e `now()` aparecem onde o banco pode preencher.

Códigos gravados, iguais aos valores estáveis da interface quando ela os define:

| Campo | Código gravado | Rótulo atual |
| --- | --- | --- |
| `estilo_de_viagem` | `relaxante`, `equilibrado`, `aventureiro`, `cultural`, `luxo`, `economico` | Relaxante, Equilibrado, Aventureiro, Cultural, Luxo, Econômico |
| `tipo_de_acomodacao` | `hotel`, `hostel`, `apartamento`, `pousada`, `resort` | Hotel, Hostel, Apartamento, Pousada, Resort |
| `aparencia_da_tela` | `claro`, `escuro`, `sistema` | Claro, Escuro, Sistema |
| `tamanho_da_fonte` | `pequeno`, `padrao`, `grande`, `muito_grande` | Pequeno, Padrão, Grande, Muito grande |
| `faixa_de_orcamento` | `nao_definido`, `ate_3000`, `de_3000_a_5000`, `de_5000_a_8000`, `de_8000_a_12000`, `acima_12000`, `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000`, `personalizado` | Ainda não defini, até 3.000, 3.000 a 5.000, 5.000 a 8.000, 8.000 a 12.000, acima de 12.000, Até R$ 1.000 por pessoa, R$ 1.000 a R$ 2.500 por pessoa, R$ 2.500 a R$ 5.000 por pessoa, R$ 5.000 a R$ 10.000 por pessoa, Acima de R$ 10.000 por pessoa, Personalizado |

`hostel` e `resort` permanecem assim porque são as palavras da tela.

## `usuarios`

Conta de quem entra no ViaGen: nome, e-mail, senha e perfil.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | identificador da conta |
| `nome_completo` | `text` | — | sim | — | sem ficar em branco, na aplicação |
| `email` | `text` | — | sim | — | índice único em `lower(email)` |
| `telefone` | `text` | — | não | — | — |
| `pais_onde_mora` | `text` | — | não | — | — |
| `caminho_da_foto` | `text` | — | não | — | caminho do arquivo, não a imagem |
| `senha_protegida` | `text` | — | sim | — | hash da senha. Nunca o texto digitado |
| `data_aceite_termos` | `timestamptz` | — | sim | — | momento em que a pessoa aceitou os termos |
| `data_criacao` | `timestamptz` | — | sim | `now()` | momento em que a conta foi criada |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | momento da última alteração da conta |
| `versao_do_token` | `integer` | — | sim | `0` | versão da sessão da conta, `>= 0`. O token traz a versão no claim `ver`; trocar a senha, sair e excluir a incrementam, e o token com versão diferente é recusado. Lote E (migration `2026-11-17-usuarios-versao-do-token.sql`) |
| `versao_dos_termos` | `text` | — | sim | `'legado'` | versão do texto dos termos que a pessoa aceitou, de 1 a 40 caracteres entre letras, dígitos, ponto, sublinhado e hífen (`^[0-9A-Za-z._-]{1,40}$`; sem espaço nem quebra de linha). `'legado'` marca quem aceitou antes de existir texto e versão. Lote E (migration `2026-11-17-usuarios-versao-dos-termos.sql`). Cadastro novo nunca grava `'legado'`; o `DEFAULT` permanece no esquema de propósito, para código antigo que rode contra o banco novo |

Índice `indice_unico_email_do_usuario` em `lower(email)`, único. Serve ao login, sem extensão `citext`.

Relacionamentos: pai de `preferencias`, `notificacoes`, `configuracoes`, `viagens` e `confirmacoes`. Excluir a conta apaga esses filhos e, em cascata, tudo o que desce de `viagens`.

`uuid` evita identificador adivinhável. `timestamptz` guarda o instante com fuso.

## `preferencias`

Como a pessoa gosta de viajar. Uma linha por usuário, e só depois que ela salva essa seção do perfil.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id_do_usuario` | `uuid` | PK, FK `usuarios.id` | sim | — | `ON DELETE CASCADE` |
| `estilo_de_viagem` | `text` | — | não | — | `CHECK` na lista de estilos ou nulo |
| `tipo_de_acomodacao` | `text` | — | não | — | `CHECK` na lista de acomodações ou nulo |
| `interesses` | `text` | — | não | — | texto livre, como o formulário |
| `destinos_que_quer_evitar` | `text` | — | não | — | texto livre |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | — |

Sem índice além da chave. O acesso é sempre pela conta.

## `notificacoes`

Quais avisos a pessoa quer receber. Uma linha por usuário, criada no cadastro.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id_do_usuario` | `uuid` | PK, FK `usuarios.id` | sim | — | `ON DELETE CASCADE` |
| `avisa_roteiro` | `boolean` | — | sim | `true` | — |
| `avisa_viagem` | `boolean` | — | sim | `true` | — |
| `avisa_novidades` | `boolean` | — | sim | `false` | — |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | — |

Os padrões repetem o perfil de exemplo da interface.

## `configuracoes`

Idioma e aparência da conta. Uma linha por usuário.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id_do_usuario` | `uuid` | PK, FK `usuarios.id` | sim | — | `ON DELETE CASCADE` |
| `idioma` | `text` | — | sim | `pt-BR` | `CHECK (idioma = 'pt-BR')` |
| `aparencia_da_tela` | `text` | — | sim | `sistema` | `CHECK` em `claro`, `escuro`, `sistema` |
| `tamanho_da_fonte` | `text` | — | sim | `padrao` | `CHECK` em `pequeno`, `padrao`, `grande`, `muito_grande` (migration `2026-11-18-configuracoes-tamanho-da-fonte.sql`) |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | — |

O navegador também guarda a aparência em `localStorage`. A coluna é a preferência da conta. Novo idioma exige mudança explícita do `CHECK`.

## `viagens`

O pedido feito no formulário de planejamento: de onde sai, quantos dias, quantas pessoas, quando começa e quanto pretende gastar. O roteiro dia a dia fica em `propostas`.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | identificador da viagem |
| `id_do_usuario` | `uuid` | FK `usuarios.id` | sim | — | `ON DELETE CASCADE`. Dono da viagem |
| `local_de_partida` | `text` | — | sim | — | texto que a pessoa escreveu |
| `id_lugar_partida` | `uuid` | FK `lugares.id` | não | — | `ON DELETE RESTRICT`. Preenchido quando o Google reconhece a partida |
| `quantidade_de_dias` | `integer` | — | sim | — | `CHECK (quantidade_de_dias > 0)` |
| `quantidade_de_viajantes` | `integer` | — | sim | — | `CHECK (quantidade_de_viajantes > 0)` |
| `data_de_inicio` | `date` | — | sim | — | dia de início, sem hora |
| `faixa_de_orcamento` | `text` | — | sim | — | `CHECK` na lista de faixas. Os seis primeiros códigos continuam válidos nos registros antigos |
| `moeda` | `char(3)` | — | sim | `BRL` | código de três letras. `BRL` é a moeda deste contrato |
| `atracoes` | `text` | — | não | — | — |
| `observacoes` | `text` | — | não | — | observações livres do formulário |
| `link_da_imagem_de_capa` | `text` | — | não | — | imagem do cartão na lista de roteiros |
| `resumo_do_roteiro` | `text` | — | não | — | texto curto do cartão |
| `data_criacao` | `timestamptz` | — | sim | `now()` | momento em que o pedido foi gravado |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | momento da última alteração do pedido |
| `orcamento_por_pessoa` | `numeric(12, 2)` | — | não | — | valor em reais por pessoa. Obrigatório só quando `faixa_de_orcamento` é `personalizado`. Nas outras faixas fica nulo. Não é o total da viagem. A coluna foi acrescentada no fim da tabela para não reordenar as linhas já gravadas |
| `meio_de_locomocao` | `text` | — | não | — | **OBSOLETA desde 18/11/2026 (Tarefa 9). Sem uso, mantida no banco.** O backend não a lê, não a grava e não a devolve: o deslocamento é sempre de carro. Valores antigos (`CHECK viagens_meio`: nulo ou um de `carro`, `a_pe`, `bicicleta`, `transporte_publico`, `aplicativo_ou_taxi`, `moto`, `indeciso`) permanecem intactos. Novas viagens ficam nulas |
| `evitar_pedagios` | `boolean` | — | sim | `false` | **OBSOLETA desde 18/11/2026 (Tarefa 9). Sem uso, mantida no banco.** O banco ainda preenche `false` por padrão. Não é lida nem gravada pelo backend |
| `id_lugar_aeroporto_chegada` | `uuid` | FK `lugares.id` | não | — | `ON DELETE RESTRICT`. Aeroporto de chegada, identificado pelo Google Places (place_id e coordenada em `lugares`). Só o assistente grava (Tarefa 12). Nulo em viagem antiga |
| `hora_de_chegada` | `time` | — | não | — | hora do voo de chegada, relógio sem fuso. Nunca presumida: só entra quando a pessoa informa. Vale para o dia 1 |
| `id_lugar_aeroporto_saida` | `uuid` | FK `lugares.id` | não | — | `ON DELETE RESTRICT`. Aeroporto de saída. Vale para o último dia |
| `hora_de_saida` | `time` | — | não | — | hora do voo de saída, relógio sem fuso. Só entra quando a pessoa informa |
| `antecedencia_da_saida_em_minutos` | `integer` | — | não | — | `CHECK` entre 0 e 1440. Antecedência que a pessoa pediu antes do voo de saída. Nulo = padrão do sistema (180 minutos), mostrado no cartão do assistente |

Índice `indice_viagens_do_usuario_por_data` em `(id_do_usuario, data_criacao DESC)` para a lista. Índice `indice_lugar_de_partida` em `id_lugar_partida`. Índices `indice_aeroporto_de_chegada` e `indice_aeroporto_de_saida` nas chaves dos aeroportos. O banco não guarda data de voo: o dia 1 é `data_de_inicio` e o último dia é o último de `dias_roteiro`. Migration `2026-11-23-hospedagem-aeroportos-trechos.sql`.

`date` foi escolhido porque o formulário pede um dia, não um instante. `char(3)` fixa a moeda. `BRL` é o código ISO, não um nome de coluna. `numeric(12, 2)` guarda o valor personalizado com duas casas decimais, sem converter a faixa predefinida num número. O `CHECK` `viagens_orcamento` exige o valor quando a faixa é `personalizado` e exige nulo nas demais. Registro antigo, com uma das seis faixas originais e valor nulo, continua válido.

## `destinos`

Cada destino que a pessoa informou, na ordem em que deve ser considerado.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_da_viagem` | `uuid` | FK `viagens.id` | sim | — | `ON DELETE CASCADE` |
| `ordem_do_destino` | `integer` | — | sim | — | `CHECK (ordem_do_destino > 0)`. 1 é o primeiro destino |
| `nome_destino` | `text` | — | sim | — | texto usado pelos fluxos já publicados. No formulário, é o nome da cidade escolhida. O serviço não copia este campo de `cidade` nem divide o texto |
| `id_lugar` | `uuid` | FK `lugares.id` | não | — | `ON DELETE RESTRICT`. Lugar interno, quando a parada ou o destino aponta para um estabelecimento já cadastrado. Não recebe Place ID |
| `pais` | `text` | — | não | — | nome do país selecionado. Nulo nos registros anteriores |
| `sigla_do_pais` | `char(2)` | — | não | — | ISO 3166-1 alpha-2. `CHECK`: nulo ou duas letras maiúsculas. A aplicação só aceita sigla do catálogo local |
| `cidade` | `text` | — | não | — | nome da cidade selecionada. Não substitui `nome_destino` |
| `id_google_cidade` | `text` | — | não | — | Place ID da cidade. Identificador externo. Não é UUID e não referencia `lugares` |
| `quantidade_de_dias` | `integer` | — | não | — | permanência neste destino. `CHECK`: nulo ou maior que zero. Não substitui `viagens.quantidade_de_dias` nem `propostas.quantidade_de_dias` |

Único `(id_da_viagem, ordem_do_destino)`. Índice em `id_lugar`. Os cinco campos de país, cidade e permanência são nulos para não obrigar registros antigos. `id_google_cidade` não entra no lugar de `id_lugar`.

## `pontos_destino`

Pontos turísticos escolhidos no questionário para um destino. A seleção não entra no catálogo compartilhado de `lugares`.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | identificador da seleção |
| `id_do_destino` | `uuid` | FK `destinos.id` | sim | — | `ON DELETE CASCADE`. A seleção pertence a um destino e não é compartilhada com outro |
| `ordem` | `integer` | — | sim | — | `CHECK (ordem > 0)`. 1 é a primeira seleção enviada |
| `nome` | `text` | — | sim | — | nome mostrado na sugestão |
| `id_google` | `text` | — | sim | — | Place ID do ponto. Não é UUID e não referencia `lugares.id` |
| `texto` | `text` | — | não | — | descrição completa, quando a sugestão a trouxe |
| `local` | `text` | — | não | — | linha de localização, sem o nome do ponto |
| `cidade` | `text` | — | não | — | cidade, quando a sugestão a trouxe |
| `pais` | `text` | — | não | — | país, quando a sugestão o trouxe |

Único `(id_do_destino, ordem)`. Único `(id_do_destino, id_google)`. O mesmo Place ID pode existir em destinos diferentes. Destino antigo não tem linha nesta tabela. Latitude e longitude não entram: a sugestão do questionário não as traz.

## `propostas`

Cada proposta de roteiro gerada ou ajustada. A pessoa vê só a proposta marcada como a que aparece na lista. Uma tentativa que falhou não substitui essa proposta.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_da_viagem` | `uuid` | FK `viagens.id` | sim | — | `ON DELETE CASCADE` |
| `numero_da_proposta` | `integer` | — | sim | — | `CHECK (numero_da_proposta > 0)`. 1 é a primeira proposta |
| `status_exibicao` | `text` | — | sim | `rascunho` | `rascunho` ainda não mostra. `aprovado` mostra. `aprovado_com_ressalvas` mostra com avisos. `bloqueado` não mostra |
| `atual` | `boolean` | — | sim | `false` | verdadeiro só na proposta que aparece na lista. No máximo uma por viagem |
| `data_inicio` | `date` | — | sim | — | dia em que esta proposta de roteiro começa |
| `quantidade_de_dias` | `integer` | — | sim | — | `CHECK (quantidade_de_dias > 0)` |
| `data_criacao` | `timestamptz` | — | sim | `now()` | momento em que esta proposta foi gravada |

Único `(id_da_viagem, numero_da_proposta)`. Único parcial `(id_da_viagem) WHERE atual`.

O `CHECK` da proposta visível é: `atual = false OR status_exibicao IN ('aprovado', 'aprovado_com_ressalvas')`.

`rascunho` ainda não pode ser mostrado. `aprovado` pode. `aprovado_com_ressalvas` pode, com avisos. `bloqueado` não pode.

## `dias_roteiro`

Um dia do calendário de uma proposta. Se a proposta começa numa segunda-feira, o dia 1 é essa segunda e o dia 2 é a terça.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_proposta` | `uuid` | FK `propostas.id` | sim | — | `ON DELETE CASCADE` |
| `numero_do_dia` | `integer` | — | sim | — | `CHECK (numero_do_dia > 0)`. 1 é o primeiro dia |
| `data_dia` | `date` | — | sim | — | a data desse dia, por exemplo 12 de maio |
| `titulo_do_dia` | `text` | — | não | — | — |

Único `(id_proposta, numero_do_dia)`. Único `(id_proposta, data_dia)`.

## `paradas`

Uma parada dentro de um dia: o que fazer, em qual cidade e em qual horário.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_do_dia` | `uuid` | FK `dias_roteiro.id` | sim | — | `ON DELETE CASCADE` |
| `ordem_no_dia` | `integer` | — | sim | — | `CHECK (ordem_no_dia > 0)`. 1 é a primeira parada do dia |
| `id_lugar` | `uuid` | FK `lugares.id` | não | — | `ON DELETE RESTRICT` |
| `nome_da_parada` | `text` | — | sim | — | nome que a proposta deu à atividade |
| `cidade` | `text` | — | sim | — | — |
| `pais` | `text` | — | sim | — | — |
| `hora_de_inicio` | `time` | — | não | — | relógio do destino, sem fuso |
| `hora_de_fim` | `time` | — | não | — | relógio do destino, sem fuso |
| `horario_visita` | `text` | — | sim | `ainda_nao_verificado` | `ainda_nao_verificado` = ainda não olhamos. `horario_desconhecido` = o Google não informou. `dentro_do_horario` = a visita cabe. `fora_do_horario` = a visita fica com o lugar fechado |
| `comentario` | `text` | — | não | — | comentário opcional sobre esta parada. Campo legado: a tela o usa quando os campos abaixo vêm nulos |
| `tipo_da_parada` | `text` | — | não | — | `CHECK paradas_tipo`: nulo ou `atracao`, `restaurante`, `hospedagem`, `deslocamento`, `chegada`, `livre`. Nulo = parada anterior à Tarefa 9 (ou criada pelo assistente), tratada pela regra antiga de atividade genérica. `deslocamento`, `chegada` e `livre` nunca têm marcador falso |
| `atividade_principal` | `text` | — | não | — | o que a pessoa fará, em uma frase (protagonista do card). Limite de tamanho no esquema da API, não no banco |
| `descricao` | `text` | — | não | — | explicação específica do local. Limite no esquema da API |
| `destaques` | `jsonb` | — | não | — | lista de textos. `CHECK paradas_destaques`: nulo ou array com no máximo 8 itens. O tipo dos itens (texto) é validado pela API |
| `dicas` | `jsonb` | — | não | — | lista de textos. `CHECK paradas_dicas`: nulo ou array com no máximo 6 itens |
| `origem_da_hospedagem` | `text` | — | não | — | `CHECK paradas_origem_da_hospedagem`: nulo, `sugerida` (escolha do ViaGen) ou `informada` (a pessoa pediu o hotel pelo assistente). Só tem sentido em parada de tipo `hospedagem`; o backend limpa o campo quando o tipo muda. Nulo em parada de hospedagem = `sugerida` (dados anteriores à Tarefa 12). Migration `2026-11-23-hospedagem-aeroportos-trechos.sql` |

As cinco colunas novas entraram em 18 de novembro de 2026 (`db/migracoes/2026-11-18-paradas-tipo-e-conteudo.sql`), todas nulas. Não guardam preço, horário de funcionamento, nota nem telefone: o texto gerado é conferido no backend antes de gravar.

Único `(id_do_dia, ordem_no_dia)`. Índice em `id_lugar`.

`time` evita converter a atração para o fuso do servidor. A grade semanal de funcionamento do Google não é coluna.

## `lugares`

Lugar que o Google reconheceu. Várias viagens podem apontar para o mesmo lugar. Não guarda texto particular do viajante.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_google` | `text` | UK | sim | — | o código que o Google dá a esse lugar. Único |
| `nome_do_lugar` | `text` | — | sim | — | — |
| `endereco_completo` | `text` | — | não | — | — |
| `cidade` | `text` | — | não | — | — |
| `pais` | `text` | — | não | — | — |
| `sigla_do_pais` | `char(2)` | — | não | — | duas letras, quando conhecida |
| `latitude` | `numeric(9,6)` | — | não | — | entre -90 e 90 |
| `longitude` | `numeric(9,6)` | — | não | — | entre -180 e 180 |
| `tipo_busca` | `text` | — | sim | — | `busca_de_texto_no_google` = pelo nome. `geocodificacao` = pelo endereço |
| `data_consulta` | `timestamptz` | — | sim | `now()` | quando o Google devolveu esse lugar |

`numeric(9,6)` guarda cerca de 0,11 m. É suficiente para um ponto turístico e não exige PostGIS. As duas coordenadas são nulas juntas ou preenchidas juntas. Essa paridade fica na aplicação, para permitir o lugar recém-criado só com o código do Google.

`busca_de_texto_no_google` é a busca textual da API Places. `geocodificacao` é a API de Geocoding. Os nomes oficiais das APIs não foram traduzidos no valor, porque são o nome do serviço.

## `trajetos`

O caminho entre duas paradas seguidas do mesmo dia: distância, tempo e meio de transporte.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_saida` | `uuid` | FK `paradas.id`, UK | sim | — | `ON DELETE CASCADE`. Parada de saída |
| `id_chegada` | `uuid` | FK `paradas.id`, UK | sim | — | `ON DELETE CASCADE`. Parada de chegada |
| `transporte` | `text` | — | não | — | meio do trecho. O backend grava `carro` nos trechos novos (Tarefa 9). Trechos antigos podem ter `a pé`, `caminhada` etc. A lista segue aberta |
| `distancia_em_metros` | `integer` | — | não | — | `CHECK (>= 0)` quando não nulo |
| `tempo_em_segundos` | `integer` | — | não | — | `CHECK (>= 0)` quando não nulo |
| `servico` | `text` | — | sim | `rotas_do_google` | quem mediu. O padrão é o Google Rotas |
| `data_calculo` | `timestamptz` | — | não | — | quando essa distância e esse tempo foram calculados |
| `assinatura` | `text` | — | não | — | Tarefa 17. `CHECK`: 16 caracteres hexadecimais. Hash do que foi enviado ao Routes (modo, preferência e, de cada ponta, lugar e coordenada com 6 casas). Nula = medida anterior: vale pelos ids consecutivos |

`CHECK (id_saida <> id_chegada)`.

Cada parada tem no máximo um trajeto de saída e um de chegada, porque as duas chaves são únicas. Não há coluna com o desenho da linha no mapa.

## `trechos_da_hospedagem`

Os trechos que fecham o dia em torno da hospedagem ou do aeroporto: `chegada` (Tarefa 17, só no dia 1: do aeroporto de chegada até o hotel), `ida` (do início do dia, saindo da hospedagem ou do aeroporto de chegada, até a primeira parada) e `retorno` (da última parada até a hospedagem ou o aeroporto de saída). Não cabe em `trajetos`, que liga duas paradas e tem chaves únicas por parada. Tabela da Tarefa 12, migration `2026-11-23-hospedagem-aeroportos-trechos.sql`.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_do_dia` | `uuid` | FK `dias_roteiro.id` | sim | — | `ON DELETE CASCADE`. Dia a que o trecho pertence |
| `papel` | `text` | — | sim | — | `CHECK`: `chegada`, `ida` ou `retorno`. Com `id_do_dia`, forma a chave única `indice_unico_trecho_do_dia`: um trecho de cada papel por dia |
| `id_parada` | `uuid` | FK `paradas.id` | sim | — | `ON DELETE CASCADE`. Em `ida`, a primeira parada do dia (destino do trecho). Em `retorno`, a última (origem do trecho). Em `chegada`, a parada do hotel do dia 1 (destino do trecho) |
| `id_lugar` | `uuid` | FK `lugares.id` | sim | — | `ON DELETE RESTRICT`. O outro ponto do trecho: a hospedagem ou o aeroporto, com coordenada de `lugares`. Em `ida` é a origem; em `retorno`, o destino |
| `tipo_do_ponto` | `text` | — | sim | — | `CHECK`: `hospedagem`, `aeroporto_de_chegada` ou `aeroporto_de_saida`. Diz o que `id_lugar` representa neste dia |
| `transporte` | `text` | — | não | — | `carro` nos trechos novos |
| `distancia_em_metros` | `integer` | — | não | — | `CHECK (>= 0)` quando não nulo |
| `tempo_em_segundos` | `integer` | — | não | — | `CHECK (>= 0)` quando não nulo |
| `servico` | `text` | — | sim | `rotas_do_google` | quem mediu |
| `data_calculo` | `timestamptz` | — | não | — | quando foi calculado |
| `assinatura` | `text` | — | não | — | Tarefa 17. `CHECK`: 16 caracteres hexadecimais. Hash do que foi enviado ao Routes (modo, preferência e, de cada ponta, lugar e coordenada com 6 casas). Nula = medida anterior: vale pelos ids do plano |

Índices `indice_trecho_da_hospedagem_parada` e `indice_trecho_da_hospedagem_lugar`. Como em `trajetos`, não há coluna com o desenho da linha: a polilinha volta só na resposta do cálculo do dia. O backend apaga e recalcula o trecho quando a ordem, o horário ou o hotel do dia mudam; excluir o dia ou a parada apaga o trecho em cascata.

## `conversas`

A conversa do assistente exclusiva de uma viagem. No máximo uma por viagem.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_da_viagem` | `uuid` | FK, UK `viagens.id` | sim | — | `ON DELETE CASCADE` |
| `data_criacao` | `timestamptz` | — | sim | `now()` | momento em que a conversa foi aberta |
| `data_atualizacao` | `timestamptz` | — | sim | `now()` | momento da última mensagem |

## `mensagens`

Cada fala que aparece no chat: o que a pessoa escreveu ou o que o assistente respondeu.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_da_conversa` | `uuid` | FK `conversas.id` | sim | — | `ON DELETE CASCADE` |
| `ordem_da_mensagem` | `integer` | — | sim | — | `CHECK (ordem_da_mensagem > 0)`. 1 é a primeira fala, 2 a segunda |
| `quem_escreveu` | `text` | — | sim | — | `usuario` se a pessoa escreveu, `assistente` se o ViaGen respondeu |
| `texto_da_mensagem` | `text` | — | sim | — | texto exibido no chat |
| `data_envio` | `timestamptz` | — | sim | `now()` | momento em que a mensagem foi gravada |
| `fontes` | `jsonb` | — | não | — | Tarefa 17. Só em fala do assistente: lista de 1 a 3 itens `{titulo, url, origem}` (`origem`: `google_maps` ou `web`; `url` https). Nula na fala sem fonte. `CHECK mensagens_fontes` |
| `fontes_consultadas_em` | `date` | — | não | — | Tarefa 17. Data (do servidor) em que as fontes foram obtidas. Só existe junto de `fontes` |

Único `(id_da_conversa, ordem_da_mensagem)`.

## `geracoes`

Cada tentativa de criar o primeiro roteiro ou de aplicar um pedido do assistente. A tentativa pode terminar sem uma versão nova.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_da_viagem` | `uuid` | FK `viagens.id` | sim | — | `ON DELETE CASCADE` |
| `origem` | `text` | — | sim | — | `planejamento_inicial` ou `ajuste_do_assistente` |
| `id_mensagem` | `uuid` | FK `mensagens.id` | não | — | `ON DELETE SET NULL`. Preenchido quando o chat pediu o ajuste |
| `status_geracao` | `text` | — | sim | `pendente` | `pendente` = ainda não começou. `em_andamento` = está gerando. `concluida` = gerou uma proposta. `bloqueada` = a proposta não pode ser mostrada. `falhou` = deu erro |
| `id_proposta_gerada` | `uuid` | FK `propostas.id`, UK | não | — | `ON DELETE SET NULL`. Vazio quando a geração não produziu roteiro |
| `codigo_erro` | `text` | — | não | — | nome curto do erro, para a equipe. Não é a frase que a pessoa lê |
| `data_pedido` | `timestamptz` | — | sim | `now()` | quando a pessoa pediu para gerar |
| `data_inicio` | `timestamptz` | — | não | — | quando o trabalho começou |
| `data_fim` | `timestamptz` | — | não | — | quando o trabalho terminou |

Índice `(id_da_viagem, data_pedido DESC)`. Índice parcial `indice_geracoes_em_aberto` em `status_geracao` para `pendente` e `em_andamento`. Índice `indice_mensagem_da_geracao` em `id_mensagem`. `CHECK` `geracoes_origem` e `geracoes_status` fecham as listas de `origem` e `status_geracao`.

## `chamadas_ia`

Cada chamada feita a um modelo durante uma tentativa. Guarda custo e tamanho, não o texto enviado nem a resposta integral.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_geracao` | `uuid` | FK `geracoes.id` | sim | — | `ON DELETE CASCADE` |
| `ordem_da_chamada` | `integer` | — | sim | — | `CHECK (ordem_da_chamada > 0)`. 1 é a primeira chamada daquela tentativa |
| `fornecedor` | `text` | — | sim | — | nome do serviço, como a marca `openai` |
| `modelo` | `text` | — | sim | — | qual IA respondeu, por exemplo `gpt-6-luna`. Esse nome é o da OpenAI |
| `esforco` | `text` | — | não | — | quanto pedimos para a IA pensar antes de responder |
| `modo_de_raciocinio` | `text` | — | não | — | modo enviado, se houver |
| `motivo` | `text` | — | sim | — | `extrair_dados` = entender o pedido. `gerar_roteiro` = escrever o roteiro. `corrigir_roteiro` = consertar o que a conferência recusou |
| `resultado` | `text` | — | sim | — | `concluida` = respondeu. `falhou` = deu erro. `recusada` = a IA não aceitou o pedido |
| `texto_enviado_para_ia` | `integer` | — | não | — | quantos pedaços o ViaGen enviou à IA. A OpenAI chama cada pedaço de token. É contagem, não o texto. `CHECK (>= 0)` quando não nulo |
| `texto_reusado` | `integer` | — | não | — | quantos desses pedaços a IA reaproveitou e cobrou mais barato. É contagem, não o texto reaproveitado. `CHECK (>= 0)` quando não nulo |
| `texto_resposta` | `integer` | — | não | — | quantos pedaços a IA devolveu na resposta. É contagem, não o texto da resposta. `CHECK (>= 0)` quando não nulo |
| `custo_dolar` | `numeric(12,6)` | — | não | — | quanto essa consulta custou, em dólar. `CHECK (>= 0)` quando não nulo |
| `codigo_erro` | `text` | — | não | — | nome curto do erro, para a equipe |
| `data_inicio` | `timestamptz` | — | sim | — | quando a consulta começou |
| `data_fim` | `timestamptz` | — | não | — | quando a consulta terminou |

Único `(id_geracao, ordem_da_chamada)`. Índice em `data_inicio` para custo por período.

`numeric(12,6)` cabe o custo em dólar sem arredondar chamadas baratas para zero cedo demais. Essa moeda é a da tabela de preço do fornecedor. Não é o preço em reais mostrado ao viajante. O código do modelo não é traduzido, porque a chamada usa o identificador oficial.

## `avisos_roteiro`

Cada problema ou aviso encontrado antes de mostrar o roteiro. Um problema esconde o roteiro. Um aviso deixa mostrar, com uma frase na tela.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | — |
| `id_proposta` | `uuid` | FK `propostas.id` | sim | — | `ON DELETE CASCADE` |
| `id_chamada` | `uuid` | FK `chamadas_ia.id` | não | — | `ON DELETE SET NULL` |
| `id_parada` | `uuid` | FK `paradas.id` | não | — | `ON DELETE CASCADE`. Vazio quando o problema não é de uma parada |
| `conferencia` | `text` | — | sim | — | `formato` = a forma. `coerencia_com_o_pedido` = se respeita o que foi pedido. `lugar` = se o lugar existe. `horario` = se está aberto. `trajeto` = se dá tempo de ir |
| `decisao` | `text` | — | sim | — | `nao_mostrar` = esconder. `mostrar_com_aviso` = mostrar e avisar |
| `problema` | `text` | — | sim | — | nome curto do problema, para a equipe |
| `mensagem` | `text` | — | sim | — | a frase que a pessoa lê |
| `data_criacao` | `timestamptz` | — | sim | `now()` | momento em que o resultado foi gravado |

Índice em `id_proposta`. Índices nas chaves opcionais.

`formato` confere a forma do roteiro. `coerencia_com_o_pedido` confere se ele respeita o que foi pedido. `lugar`, `horario` e `trajeto` conferem mapa, funcionamento e deslocamento.

Um resultado `nao_mostrar` impede `aprovado`. Um resultado só `mostrar_com_aviso` permite `aprovado_com_ressalvas`. Essa combinação é da aplicação. O banco guarda o fato.

## `confirmacoes`

Uma alteração do assistente que já foi validada e ainda pode ser confirmada uma única vez. O cliente devolve o `id`. A operação fica nestas colunas; o plano composto (várias operações) fica em `operacoes`. Não há JSON do roteiro e não há prazo.

| Coluna | Tipo | Chave | Obrigatório | Padrão | Restrição |
| --- | --- | --- | --- | --- | --- |
| `id` | `uuid` | PK | sim | `gen_random_uuid()` | o identificador que a tela devolve |
| `id_do_usuario` | `uuid` | FK `usuarios.id` | sim | — | `ON DELETE CASCADE` |
| `id_da_viagem` | `uuid` | FK `viagens.id` | sim | — | `ON DELETE CASCADE` |
| `id_proposta` | `uuid` | FK `propostas.id` | sim | — | proposta vigente no momento do plano. `ON DELETE CASCADE` |
| `id_geracao` | `uuid` | FK `geracoes.id` | não | — | turno que apresentou o plano. `ON DELETE SET NULL` |
| `situacao` | `text` | — | sim | `pendente` | `pendente`, `executada` ou `cancelada` |
| `tipo` | `text` | — | sim | — | as seis operações executáveis do plano (confirmação de uma operação) ou, no plano composto, `plano_composto`, `ajustar_chegada`, `ajustar_saida` (Tarefa 12), `deslocar_a_partir_de` ou `ajustar_ritmo`. As operações `definir_hospedagem`, `definir_aeroporto_chegada` e `definir_aeroporto_saida` não são tipos de coluna: viajam dentro de `operacoes` de um `plano_composto` |
| `entidade` | `text` | — | sim | — | `parada` ou `dia` |
| `referencia` | `text` | — | sim | — | texto curto da operação, como `adicionar_parada:2:2` |
| `id_do_dia` | `uuid` | — | não | — | dia resolvido pelo backend. Não é chave estrangeira |
| `id_da_parada` | `uuid` | — | não | — | parada resolvida pelo backend. Não é chave estrangeira |
| `id_do_lugar` | `uuid` | — | não | — | lugar já existente no catálogo. Não é chave estrangeira |
| `numero_do_dia` | `integer` | — | não | — | `CHECK (> 0)` quando não nulo |
| `numero_do_dia_destino` | `integer` | — | não | — | `CHECK (> 0)` quando não nulo |
| `ordem_no_dia` | `integer` | — | não | — | `CHECK (> 0)` quando não nulo |
| `ordem_no_dia_destino` | `integer` | — | não | — | `CHECK (> 0)` quando não nulo |
| `nome_da_parada` | `text` | — | não | — | nome resolvido |
| `nome_novo` | `text` | — | não | — | nome pedido na substituição |
| `cidade` | `text` | — | não | — | cidade já conferida com a viagem |
| `pais` | `text` | — | não | — | — |
| `hora_de_inicio` | `time` | — | não | — | relógio sem fuso |
| `hora_de_fim` | `time` | — | não | — | relógio sem fuso |
| `duracao_em_minutos` | `integer` | — | não | — | `CHECK (>= 0)` quando não nulo |
| `nova_ordem` | `text` | — | não | — | ordens separadas por vírgula, como `3,1,2`. Não é JSON |
| `explicacao` | `text` | — | sim | — | frase que a pessoa lê |
| `justificativa` | `text` | — | sim | `''` | recorte curto do pedido |
| `estado` | `text` | — | sim | — | resumo do roteiro na hora do plano. Se mudar, a execução recusa |
| `data_criacao` | `timestamptz` | — | sim | `now()` | quando o plano foi apresentado |
| `data_execucao` | `timestamptz` | — | não | — | preenchida só quando `situacao` é `executada` |
| `data_cancelamento` | `timestamptz` | — | não | — | preenchida só quando `situacao` é `cancelada` |
| `operacoes` | `jsonb` | — | não | — | plano composto (B3): array de 1 a 8 operações já resolvidas, executadas em ordem e numa só transação. Nulo na confirmação de uma operação (nas colunas acima). `CHECK` `confirmacoes_operacoes`: nulo só com os seis tipos antigos; preenchido exige array de 1 a 8 e um dos cinco tipos de plano (`ajustar_saida` entra pela migration `2026-11-23-hospedagem-aeroportos-trechos.sql`). Migration `2026-11-18-confirmacoes-plano-composto.sql` |

Índice parcial `indice_confirmacoes_pendentes` em `(id_da_viagem, data_criacao)` para `pendente`.

`CHECK` da tabela: `confirmacoes_situacao` (`pendente`, `executada`, `cancelada`); `confirmacoes_tipo` (os onze tipos acima); `confirmacoes_entidade` (`parada` ou `dia`); `confirmacoes_nova_ordem` (nulo ou inteiros positivos separados por vírgula, `^[1-9][0-9]*(,[1-9][0-9]*)*$`); `confirmacoes_ordem`, `confirmacoes_duracao` e `confirmacoes_operacoes` (descritos nas colunas). `confirmacoes_datas` confere a situação junto com as datas: pendente não tem data de execução nem de cancelamento, executada tem só a de execução e cancelada só a de cancelamento.
