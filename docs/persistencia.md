# Persistência com SQLAlchemy

A infraestrutura está em `app/persistencia.py`. Os modelos mapeados são `Usuario`, `Preferencia`, `Notificacao`, `Configuracao`, `Viagem`, `Destino`, `PontoDestino`, `Proposta`, `DiaRoteiro`, `Parada`, `Lugar`, `Trajeto`, `Conversa`, `Mensagem`, `Geracao`, `ChamadaIA`, `AvisoRoteiro` e `Confirmacao`. São as 18 tabelas de `db/esquema.sql`. `Confirmacao` entrou em DB-16, em 15 de novembro de 2026. A decisão da infraestrutura é a E3, de 24 de outubro de 2026.

## Onde os modelos vão ficar

A classe `Base` é a base declarativa compartilhada. Cada entidade futura será uma subclasse dela, com o nome da tabela e das colunas iguais aos do banco `viagen`.

`registrar_modelos()` é o único lugar que importa esses módulos. O ciclo de vida da aplicação chama essa função ao subir. A suíte de testes chama a mesma função em `tests/conftest.py`, para cada arquivo isolado e para a suíte completa resolver os relacionamentos. Hoje o registro contém `usuarios`, `preferencias`, `notificacoes`, `configuracoes`, `viagens`, `destinos`, `propostas`, `dias_roteiro`, `paradas`, `lugares`, `trajetos`, `conversas`, `mensagens`, `geracoes`, `chamadas_ia`, `avisos_roteiro` e `confirmacoes`.

## Sessão

`criar_aplicacao` guarda a configuração já carregada. No ciclo de vida, a aplicação cria um motor e uma fábrica de sessões e os coloca em `app.state`. No desligamento, descarta o motor.

`obter_sessao` é a dependência do FastAPI para um pedido futuro. Ela abre uma `AsyncSession` e a fecha ao terminar, mesmo quando o pedido falha. A sessão não grava sozinha. O serviço chamado pelo endpoint grava com `Servico.concluir`, em `app/servicos/base.py`. Sem esse chamado, o fechamento desfaz a transação aberta. O desenho está em [architecture/servicos.md](architecture/servicos.md).

