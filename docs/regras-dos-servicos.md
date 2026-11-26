# Regras dos serviços

Regras de negócio de cada serviço de `app/servicos/` (o padrão comum de camadas, sessão, transação e erros está no [arquitetura.md](arquitetura.md#camadas-e-padrões)). O contrato HTTP é o OpenAPI (`/docs` com `VIAGEN_AMBIENTE=local`) e [integracao-frontend.md](integracao-frontend.md). Serviços que atendem rota ficam em `app/servicos/`; o contexto, os prompts, a geração e o assistente da IA ficam em `app/ia/` (ver [ai/13-arquitetura-de-integracao.md](ai/13-arquitetura-de-integracao.md)).

## Serviço de conta

`UsuarioServico` cadastra, autentica, busca, atualiza, exclui e verifica a existência da própria conta. Os contratos estão em `app/esquemas/usuario.py`.

O cadastro recusa e-mail já usado. A comparação passa por `existe_email` e `buscar_id_por_email`, que usam `lower`, o mesmo critério do índice `indice_unico_email_do_usuario`. Essas duas consultas selecionam só o id. A busca pelo próprio e-mail lê a linha inteira só depois de confirmar que o id é o de quem pede. E-mail de outra conta não carrega o cadastro. A senha digitada vira hash Argon2, com sal próprio, em `senha_protegida`. A conferência também aceita o hash `scrypt` já gravado. A resposta do cadastro é `UsuarioSaida`, sem senha e sem hash.

O login é `autenticar`. Ele recebe `CredenciaisDeAcesso` e a `Configuracao`. Antes de ler a conta, pede um token de prova a `criar_token_de_acesso` e o descarta. Se o segredo não puder assinar, `TokenInvalido` sobe e o banco não é consultado. A busca da conta usa `buscar_por_email`, que também compara com `lower` e devolve a linha, inclusive o hash. Essa leitura fica no login. `buscar_por_email` do serviço continua exigindo o id de quem pede e não serve para entrar.

Conta ausente e senha que não confere levantam `CredenciaisInvalidas`. Na ausência, o serviço ainda chama `conferir_senha` contra um hash Argon2 descartável, para o tempo da resposta não denunciar que o e-mail não existe. O resultado dessa conferência não autentica. O token devolvido sai de uma segunda chamada a `criar_token_de_acesso`, com o id real. O conteúdo é `sub`, `iat` e `exp`. `expira_em` é `viagen_jwt_minutos` em segundos. `AcessoSaida` junta esse token, o tipo `Bearer` e o `UsuarioSaida`. O método não chama `concluir`, não grava o token e não registra senha nem token.

`buscar_autenticado` recebe só o id já assinado no token. Faz uma leitura por `buscar_por_id`. A resposta é `UsuarioSaida`. Conta ausente levanta `NaoAutenticado`, a mesma falha de um token recusado. Não chama `concluir`. `GET /auth/me` chega a esse método por `obter_usuario_atual`.

Busca, atualização, exclusão e existência recebem o id de quem pede e o id do registro. Se os dois diferem, a operação responde como recurso inexistente e não lê a outra conta. A atualização não aceita senha nem id no contrato e grava só `campos_informados`: campo ausente conserva o valor. Não há listagem de contas: o modelo não tem administrador. `GET` e `PATCH /usuarios/{identificador}` passam o id do token como quem pede. A exclusão (`DELETE /usuarios/{identificador}`) exige a senha atual: ver [sessao-e-conta.md](sessao-e-conta.md).

A exclusão apaga a linha de `usuarios` pelo repositório. Filhos em cascata ficam com o `ON DELETE CASCADE` do banco. O serviço não percorre esses relacionamentos. O cadastro da conta não cria preferências.

## Serviço de preferências

`PreferenciaServico` está em `app/servicos/preferencia.py`. Os contratos estão em `app/esquemas/preferencia.py`.

Cada conta tem zero ou uma linha. O cadastro exige a conta e recusa a segunda linha. Busca sem linha devolve ausência. Atualização e exclusão de linha ausente respondem como recurso inexistente.

O contrato de entrada aceita o código do banco e o rótulo do dicionário, como `economico` e `Econômico`, `hotel` e `Hotel`. O valor gravado e devolvido é o código. Texto fora dessas duas formas falha na validação e não vira nulo nem outro código. Campo omitido na atualização fica de fora de `campos_informados` e conserva o valor já gravado. Nulo ou vazio apaga o texto.

Quem pede informa o próprio id e o id da conta. Se diferem, a operação não lê a preferência da outra conta.

## Serviço de viagens

`ViagemServico` está em `app/servicos/viagem.py`. Os contratos estão em `app/esquemas/viagem.py`.

Cada conta tem zero ou mais viagens. O cadastro exige a própria conta. Busca, listagem, atualização, exclusão e a pergunta de posse usam o id de quem pede. Viagem de outra conta responde como recurso inexistente, ou `False` na pergunta de posse, e a listagem dela não é lida.

A listagem repassa `limite` e `deslocamento` ao repositório, que aceita de 1 a 100 linhas e ordena por `data_criacao` decrescente. O contrato da faixa aceita o código do banco e o rótulo do dicionário, como `ate_3000` e `até 3.000`. O valor gravado e devolvido é o código. Texto fora dessas duas formas falha na validação. A moeda aceita neste contrato é `BRL`, o padrão já gravado na coluna; outra moeda não é convertida para esse padrão. A questão da moeda em `docs/ai/README.md#questões-em-aberto` continua em aberto.

A atualização grava só `campos_informados` e não muda o dono. Campo ausente conserva o valor. `id_lugar_partida`, quando vem preenchido, precisa ser um lugar já gravado. Lugar ausente responde como recurso inexistente, antes do `flush`, e o serviço não cria esse lugar. O serviço não cria destino, proposta, geração nem conversa, e não percorre esses relacionamentos. A exclusão apaga a linha de `viagens`; filhos em cascata ficam com o banco.

## Serviço de destinos

`DestinoServico` está em `app/servicos/destino.py`. Os contratos estão em `app/esquemas/destino.py`.

Cada viagem tem zero ou mais destinos. O cadastro exige a viagem da própria conta e grava o nome inteiro, sem dividir o texto. País, sigla, cidade, Place ID e dias seguem no mesmo registro. A posição nova é a maior `ordem_do_destino` já gravada, mais um. A listagem devolve uma página, de 1 a 100 linhas, na ordem dessa coluna, com os campos persistidos.

A atualização grava só `campos_informados` e mantém a posição. Campo ausente conserva o valor, inclusive país, cidade, Place ID e dias. `reordenar` recebe todos os identificadores da viagem e reescreve a sequência a partir de 1. A reescrita passa por posições temporárias para não esbarrar na unicidade `(id_da_viagem, ordem_do_destino)`. Lista incompleta, repetida ou com identificador de outra viagem não grava. A exclusão renumera os destinos restantes a partir de 1, na ordem em que estavam.

`id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. `id_google_cidade` não dispara essa busca e não cria linha em `lugares`. O serviço não cria lugar e não consulta mapa. A separação de um texto em vários destinos continua pendente, como a regra RN-09. `GET /viagens/{id}` continua sem embutir destinos; os campos novos saem em `GET /viagens/{id}/destinos`.

Quem pede informa o próprio id e o id da viagem. Viagem de outra conta, ou destino de outra viagem, responde como recurso inexistente. A pergunta de posse devolve `False` sem ler o destino da outra conta.

## Serviço de propostas

`PropostaServico` está em `app/servicos/proposta.py`. Os contratos estão em `app/esquemas/proposta.py`.

Cada viagem tem zero ou mais versões. O cadastro exige a viagem da própria conta, numera a versão a partir de 1 e grava `atual` falso. O status omitido no cadastro fica `rascunho`. O status enviado é gravado como veio. A nova versão não apaga nem altera as anteriores.

A listagem devolve o histórico, em páginas de 1 a 100, por `numero_da_proposta`. `buscar_atual` devolve a versão com `atual` verdadeiro, ou ausência quando não há. `detalhar` acrescenta os dias já gravados, lidos por `DiaRoteiroRepository`. O serviço não cria dia, aviso nem geração e não percorre esses relacionamentos.

`definir_atual` só aceita `aprovado` ou `aprovado_com_ressalvas`. Não muda o status para tornar a versão visível. Na mesma transação, desmarca a atual anterior e só então marca a nova, para o índice `indice_uma_proposta_atual_por_viagem` continuar com uma linha. Se a marcação falha, o serviço não confirma a transação. Atualizar uma versão que já é a atual para `rascunho` ou `bloqueado` responde conflito e mantém o status. A alteração grava só `campos_informados`. Status omitido conserva o gravado e não esconde a versão atual.

Quem pede informa o próprio id e o id da viagem. Versão de outra viagem ou de outra conta responde como recurso inexistente.

## Serviço de dias do roteiro

`DiaRoteiroServico` está em `app/servicos/dia_roteiro.py`. Os contratos estão em `app/esquemas/dia_roteiro.py`.

Cada proposta tem zero ou mais dias. O cadastro exige a proposta da viagem da própria conta. O número é maior que zero. A data gravada é a que veio no pedido, e ela precisa ser `data_inicio + numero_do_dia - 1`. Data diferente responde conflito e não é reescrita.

A listagem devolve uma página, de 1 a 100 linhas, por `numero_do_dia`. A atualização grava só `campos_informados`. Número ou data ausente conserva o valor e continua na conferência da data. A exclusão apaga o dia e não renumera os demais. O serviço não cria parada e não exige que os dias já formem a sequência completa da proposta aprovada.

Quem pede informa o próprio id, a viagem e a proposta. Viagem de outra conta, proposta de outra viagem ou dia de outra proposta responde como recurso inexistente. A pergunta de posse devolve `False` sem ler o dia da outra conta.

## Serviço de paradas

`ParadaServico` está em `app/servicos/parada.py`. Os contratos estão em `app/esquemas/parada.py`.

Cada dia tem zero ou mais paradas. O cadastro exige o dia da proposta da viagem da própria conta. A ordem chega no pedido e é maior que zero. Nome, cidade e país são obrigatórios. O horário de visita omitido no cadastro fica `ainda_nao_verificado`. Na atualização, o campo ausente conserva o valor gravado.

`id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. O serviço não cria lugar, não consulta mapa e não grava trajeto. Horário de início posterior ao fim permanece aceito: a travessia da meia-noite continua pendente, e o serviço não reescreve os relógios. A sobreposição entre paradas do mesmo dia também não é decidida aqui.

A listagem devolve uma página, de 1 a 100 linhas, por `ordem_no_dia`. A exclusão apaga a parada e não renumera as demais. Trajetos ligados a ela saem pelo banco.

Quem pede informa o próprio id, a viagem, a proposta e o dia. Elo quebrado nessa cadeia responde como recurso inexistente. A pergunta de posse devolve `False` sem ler a parada da outra conta.

## Serviço de lugares

`LugarServico` está em `app/servicos/lugar.py`. Os contratos estão em `app/esquemas/lugar.py`. Não há rota de pesquisa nem de seleção de lugares (aposentadas na pós-entrega da Tarefa 14); a pesquisa por texto é a função `pesquisar_no_google`, de `app/mapas/pesquisa.py`.

O lugar é um catálogo compartilhado e não tem dono. `id_google` é obrigatório e único, comparado como foi gravado. Código repetido responde conflito. O tipo de busca aceita `busca_de_texto_no_google` e `geocodificacao`.

Latitude e longitude ficam as duas vazias ou as duas preenchidas, dentro dos intervalos do `CHECK`. Uma só coordenada falha na validação e não é completada com zero. A listagem repassa `limite` e `deslocamento` ao repositório, que não oferece outro filtro e ordena por `data_consulta`.

A atualização substitui os dados do catálogo e não avança `data_consulta`. Por isso não há rota de alteração: uma conta autenticada não reescreve o lugar usado por outra. Também não há rota de exclusão nem de listagem do catálogo (AUD-01). A exclusão de um lugar ainda apontado por viagem, destino ou parada segue o `RESTRICT` do banco: o `flush` deixa subir o erro de integridade e a transação não é confirmada. O serviço não percorre esses relacionamentos. A pesquisa chama o Google e não grava. A seleção grava só quando o `id_google` ainda não existe e não atualiza a linha antiga. País, cidade e ponto turístico do autocomplete não passam por este serviço: `POST /paises/pesquisa` lê a lista local, `POST /cidades/pesquisa` chama o autocomplete em `app/mapas/cidades.py` e `POST /pontos-turisticos/pesquisa` chama o autocomplete em `app/mapas/pontos.py`. Nenhuma das três grava. O cálculo do deslocamento está em `DeslocamentoServico`, em `app/servicos/deslocamento.py`. As rotas exigem token e não passam o id da conta ao catálogo.

## Serviço de trajetos

`TrajetoServico` está em `app/servicos/trajeto.py`. Os contratos estão em `app/esquemas/trajeto.py`.

O trajeto liga duas paradas do dia da viagem de quem pede. `id_saida` e `id_chegada` são colunas distintas. As duas paradas precisam existir nesse dia, ser diferentes, e a chegada precisa ser a ordem seguinte à saída. Fora disso, a resposta é conflito ou recurso inexistente, e as pontas não são trocadas.

Cada parada tem no máximo um trajeto de saída e um de chegada. A segunda ligação na mesma ponta responde conflito. Distância e tempo, quando vêm, são não negativos. O serviço não os calcula. O campo `servico` omitido no cadastro fica `rotas_do_google`, o padrão da coluna; isso não consulta o mapa. `data_calculo` só é gravada se vier no pedido.

A busca pelo id percorre as paradas do dia e a listagem de saída, para não ler um trajeto de outra viagem. A listagem por saída ou por chegada devolve no máximo uma linha, porque a chave é única. A exclusão apaga só o trajeto encontrado nesse dia.

A atualização grava só `campos_informados`. Campo ausente conserva o valor. Ponta omitida permanece a já gravada; as duas são conferidas de novo como paradas seguidas do mesmo dia. As rotas passam o id do token e os UUIDs do caminho. O corpo não escolhe a conta, a viagem, a proposta nem o dia.

## Serviço de proposta de ordem (removido)

`OtimizacaoServico` e o esquema de otimização saíram na Etapa 3 da Tarefa 12. A ordem sugerida só existe como consulta de leitura do assistente (`app/ia/consulta.py`, `propor_ordem`), sobre `app/mapas/ordem.py` e `app/mapas/matriz.py`.

## Serviço de conversas

`ConversaServico` está em `app/servicos/conversa.py`. O contrato de saída está em `app/esquemas/conversa.py`.

Cada viagem tem zero ou uma conversa. O cadastro exige a viagem da própria conta e recusa a segunda. Não há corpo de entrada: a conversa nasce só com a viagem, e as datas ficam com o padrão do banco. Nenhuma mensagem é criada.

A busca pela viagem devolve a conversa ou ausência. A busca pelo id só devolve a conversa dessa viagem. A pergunta de existência devolve `False` quando a viagem é de outra conta, sem ler a conversa, e não tem rota. A exclusão apaga a linha de `conversas`. As mensagens saem pelo `ON DELETE CASCADE`. O serviço não percorre esse relacionamento e não chama o assistente. `data_atualizacao` passa a ser o momento da última mensagem quando uma fala é gravada, alterada ou excluída. As rotas passam o id do token e o UUID da viagem. Não há corpo que escolha a conta.

## Serviço de mensagens

`MensagemServico` está em `app/servicos/mensagem.py`. Os contratos estão em `app/esquemas/mensagem.py`.

Toda fala pertence à conversa da viagem de quem pede. A cadeia é mensagem, conversa, viagem e conta. Fora dela, a resposta é recurso inexistente, sem ler a mensagem de outra conta.

`quem_escreveu` aceita só `usuario` e `assistente`. O texto é obrigatório. A ordem começa em 1 e o serviço soma um ao maior número já gravado na conversa. O horário de envio fica com o padrão do banco. Cadastro, alteração e exclusão avançam `data_atualizacao` da conversa na mesma transação.

A mensagem não tem coluna de geração. O cadastro só é chamado pelo servidor (turno do assistente); não há rota pública de `POST` (AUD-16). Se o cadastro informa `id_da_geracao`, a tentativa precisa existir na mesma viagem e ainda não apontar para uma fala. O serviço grava `geracoes.id_mensagem`. Se a tentativa já tem fala, a resposta é conflito e a mensagem nova não é gravada. Sem esse id, nenhuma tentativa é criada. A alteração troca remetente e texto e não mexe na geração. A exclusão apaga a fala e deixa o banco esvaziar `id_mensagem` com `ON DELETE SET NULL`. O serviço não carrega esse relacionamento e não chama o assistente.

## Serviço de gerações

`GeracaoServico` está em `app/servicos/geracao.py`. Os contratos estão em `app/esquemas/geracao.py`.

Toda tentativa pertence à viagem de quem pede. Fora dela, a resposta é recurso inexistente, sem ler a geração de outra conta. O cadastro exige `origem` (`planejamento_inicial` ou `ajuste_do_assistente`) e grava `status_geracao` como `pendente`. A data do pedido fica com o padrão do banco.

Mensagem e proposta são opcionais e precisam existir nessa viagem. A mensagem é conferida pela conversa da viagem, sem leitura da fala de outra conta. Cada proposta entra em no máximo uma tentativa; a repetição responde conflito. A alteração substitui status, vínculos, código de erro e as datas de trabalho. Origem, viagem e data do pedido permanecem. O status `concluida` pode ficar sem proposta. O código de erro, quando vem, é um nome curto de até 64 caracteres em minúsculas, dígitos e `_`.

A exclusão apaga a tentativa. As chamadas saem pelo `ON DELETE CASCADE`. A mensagem e a proposta permanecem. O serviço não percorre esses relacionamentos, não marca a proposta como a versão exibida e não chama modelo nenhum.

## Serviço de chamadas à IA

`ChamadaIAServico` está em `app/servicos/chamada_ia.py`. Os contratos estão em `app/esquemas/chamada_ia.py`.

Toda chamada pertence à geração da viagem de quem pede. A cadeia é chamada, geração, viagem e conta. Fora dela, a resposta é recurso inexistente, sem ler a chamada de outra conta. Geração ausente ou de outra viagem recebe o mesmo tratamento.

O cadastro exige a geração já gravada. `ordem_da_chamada` vem no pedido, é maior que zero e é única nessa geração. Ordem repetida sobe como erro de integridade e a transação não é confirmada. O serviço não calcula a próxima ordem. `fornecedor` e `modelo` são texto obrigatório, gravados como vieram. `motivo` aceita `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`. `resultado` aceita `concluida`, `falhou` e `recusada`. A coluna de resultado não tem padrão, então ele entra no cadastro, junto com `data_inicio`. Esforço e modo de raciocínio são opcionais; texto vazio fica nulo.

Contagens e `custo_dolar`, quando vêm, são não negativos. O custo cabe em `numeric(12, 6)`: no máximo seis dígitos antes da vírgula e seis depois. `codigo_erro`, quando vem, é um nome curto de até 64 caracteres em minúsculas, dígitos e `_`, o mesmo formato da geração. Não há campo de prompt nem de resposta.

A alteração substitui resultado, contagens, custo, código de erro e `data_fim`. Campo de consumo omitido fica nulo. Geração, ordem, fornecedor, modelo, esforço, modo, motivo e `data_inicio` permanecem.

A listagem devolve uma página, de 1 a 100 linhas, por `data_inicio` e, no empate, `ordem_da_chamada`. A exclusão apaga a chamada. O aviso que apontava para ela fica com `id_chamada` vazio pelo `ON DELETE SET NULL`. O serviço não percorre esse relacionamento e não apaga o aviso.

Esta camada não escolhe modelo, não calcula custo, não consulta provedor e não gera roteiro.

## Serviço de avisos do roteiro

`AvisoRoteiroServico` está em `app/servicos/aviso_roteiro.py`. Os contratos estão em `app/esquemas/aviso_roteiro.py`.

Todo aviso pertence à proposta da viagem de quem pede. A cadeia é aviso, proposta, viagem e conta. Fora dela, a resposta é recurso inexistente, sem ler o aviso de outra conta. Proposta ausente ou de outra viagem recebe o mesmo tratamento.

O cadastro exige a proposta já gravada. `conferencia` aceita `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` e `trajeto`. `decisao` aceita `nao_mostrar` e `mostrar_com_aviso`. `problema` é um nome curto de até 64 caracteres em minúsculas, dígitos e `_`, o mesmo formato de `codigo_erro`. `mensagem` é a frase obrigatória. A data fica com o padrão do banco.

`id_chamada` e `id_parada` são opcionais. A chamada, quando vem, precisa estar numa geração dessa viagem. A parada, quando vem, precisa estar num dia dessa proposta. Chamada ou parada ausente, ou de outra viagem, responde como recurso inexistente. O serviço percorre as gerações da viagem e os dias da proposta em páginas de até 100, e não lê a chamada nem a parada de outra conta.

A alteração grava só `campos_informados`. Campo ausente conserva o valor. Vínculo omitido permanece o já gravado e é conferido de novo; nulo apaga. Proposta e `data_criacao` permanecem. O serviço não muda `status_exibicao` da proposta: a combinação de `nao_mostrar` com `aprovado` continua fora desta camada. As rotas passam o id do token e os UUIDs do caminho.

A listagem devolve uma página, de 1 a 100 linhas, por `data_criacao` e, no empate, `id`. A exclusão apaga só o aviso. A proposta, a chamada e a parada permanecem. Apagar a chamada esvazia `id_chamada` pelo `ON DELETE SET NULL`. Apagar a parada apaga o aviso pelo `ON DELETE CASCADE`. O serviço não percorre esses relacionamentos para imitar o banco.

Esta camada não gera aviso, não confere o roteiro e não consulta provedor.

## Serviço de notificações

`NotificacaoServico` está em `app/servicos/notificacao.py`. Os contratos estão em `app/esquemas/notificacao.py`. O repositório está em `app/repositorios/notificacao.py`.

Cada conta tem zero ou uma linha. A chave é `id_do_usuario`, a mesma da conta: não há outro identificador, nem página, nem filtro. O cadastro da conta não cria a linha. O cadastro desta linha exige a própria conta e recusa a segunda. Busca sem linha devolve ausência. A listagem devolve essa única linha, ou uma lista vazia. Atualização e exclusão de linha ausente respondem como recurso inexistente.

Os três campos são `avisa_roteiro`, `avisa_viagem` e `avisa_novidades`. No cadastro, o omitido fica com o padrão da coluna: roteiro e viagem ligados, novidades desligadas. A alteração é parcial: campo ausente fica de fora de `campos_informados` e nulo é recusado. `NotificacaoServico.atualizar` grava só o que foi enviado. `data_atualizacao` avança na alteração. Não há campo de leitura, categoria, prioridade nem canal.

Quem pede informa o próprio id e o id da conta. Se diferem, a operação não lê a linha da outra conta. A exclusão apaga só essa linha. A conta permanece. Apagar a conta apaga a linha pelo `ON DELETE CASCADE`.

Esta camada não envia e-mail, não envia aviso para o aparelho e não cria a linha ao gravar viagem ou roteiro.

## Serviço de configurações da conta

`ConfiguracaoServico` está em `app/servicos/configuracao.py`. O contrato está em `app/esquemas/configuracao.py`. O repositório está em `app/repositorios/configuracao.py`. A classe de ambiente em `app/configuracao.py` continua sendo outra coisa. Preferência de viagem continua em `PreferenciaServico`. O serviço recebe `idioma` e `aparencia_da_tela` como argumentos e devolve `ConfiguracaoSaida`. A rota converte o rótulo para o código antes dessa chamada.

Cada conta tem zero ou uma linha. A chave é `id_do_usuario`, a mesma da conta: buscar pelo identificador e buscar pela conta são a mesma operação. Não há página nem filtro. O cadastro da conta não cria a linha. O cadastro desta linha exige a própria conta e recusa a segunda. Busca sem linha devolve ausência. Atualização e exclusão de linha ausente respondem como recurso inexistente.

`idioma` só aceita `pt-BR`. `aparencia_da_tela` só aceita `claro`, `escuro` e `sistema`. No cadastro, o omitido fica com o padrão da coluna: `pt-BR` e `sistema`. A alteração exige os dois e substitui o conjunto. Código fora dessa lista levanta `ValueError` antes do `flush`. `data_atualizacao` avança na alteração. Não há outro campo.

Quem pede informa o próprio id e o id da conta. Se diferem, a operação não lê a linha da outra conta. A exclusão apaga só essa linha. A conta permanece. Apagar a conta apaga a linha pelo `ON DELETE CASCADE`.
