# Modelo lógico

Nomes de tabela e de coluna em português, curtos. A tabela dá o contexto. O dicionário explica a coluna. `data_criacao` é o momento do cadastro, `quem_escreveu` diz se a fala é da pessoa ou do assistente, `ordem_da_mensagem` diz qual fala veio primeiro.

A chave primária é `uuid` em todas. Instantes são `timestamptz`. A data da viagem é `date`. O horário local da parada é `time`. Esses nomes são tipos do PostgreSQL, não rótulos do ViaGen.

O detalhe de tipo, nulidade e índice está no [data-dictionary.md](data-dictionary.md). Este arquivo fixa a forma.

## Conta

### `usuarios`

Conta de acesso e dados pessoais.

- PK `id`.
- `email` único, comparado sem distinção de maiúsculas.
- `senha_protegida` obrigatória. É o hash. Nunca a senha em claro.
- `data_aceite_termos` obrigatório.
- `telefone`, `pais_onde_mora` e `caminho_da_foto` opcionais.

### `preferencias`

Uma linha opcional por usuário. PK e FK `id_do_usuario`.

A tela mostra rótulos legíveis, como Relaxante e Hotel. `estilo_de_viagem` e `tipo_de_acomodacao` guardam os códigos sem acento aceitos pelo `CHECK`: `relaxante`, `equilibrado`, `aventureiro`, `cultural`, `luxo`, `economico` e `hotel`, `hostel`, `apartamento`, `pousada`, `resort`. O mapeamento com o rótulo está no dicionário. `interesses` e `destinos_que_quer_evitar` são texto livre.

### `notificacoes`

Uma linha por usuário, criada no cadastro. Três respostas sim ou não, com o mesmo padrão do perfil de exemplo: aviso de roteiro e lembrete ligados, novidades desligadas.

### `configuracoes`

Uma linha por usuário. `idioma` padrão `pt-BR`. `aparencia_da_tela` padrão `sistema`. `tamanho_da_fonte` padrão `padrao` (`pequeno`, `padrao`, `grande`, `muito_grande`).

## Viagem

### `viagens`

Pedido estável de um usuário. O roteiro dia a dia não mora aqui. Mora nas versões.

Obrigatórios: usuário, `local_de_partida`, `quantidade_de_dias`, `quantidade_de_viajantes`, `data_de_inicio`, `faixa_de_orcamento` e `moeda`. A moeda do pedido é `BRL`.

Opcionais: `id_lugar_partida`, `atracoes`, `observacoes`, `link_da_imagem_de_capa`, `resumo_do_roteiro`, `orcamento_por_pessoa` e `meio_de_locomocao`. O orçamento por pessoa só é preenchido quando a faixa é `personalizado` e guarda o valor por pessoa, não o total da viagem. `meio_de_locomocao` e `evitar_pedagios` são **obsoletos** desde 18/11/2026 (DB-18): continuam nas colunas, sem uso; o deslocamento é sempre de carro.

Apagar o usuário apaga as viagens. Apagar a viagem apaga destinos, versões, conversa e tentativas de geração.

### `destinos`

Destinos informados, em ordem.

- FK `id_da_viagem`, obrigatória.
- `ordem_do_destino` começa em 1 e é única na viagem. 1 é o primeiro destino.
- `nome_destino` é o texto usado pelos fluxos já publicados. No formulário, corresponde ao nome da cidade escolhida.
- `id_lugar` é opcional e continua sendo o UUID de `lugares`.
- `pais`, `sigla_do_pais`, `cidade`, `id_google_cidade` e `quantidade_de_dias` são opcionais. O Place ID da cidade não referencia `lugares`. A permanência é a deste destino, distinta da duração da viagem e da proposta.
- `pontos_destino` guarda as seleções do questionário. Cada ponto pertence a um destino, guarda o próprio Place ID e não cria linha em `lugares`. Apagar o destino apaga as seleções.

Uma viagem publicada precisa de ao menos um destino. O banco não impõe “pelo menos um” com facilidade sem procedimento. A regra fica na aplicação.

### `propostas`

Uma proposta gerada ou ajustada.

- `numero_da_proposta` único por viagem, a partir de 1.
- `status_exibicao`: `rascunho`, `aprovado`, `aprovado_com_ressalvas`, `bloqueado`.
- `atual`: no máximo uma proposta visível por viagem.
- Só pode ser a proposta visível se `status_exibicao` for `aprovado` ou `aprovado_com_ressalvas`.
- `data_inicio` e `quantidade_de_dias` são a fotografia daquela proposta.

### `dias_roteiro`

Um dia do calendário daquela proposta de roteiro.

- `numero_do_dia` único na versão, a partir de 1.
- `data_dia` única na proposta. Dia 1 é a data de início. Dia 2 é o dia seguinte.
- `titulo_do_dia` opcional.

### `paradas`

Parada do dia.

- `ordem_no_dia` única no dia, a partir de 1.
- `nome_da_parada`, `cidade` e `pais` obrigatórios.
- `id_lugar` opcional.
- `hora_de_inicio` e `hora_de_fim` opcionais.
- `horario_visita` obrigatório, padrão `ainda_nao_verificado`.
- `comentario` opcional (legado: a tela o usa quando os campos abaixo são nulos).
- Desde 18/11/2026 (DB-19), todos opcionais: `tipo_da_parada` (`atracao`, `restaurante`, `hospedagem`, `deslocamento`, `chegada`, `livre`), `atividade_principal`, `descricao`, `destaques` e `dicas` (listas de texto em `jsonb`).