`UsuarioRepository`, em `app/repositorios/usuario.py`, `PreferenciaRepository`, em `app/repositorios/preferencia.py`, `NotificacaoRepository`, em `app/repositorios/notificacao.py`, `ConfiguracaoRepository`, em `app/repositorios/configuracao.py`, `ViagemRepository`, em `app/repositorios/viagem.py`, `DestinoRepository`, em `app/repositorios/destino.py`, `PontoDestinoRepository`, em `app/repositorios/ponto_destino.py`, `PropostaRepository`, em `app/repositorios/proposta.py`, `DiaRoteiroRepository`, em `app/repositorios/dia_roteiro.py`, `ParadaRepository`, em `app/repositorios/parada.py`, `LugarRepository`, em `app/repositorios/lugar.py`, `TrajetoRepository`, em `app/repositorios/trajeto.py`, `ConversaRepository`, em `app/repositorios/conversa.py`, `MensagemRepository`, em `app/repositorios/mensagem.py`, `GeracaoRepository`, em `app/repositorios/geracao.py`, `ChamadaIARepository`, em `app/repositorios/chamada_ia.py`, `AvisoRoteiroRepository`, em `app/repositorios/aviso_roteiro.py`, e `ConfirmacaoRepository`, em `app/repositorios/confirmacao.py`, recebem essa sessão. Não abrem outra e não chamam `commit` nem `rollback`. A busca de usuário por e-mail usa `lower`, como o índice `indice_unico_email_do_usuario`. A consulta que devolve só o id também usa esse critério e não traz a linha inteira. A listagem de contas pede de 1 a 100 linhas. O serviço da conta não a chama. A preferência é lida e gravada pela chave `id_do_usuario`: zero ou uma linha por conta. A notificação também: zero ou uma linha por conta, sem página nem filtro. A configuração da conta também: zero ou uma linha por conta, sem página nem filtro. A listagem de viagens filtra `id_do_usuario`, ordena por `data_criacao` decrescente e `id`, e pede de 1 a 100 linhas com `deslocamento`. A listagem de destinos filtra `id_da_viagem`, ordena por `ordem_do_destino` e `id`, e usa o mesmo teto de página. A listagem de propostas filtra `id_da_viagem`, ordena por `numero_da_proposta` e `id`, e usa o mesmo teto. A proposta atual da viagem exige `atual` e status `aprovado` ou `aprovado_com_ressalvas`. A listagem de dias filtra `id_proposta`, ordena por `numero_do_dia` e `id`, e usa o mesmo teto. A listagem de paradas filtra `id_do_dia`, ordena por `ordem_no_dia` e `id`, e usa o mesmo teto. A listagem de lugares ordena por `data_consulta` e `id`, com o mesmo teto. `id_google` é comparado pelo valor exato. A listagem de trajetos filtra só `id_saida` ou só `id_chegada`. A conversa é lida por `id_da_viagem`, no máximo uma por viagem. A listagem de mensagens filtra `id_da_conversa`, ordena por `data_envio` e `ordem_da_mensagem`, e usa o mesmo teto. A listagem de gerações filtra `id_da_viagem`, ordena por `data_pedido` decrescente e `id`, e usa o mesmo teto. A listagem de chamadas filtra `id_geracao`, ordena por `data_inicio` e `ordem_da_chamada`, e usa o mesmo teto. A listagem de avisos filtra `id_proposta`, ordena por `data_criacao` e `id`, e usa o mesmo teto. A listagem de uma chamada também filtra `id_proposta`. Não há uma classe base comum dos repositórios.

## A mesma conexão

O motor usa `Configuracao`, as variáveis `VIAGEN_BANCO_*` e o dialeto `postgresql+psycopg`. É o psycopg 3 já aceito em E2, na API assíncrona. Não há `create_engine` síncrono e não há uma segunda leitura de ambiente.

O pool do SQLAlchemy fica desligado, com `NullPool`. Cada uso abre uma conexão e a fecha, como `app/banco.py` já faz na verificação. O tempo limite continua sendo os 5 segundos de `TEMPO_LIMITE_SEGUNDOS`. Senha vazia não é enviada.

`app/banco.py` segue responsável por `SELECT 1` na verificação. `GET /health` não consulta o banco.

## Modelo `preferencias`

`Preferencia` está em `app/modelos/preferencia.py`. A tabela já existe. O modelo não a cria.

| Coluna | No modelo |
| --- | --- |
| `id_do_usuario` | `uuid`, chave primária e chave estrangeira de `usuarios.id`. Sem `gen_random_uuid()`: o valor é o id da conta |
| `estilo_de_viagem` | `text`, opcional. `CHECK` `preferencias_estilo`: `relaxante`, `equilibrado`, `aventureiro`, `cultural`, `luxo`, `economico`, ou nulo |
| `tipo_de_acomodacao` | `text`, opcional. `CHECK` `preferencias_acomodacao`: `hotel`, `hostel`, `apartamento`, `pousada`, `resort`, ou nulo |
| `interesses` | `text`, opcional, livre |
| `destinos_que_quer_evitar` | `text`, opcional, livre |
| `data_atualizacao` | `timestamptz`, obrigatório, padrão `now()` só na inserção |

O relacionamento é um par: `Usuario.preferencia` e `Preferencia.usuario`. Uma conta tem zero ou uma preferência. A exclusão em cascata é a regra do PostgreSQL, `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. O lado da conta usa `passive_deletes`, para o ORM deixar essa exclusão com o banco. Não há segundo relacionamento.

O `CHECK` vale no PostgreSQL. O modelo registra o mesmo contrato e não converte rótulos da tela, como Relaxante ou Econômico. Não há gatilho: uma alteração da linha não muda `data_atualizacao` sozinha. Não há índice além de `preferencias_pkey`.

## Modelo `notificacoes`

`Notificacao` está em `app/modelos/notificacao.py`. A tabela já existe. O modelo não a cria.

`id_do_usuario` é `uuid`, chave primária e chave estrangeira de `usuarios.id`, com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Não há `gen_random_uuid()`: o valor é o id da conta. Uma conta tem zero ou uma linha: `Usuario.notificacao` e `Notificacao.usuario`. O lado da conta usa `passive_deletes` e não é uma lista. O banco não cria essa linha junto com a conta.

`avisa_roteiro` e `avisa_viagem` são `boolean`, padrão `true`. `avisa_novidades` é `boolean`, padrão `false`. `data_atualizacao` é `timestamptz`, padrão `now()` só na inserção. Não há `CHECK`, índice extra nem gatilho.

## Modelo `configuracoes`

`Configuracao` está em `app/modelos/configuracao.py`. A tabela já existe. O modelo não a cria. Essa classe é o registro da conta. A classe de ambiente em `app/configuracao.py` tem o mesmo nome e é outra coisa.

`id_do_usuario` é `uuid`, chave primária e chave estrangeira de `usuarios.id`, com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Não há `gen_random_uuid()`: o valor é o id da conta. Uma conta tem zero ou uma linha: `Usuario.configuracao` e `Configuracao.usuario`. O lado da conta usa `passive_deletes` e não é uma lista. O banco não cria essa linha junto com a conta.

`idioma` é `text`, padrão `pt-BR`, e o `CHECK` `configuracoes_idioma` só aceita esse código. `tamanho_da_fonte` é `text`, padrão `padrao`, com o `CHECK` `configuracoes_tamanho_da_fonte` (`pequeno`, `padrao`, `grande`, `muito_grande`; migration `2026-11-18-configuracoes-tamanho-da-fonte.sql`). `aparencia_da_tela` é `text`, padrão `sistema`, e o `CHECK` `configuracoes_aparencia` só aceita `claro`, `escuro` e `sistema`. `data_atualizacao` é `timestamptz`, padrão `now()` só na inserção. Não há índice extra nem gatilho.

## Modelo `viagens`

`Viagem` está em `app/modelos/viagem.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_do_usuario` referencia `usuarios.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma conta tem zero ou mais viagens: `Usuario.viagens` e `Viagem.usuario`. O lado da conta usa `passive_deletes`.

`id_lugar_partida` referencia `lugares.id` com `ON DELETE RESTRICT`. O par é `Viagem.lugar_partida` e `Lugar.viagens`. O lado do lugar usa `passive_deletes="all"`.

`quantidade_de_dias` e `quantidade_de_viajantes` são `integer` maiores que zero. `data_de_inicio` é `date`. `faixa_de_orcamento` aceita os seis códigos antigos, `ate_1000`, `de_1000_a_2500`, `de_2500_a_5000`, `de_5000_a_10000`, `acima_10000` e `personalizado`. `orcamento_por_pessoa` é `numeric(12, 2)`, nulo nas faixas predefinidas e obrigatório quando a faixa é `personalizado`. O valor é por pessoa, na moeda da viagem, e não é o total. `moeda` é `char(3)`, padrão `BRL`. O PostgreSQL grava esse padrão como `'BRL'::bpchar`.

`atracoes`, `observacoes`, `link_da_imagem_de_capa` e `resumo_do_roteiro` são textos opcionais. `data_criacao` e `data_atualizacao` usam `now()` só na inserção. Não há gatilho. Os índices são `indice_viagens_do_usuario_por_data`, em `(id_do_usuario, data_criacao DESC)`, e `indice_lugar_de_partida`.

## Modelo `destinos`