## Lugar e trajeto

### `lugares`

Catálogo compartilhado do que o Google reconheceu. Sem dono.

- `id_google` único.
- `nome_do_lugar` obrigatório.
- Endereço, cidade, país, sigla e coordenadas opcionais.
- `tipo_busca`: `busca_de_texto_no_google` ou `geocodificacao`.
- `latitude` entre -90 e 90. `longitude` entre -180 e 180.
- Ninguém apaga um lugar referenciado. As FKs usam `RESTRICT`.

### `trajetos`

Caminho entre duas paradas.

- `id_saida` e `id_chegada` obrigatórios, diferentes, cada um único na tabela.
- `transporte` opcional, sem lista fechada enquanto o produto não escolher o padrão.
- `distancia_em_metros` e `tempo_em_segundos` opcionais e não negativos.
- `servico` padrão `rotas_do_google`.
- `data_calculo` opcional.

As duas paradas precisam ser do mesmo dia e ter ordens consecutivas. Isso é regra de aplicação.

## Assistente e IA

### `conversas`

No máximo uma conversa por viagem. `id_da_viagem` é único.

### `mensagens`

Fala visível no chat.

- `ordem_da_mensagem` única na conversa, a partir de 1. A primeira fala é 1, a segunda é 2.
- `quem_escreveu`: `usuario` ou `assistente`.
- `texto_da_mensagem` obrigatório.

Não há fala de sistema.

### `geracoes`

Tentativa de gerar ou ajustar.

- `origem`: `planejamento_inicial` ou `ajuste_do_assistente`.
- `id_mensagem` opcional. Obrigatório na aplicação quando o chat pediu o ajuste.
- `status_geracao`: `pendente`, `em_andamento`, `concluida`, `bloqueada`, `falhou`.
- `id_proposta_gerada` opcional e único.
- `codigo_erro` opcional e curto.

### `chamadas_ia`

Uma chamada de modelo dentro da tentativa.

- `fornecedor` e `modelo` obrigatórios, em texto.
- `esforco`, `modo_de_raciocinio` e `custo_dolar` opcionais.
- `motivo`: `extrair_dados`, `gerar_roteiro` ou `corrigir_roteiro`.
- `resultado`: `concluida`, `falhou` ou `recusada`.
- `texto_enviado_para_ia`, `texto_reusado` e `texto_resposta` são opcionais e não negativos. Contam pedaços cobrados, não o texto. A OpenAI chama cada pedaço de token. `texto_enviado_para_ia` é o que o ViaGen enviou à IA. `texto_reusado` é a parte reaproveitada. `texto_resposta` é o que a IA devolveu.
- `ordem_da_chamada` única na tentativa. 1 é a primeira chamada daquela tentativa.

Não há colunas de prompt, mensagens internas nem resposta bruta. O valor gravado em `fornecedor` pode ser a marca do serviço, como `openai`.

### `avisos_roteiro`

Cada aviso ou bloqueio encontrado antes de mostrar uma proposta de roteiro.

- `conferencia`: `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` ou `trajeto`.
- `decisao`: `nao_mostrar` ou `mostrar_com_aviso`.
- `problema` e `mensagem` obrigatórios.
- Chamada e atividade opcionais.

## Integridade referencial

| Filha | Pai | Ao apagar o pai |
| --- | --- | --- |
| Preferências, avisos e configurações | `usuarios` | `CASCADE` |
| `viagens` | `usuarios` | `CASCADE` |
| Destinos, versões, conversa, tentativas | `viagens` | `CASCADE` |
| Partida, destino e atividade | `lugares` | `RESTRICT` |
| `dias_roteiro` | `propostas` | `CASCADE` |
| `paradas` | `dias_roteiro` | `CASCADE` |
| `trajetos` | Atividades de saída e de chegada | `CASCADE` |
| `mensagens` | `conversas` | `CASCADE` |
| `geracoes.id_mensagem` | Mensagem | `SET NULL` |
| `geracoes.id_proposta_gerada` | Versão | `SET NULL` |
| `chamadas_ia` | `geracoes` | `CASCADE` |
| Resultados da validação | `propostas` | `CASCADE` |
| Resultados da validação | Atividade | `CASCADE` |
| Resultados da validação | Chamada | `SET NULL` |

Atualização de chave primária não é um fluxo do produto. As FKs acompanham o padrão do PostgreSQL, `NO ACTION` na atualização, porque o `uuid` não muda.

## Índices que não são só a chave primária

- E-mail em caixa baixa, único.
- Viagens por usuário e data de criação.
- Destinos por viagem e ordem, único.
- Versões por viagem e número, único.
- Uma versão atual por viagem, índice único parcial.
- Dias por versão e número, único. Dias por versão e data, único.
- Atividades por dia e ordem, único.
- Código do lugar no Google, único.
- Cada ponta do trajeto, única.
- Mensagens por conversa e ordem, único.
- Chamadas por tentativa e ordem, único.
- Tentativas em `pendente` ou `em_andamento`, índice parcial.
- Chaves usadas em junção e cascata: usuário, viagem, versão, dia, lugar, conversa e tentativa.

A justificativa de cada um está no dicionário.