`Destino` está em `app/modelos/destino.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_da_viagem` referencia `viagens.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma viagem tem zero ou mais destinos: `Viagem.destinos` e `Destino.viagem`. O lado da viagem usa `passive_deletes`. O banco não exige ao menos um destino; essa exigência, quando existir, fica na aplicação.

`ordem_do_destino` é `integer` maior que zero. O par `(id_da_viagem, ordem_do_destino)` é único, na restrição `indice_unico_destino_na_viagem`. `nome_destino` é `text` obrigatório. `id_lugar` referencia `lugares.id` com `ON DELETE RESTRICT` e tem o índice `indice_lugar_do_destino`. O par é `Destino.lugar` e `Lugar.destinos`. O lado do lugar usa `passive_deletes="all"`.

`pais`, `cidade` e `id_google_cidade` são `text` opcionais. `sigla_do_pais` é `char(2)` opcional e, quando vem, precisa de duas letras maiúsculas. `quantidade_de_dias` é `integer` opcional e, quando vem, maior que zero. `id_google_cidade` não tem chave estrangeira. Esses campos nasceram em 13 de novembro de 2026 e ficam nulos nas linhas anteriores.

## Modelo `propostas`

`Proposta` está em `app/modelos/proposta.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_da_viagem` referencia `viagens.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma viagem tem zero ou mais propostas: `Viagem.propostas` e `Proposta.viagem`. O lado da viagem usa `passive_deletes`.

`numero_da_proposta` é `integer` maior que zero. O par `(id_da_viagem, numero_da_proposta)` é único. `status_exibicao` é `text`, padrão `rascunho`, e só aceita `rascunho`, `aprovado`, `aprovado_com_ressalvas` e `bloqueado`. `atual` é `boolean`, padrão `false`. Ele só pode ser verdadeiro quando o status é `aprovado` ou `aprovado_com_ressalvas`.

O índice `indice_uma_proposta_atual_por_viagem` é único e parcial: vale para `(id_da_viagem) WHERE atual`. Assim o banco aceita várias propostas com `atual` falso e no máximo uma com `atual` verdadeiro por viagem. `data_inicio` é `date`. `quantidade_de_dias` é `integer` maior que zero. `data_criacao` usa `now()` só na inserção.

## Modelo `dias_roteiro`

`DiaRoteiro` está em `app/modelos/dia_roteiro.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_proposta` referencia `propostas.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma proposta tem zero ou mais dias: `Proposta.dias` e `DiaRoteiro.proposta`. O lado da proposta usa `passive_deletes`.

`numero_do_dia` é `integer` maior que zero. `data_dia` é `date`. Os dois são obrigatórios e cada um é único dentro da proposta, nas restrições `indice_unico_numero_do_dia` e `indice_unico_data_do_dia`. `titulo_do_dia` é `text` opcional. Não há outro índice nem gatilho.

## Modelo `paradas`

`Parada` está em `app/modelos/parada.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_do_dia` referencia `dias_roteiro.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Um dia tem zero ou mais paradas: `DiaRoteiro.paradas` e `Parada.dia`. O lado do dia usa `passive_deletes`.

`ordem_no_dia` é `integer` maior que zero e é única dentro do dia. `nome_da_parada`, `cidade` e `pais` são `text` obrigatórios. `hora_de_inicio` e `hora_de_fim` são `time` sem fuso, opcionais. O banco não compara as duas. `horario_visita` é `text`, padrão `ainda_nao_verificado`, e só aceita `ainda_nao_verificado`, `horario_desconhecido`, `dentro_do_horario` e `fora_do_horario`. `comentario` é `text` opcional.

`id_lugar` referencia `lugares.id` com `ON DELETE RESTRICT` e tem o índice `indice_lugar_da_parada`. O relacionamento é `Parada.lugar` e `Lugar.paradas`. Apagar o lugar não apaga a parada: o banco recusa enquanto ela existir. Cada parada tem no máximo um trajeto de saída e um de chegada: `Parada.trajeto_saida` e `Parada.trajeto_chegada`.

## Modelo `trajetos`

`Trajeto` está em `app/modelos/trajeto.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_saida` e `id_chegada` referenciam `paradas.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. As duas são obrigatórias, distintas e cada uma é única. Os pares são `Trajeto.parada_saida` com `Parada.trajeto_saida`, e `Trajeto.parada_chegada` com `Parada.trajeto_chegada`. O lado da parada usa `passive_deletes`.

`transporte` é `text` opcional e não tem lista fechada. `distancia_em_metros` e `tempo_em_segundos` são `integer` opcionais, zero ou mais quando preenchidos. `servico` é `text` obrigatório, padrão `rotas_do_google`. `data_calculo` é `timestamptz` opcional. Não há coluna de custo, índice extra nem gatilho. O banco também não exige que as duas paradas sejam do mesmo dia nem que as ordens sejam consecutivas.

## Modelo `lugares`

`Lugar` está em `app/modelos/lugar.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_google` é `text` obrigatório e único, na restrição `indice_unico_id_google`. `nome_do_lugar` é `text` obrigatório. `endereco_completo`, `cidade` e `pais` são `text` opcionais. `sigla_do_pais` é `char(2)` opcional. `latitude` e `longitude` são `numeric(9,6)` opcionais. A latitude fica entre -90 e 90. A longitude fica entre -180 e 180. O banco não exige que as duas venham juntas. `tipo_busca` é `text` obrigatório e só aceita `busca_de_texto_no_google` e `geocodificacao`. `data_consulta` é `timestamptz`, padrão `now()` só na inserção.

A tabela `lugares` não tem chave estrangeira. Quem aponta para ela é `viagens.id_lugar_partida`, `destinos.id_lugar` e `paradas.id_lugar`, todos opcionais e com `ON DELETE RESTRICT`. Os pares são `Viagem.lugar_partida`, `Destino.lugar` e `Parada.lugar`. O lado do lugar não usa exclusão em cascata.

## Modelo `conversas`

`Conversa` está em `app/modelos/conversa.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_da_viagem` referencia `viagens.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. A restrição `indice_unica_conversa_da_viagem` torna essa coluna única, então cada viagem tem no máximo uma conversa. O par é `Viagem.conversa` e `Conversa.viagem`. O lado da viagem usa `passive_deletes` e não é uma lista.

`data_criacao` e `data_atualizacao` são `timestamptz`, padrão `now()` só na inserção. Não há gatilho que avance `data_atualizacao` quando chega uma mensagem. Não há índice extra. Uma conversa tem zero ou mais mensagens: `Conversa.mensagens` e `Mensagem.conversa`. O lado da conversa usa `passive_deletes`.

## Modelo `mensagens`

`Mensagem` está em `app/modelos/mensagem.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_da_conversa` referencia `conversas.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. `ordem_da_mensagem` é `integer` maior que zero e é única dentro da conversa, na restrição `indice_unico_ordem_da_mensagem`. O banco não exige que a sequência seja contínua. `quem_escreveu` é `text` obrigatório e só aceita `usuario` e `assistente`. `texto_da_mensagem` é `text` obrigatório. `data_envio` é `timestamptz`, padrão `now()` só na inserção.

A tabela `mensagens` não aponta para `geracoes`. Quem aponta para ela é `geracoes.id_mensagem`, opcional e com `ON DELETE SET NULL`. O par é `Mensagem.geracoes` e `Geracao.mensagem`. Apagar a mensagem esvazia a coluna e não apaga a tentativa.

## Modelo `geracoes`

`Geracao` está em `app/modelos/geracao.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_da_viagem` referencia `viagens.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma viagem tem zero ou mais tentativas: `Viagem.geracoes` e `Geracao.viagem`. O lado da viagem usa `passive_deletes`.

`origem` é `text` obrigatório e só aceita `planejamento_inicial` e `ajuste_do_assistente`. `status_geracao` é `text`, padrão `pendente`, e só aceita `pendente`, `em_andamento`, `concluida`, `bloqueada` e `falhou`. `codigo_erro` é `text` opcional. `data_pedido` é `timestamptz`, padrão `now()` só na inserção. `data_inicio` e `data_fim` são `timestamptz` opcionais.

`id_mensagem` é opcional. `id_proposta_gerada` também é opcional, referencia `propostas.id` com `ON DELETE SET NULL` e é única na restrição `indice_unica_proposta_gerada`. Várias tentativas podem ficar sem proposta, porque o PostgreSQL aceita mais de um nulo nessa unicidade. Cada proposta produzida aparece em no máximo uma tentativa: `Proposta.geracao` e `Geracao.proposta_gerada`.

O índice `indice_geracoes_da_viagem_por_data` ordena `(id_da_viagem, data_pedido DESC)`. `indice_geracoes_em_aberto` é parcial e cobre `pendente` e `em_andamento`. `indice_mensagem_da_geracao` indexa `id_mensagem`. Não há gatilho nem coluna com o texto enviado à IA. Uma tentativa tem zero ou mais chamadas: `Geracao.chamadas` e `ChamadaIA.geracao`. O lado da geração usa `passive_deletes`.

## Modelo `chamadas_ia`

`ChamadaIA` está em `app/modelos/chamada_ia.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_geracao` referencia `geracoes.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. `ordem_da_chamada` é `integer` maior que zero e é única dentro da geração, na restrição `indice_unico_ordem_da_chamada`.

`fornecedor`, `modelo`, `motivo` e `resultado` são `text` obrigatórios. `motivo` só aceita `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`. `resultado` só aceita `concluida`, `falhou` e `recusada`. `esforco`, `modo_de_raciocinio` e `codigo_erro` são `text` opcionais. `texto_enviado_para_ia`, `texto_reusado` e `texto_resposta` são `integer` opcionais, zero ou mais quando preenchidos. São contagens, não o texto da chamada. `custo_dolar` é `numeric(12,6)` opcional, zero ou mais quando preenchido.

`data_inicio` é `timestamptz` obrigatório e não tem padrão. `data_fim` é `timestamptz` opcional. O índice `indice_chamadas_por_data_inicio` cobre `data_inicio`. Não há gatilho.

A tabela `chamadas_ia` não aponta para `avisos_roteiro`. Quem aponta para ela é `avisos_roteiro.id_chamada`, opcional e com `ON DELETE SET NULL`. O par é `ChamadaIA.avisos` e `AvisoRoteiro.chamada`. Apagar a chamada esvazia a coluna e não apaga o aviso.

## Modelo `avisos_roteiro`

`AvisoRoteiro` está em `app/modelos/aviso_roteiro.py`. A tabela já existe. O modelo não a cria.

`id` é `uuid` com `gen_random_uuid()` no banco. `id_proposta` referencia `propostas.id` com `ON DELETE CASCADE` e `ON UPDATE NO ACTION`. Uma proposta tem zero ou mais avisos: `Proposta.avisos` e `AvisoRoteiro.proposta`. O lado da proposta usa `passive_deletes`.

`id_chamada` é opcional. `id_parada` também é opcional e referencia `paradas.id` com `ON DELETE CASCADE`: apagar a parada apaga o aviso. O par é `Parada.avisos` e `AvisoRoteiro.parada`.

`conferencia` é `text` obrigatório e só aceita `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` e `trajeto`. `decisao` é `text` obrigatório e só aceita `nao_mostrar` e `mostrar_com_aviso`. `problema` e `mensagem` são `text` obrigatórios. `data_criacao` é `timestamptz`, padrão `now()` só na inserção.

Os índices `indice_avisos_da_proposta`, `indice_avisos_da_chamada` e `indice_avisos_da_parada` cobrem as três chaves. Não há unicidade extra nem gatilho. O banco não liga `nao_mostrar` ao status da proposta. Essa combinação fica na aplicação.

## Exclusão deixada no banco

O ORM não usa `cascade="delete"`. Quem apaga ou anula a linha dependente é o `ON DELETE` do PostgreSQL.

Nos relacionamentos de `CASCADE` e de `RESTRICT`, o lado pai usa `passive_deletes="all"`. Com o valor `True`, o SQLAlchemy deixa de carregar filhos ausentes, mas ainda anula a chave estrangeira dos que já estão na sessão. Essa anulação grava `NULL` em `viagens.id_lugar_partida` e em seguida apaga o lugar, furando o `RESTRICT`. Nas colunas obrigatórias, a mesma anulação quebra a cascata com violação de `NOT NULL`, como em `viagens.id_do_usuario` e `preferencias.id_do_usuario`.

O valor `True` permanece só onde o banco faz `SET NULL`: `Mensagem.geracoes`, `Proposta.geracao` e `ChamadaIA.avisos`. Aí anular a coluna dos filhos já carregados coincide com a regra do banco.

## Por que o ORM não cria as tabelas

O banco foi criado por `db/esquema.sql`. Esse script tem restrições, índices parciais e regras que `Base.metadata.create_all()` não reproduz. A aplicação não chama `create_all` nem `drop_all`. A ferramenta de migração continua em aberto na questão 25. Os acréscimos de 13 e 14 de novembro de 2026 estão em `db/migracoes/` e são aplicados com `psql`, sem Alembic.

## Testes

Na raiz do repositório, com o ambiente ativo:

```bash
source .venv/bin/activate
python -m pytest
```

Os testes de `tests/test_persistencia.py` não precisam do PostgreSQL. Eles conferem a base, a fábrica de sessões, o fechamento da sessão, o descarte do motor e o uso do psycopg sem abrir conexão. `tests/test_usuario_repositorio.py`, `tests/test_preferencia_repositorio.py`, `tests/test_notificacao_repositorio.py`, `tests/test_configuracao_repositorio.py`, `tests/test_viagem_repositorio.py`, `tests/test_destino_repositorio.py`, `tests/test_proposta_repositorio.py`, `tests/test_dia_roteiro_repositorio.py`, `tests/test_parada_repositorio.py`, `tests/test_lugar_repositorio.py`, `tests/test_trajeto_repositorio.py`, `tests/test_conversa_repositorio.py`, `tests/test_mensagem_repositorio.py`, `tests/test_geracao_repositorio.py`, `tests/test_chamada_ia_repositorio.py` e `tests/test_aviso_roteiro_repositorio.py` também não abrem o banco: usam uma sessão simulada.

`tests/test_persistencia_integracao.py` executa `SELECT 1` pela sessão no banco local `viagen`. `tests/test_usuario_integracao.py`, `tests/test_preferencia_integracao.py`, `tests/test_notificacao_integracao.py`, `tests/test_configuracao_integracao.py`, `tests/test_viagem_integracao.py`, `tests/test_destino_integracao.py`, `tests/test_proposta_integracao.py`, `tests/test_dia_roteiro_integracao.py`, `tests/test_parada_integracao.py`, `tests/test_lugar_integracao.py`, `tests/test_trajeto_integracao.py`, `tests/test_conversa_integracao.py`, `tests/test_mensagem_integracao.py`, `tests/test_geracao_integracao.py`, `tests/test_chamada_ia_integracao.py`, `tests/test_aviso_roteiro_integracao.py` e `tests/test_modelos_integracao.py` comparam o mapeamento com o catálogo. Nenhum deles grava registros. Precisam do PostgreSQL no ar.

`tests/test_auditoria_persistencia.py` grava e desfaz no banco isolado `viagen_auditoria`. Ele não abre o banco `viagen`. Se `viagen_auditoria` ainda não existir, o teste cria esse banco e aplica `db/esquema.sql`. Cada caso termina em `rollback`.
