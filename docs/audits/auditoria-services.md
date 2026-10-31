# Auditoria da camada de serviços

Data: 30 de outubro de 2026. Esta auditoria só leu o código, a documentação e o resultado dos testes. Nenhum model, repositório, serviço, esquema, endpoint ou registro do banco foi alterado.

Os nomes do código são `UsuarioServico`, `PreferenciaServico`, `ViagemServico`, `DestinoServico`, `PropostaServico`, `DiaRoteiroServico`, `ParadaServico`, `LugarServico`, `TrajetoServico`, `ConversaServico`, `MensagemServico`, `GeracaoServico`, `ChamadaIAServico`, `AvisoRoteiroServico`, `NotificacaoServico` e `ConfiguracaoServico`.

## 1. Resumo executivo

A camada está coerente com o desenho já escrito em `docs/architecture/servicos.md`. Há 16 models, 16 repositórios e 16 serviços de domínio, um para cada tabela de `db/esquema.sql`. A sessão é a mesma do pedido. O repositório só faz `flush`. A gravação confirma a transação uma vez, com `Servico.concluir`. Leitura não confirma. Erro de integridade sobe e o fechamento da sessão desfaz o pendente. Nenhum serviço chama outro serviço, então não há `commit` no meio do fluxo nem ciclo entre eles.

Não encontrei operação de conta, viagem, proposta, dia, parada, trajeto, conversa, mensagem, geração, chamada, aviso, preferência, notificação ou configuração que devolva a linha de outra conta. O lugar é catálogo compartilhado, como a regra RN-03. A saída da conta não inclui senha nem hash.

Não há defeito crítico que impeça manter esta camada como base interna. Ela ainda não está pronta para um endpoint público: não há autenticação prendendo `id_do_solicitante`, e `ConfiguracaoServico` devolve a entidade do ORM em vez de um contrato. Várias regras de publicação do roteiro continuam fora destes serviços, por decisão já escrita na arquitetura. Isso não é regressão. Também não autoriza tratar `definir_atual` como publicação validada.

## 2. Situação de cada serviço

| Serviço | Posse | Transação | Contrato | Leitura da auditoria |
| --- | --- | --- | --- | --- |
| `UsuarioServico` | A própria conta. O cadastro não tem solicitante | `concluir` em cadastro, atualização e exclusão | `app/esquemas/usuario.py`, sem hash | A senha vira `scrypt` antes do repositório. Não há listagem nem conferência de senha |
| `PreferenciaServico` | A própria conta. Segunda linha é `Conflito` | Igual ao padrão | Códigos do `CHECK` e rótulos do dicionário | Não nasce com a conta. Ausência de linha devolve `None` |
| `ViagemServico` | `buscar_do_usuario` e `pertence_ao_usuario` | Igual ao padrão | Faixa e moeda `BRL` | Não cria destino, proposta, conversa nem geração. Lugar de partida não é conferido antes do `flush` |
| `DestinoServico` | Viagem da conta | Um `concluir` também na exclusão que renumera | Nome inteiro, lugar opcional | Ordem começa em 1 e a exclusão fecha buraco. `reordenar` exige a lista completa |
| `PropostaServico` | Viagem da conta | A troca da atual desmarca a anterior e confirma uma vez | Status do `CHECK` | Cadastro nasce com `atual` falso. `definir_atual` só aceita status visível |
| `DiaRoteiroServico` | Proposta da viagem da conta | Igual ao padrão | Data precisa ser `data_inicio + numero - 1` | Não renumera e não exige a sequência completa |
| `ParadaServico` | Dia dessa cadeia | Igual ao padrão | Ordem, nome, cidade, país e horário do `CHECK` | Lugar opcional precisa existir. Não renumera. Sobreposição de horário fica de fora |
| `LugarServico` | Não tem dono | Igual ao padrão | Tipo de busca, coordenadas juntas e intervalo do `CHECK` | Catálogo compartilhado. Exclusão ainda referenciada fica com o `RESTRICT` |
| `TrajetoServico` | Dia da cadeia, pontas nesse dia | Igual ao padrão | Distância e tempo não negativos | A chegada precisa ser a ordem seguinte. Segunda ponta é `Conflito` |
| `ConversaServico` | Viagem da conta. Segunda conversa é `Conflito` | Igual ao padrão | Só saída | Não cria mensagem |
| `MensagemServico` | Conversa da viagem da conta | Mensagem e data da conversa na mesma transação | `usuario` ou `assistente` | A ordem é calculada. Informar geração grava `geracoes.id_mensagem` |
| `GeracaoServico` | Viagem da conta | Igual ao padrão | Origem e status do `CHECK` | Nasce `pendente`. Proposta repetida é `Conflito`. `concluida` pode ficar sem proposta |
| `ChamadaIAServico` | Geração da viagem da conta | Igual ao padrão | Motivo, resultado, contagens e custo | Não chama provedor. Ordem repetida sobe como integridade |
| `AvisoRoteiroServico` | Proposta da viagem da conta | Igual ao padrão | Conferência, decisão e problema curto | Chamada e parada, quando vêm, precisam ser dessa viagem e dessa proposta. Não muda o status da proposta |
| `NotificacaoServico` | A própria conta. Segunda linha é `Conflito` | Igual ao padrão | Três booleanos | Não nasce com a conta. Não há leitura, categoria nem envio |
| `ConfiguracaoServico` | A própria conta. Segunda linha é `Conflito` | Igual ao padrão | Não há schema. Os códigos são conferidos no serviço | Devolve a entidade `Configuracao`. Código inválido é `ValueError` |

## 3. Integração entre camadas

`app/persistencia.py` registra as 16 tabelas e não cria o esquema. `obter_sessao` abre uma `AsyncSession` por pedido e a fecha no fim. A fábrica usa `expire_on_commit=False`. `dependencia_do_servico` monta o serviço com essa sessão. Nenhum endpoint de negócio a usa: `app/main.py` continua só com `GET /health`.

Dentro do serviço, `na_sessao` instancia repositório com a sessão recebida. Os 16 repositórios documentam que não chamam `commit` nem `rollback`. A busca no código confirma que o único `commit` da camada é `Servico.concluir`.

Os serviços não se chamam. A posse é repetida em cada um, por repositório: viagem do usuário, proposta da viagem, dia da proposta, parada do dia, geração da viagem, conversa da viagem. Isso evita um segundo `concluir` e não cria ciclo. O custo é a cadeia copiada. Ela está alinhada entre os serviços que a usam.

`app/erros.py` traduz `RecursoNaoEncontrado` para 404, `Conflito` para 409 e `IntegrityError` para 409, sem SQL e sem o valor recebido. `UsuarioSaida` não tem campo de senha. Os outros contratos de saída também não carregam `senha_protegida`.

Falta o contrato de configuração. Os outros 15 domínios têm schema em `app/esquemas/`.

## 4. Auditoria de segurança

O isolamento depende de o chamador passar o id verdadeiro em `id_do_solicitante`. O serviço não lê token, sessão nem usuário autenticado. Enquanto não houver endpoint, isso não abre a API. Um endpoint futuro que aceite esse id no corpo, em vez da autenticação, atravessa a posse.

Conferido no código:

- Viagem de outra conta não é lida por `ViagemServico.buscar`, `listar`, `atualizar` nem `excluir`.
- Proposta, dia, parada e trajeto recusam a cadeia quebrada com `RecursoNaoEncontrado` antes de devolver a linha. `pertence` devolve `False` sem ler o filho da outra conta.
- Conversa e mensagem exigem a viagem da conta e a conversa dessa viagem.
- Geração, chamada e aviso exigem a mesma cadeia. Chamada de outra viagem e parada de outra proposta não entram no aviso.
- Preferência, notificação e configuração recusam id diferente antes de ler a linha. A segunda linha da mesma conta é `Conflito`.
- Identificador inexistente e recurso de outra conta recebem a mesma resposta, 404 ou `False`. A resposta não revela que o recurso existe na outra conta.
- `UsuarioServico` grava só o hash. `_saida` não copia `senha_protegida`. `buscar_por_email` devolve 404 quando o e-mail é de outra conta, sem devolver a linha.

`LugarServico` não recebe solicitante. Consulta, alteração e exclusão alcançam qualquer linha do catálogo. Isso segue RN-03: lugar não tem dono. A alteração muda o nome e as coordenadas vistos pelas viagens que apontam para ele. A exclusão de lugar ainda usado falha no `RESTRICT` e não confirma a transação. O endpoint futuro não pode tratar esse serviço como operação privada de uma conta sem uma decisão nova de autorização.

Não há login nem conferência da senha. A coluna aceita o hash. O contrato de cadastro aceita senha de um caractere. O mínimo de oito continua sendo regra de tela, como RF-U07, e ainda não está neste serviço.

## 5. Auditoria de integridade

Models, repositórios e serviços usam as 16 tabelas do esquema. Não há tabela, coluna nem código de `CHECK` inventado na camada de serviço. Os códigos conferidos nos schemas coincidem com o esquema: estilo, acomodação, faixa, status da proposta, horário da visita, tipo de busca, origem e status da geração, motivo e resultado da chamada, conferência e decisão do aviso, quem escreveu a mensagem, idioma e aparência.

Chaves e exclusão:

- Conta para preferência, notificação, configuração e viagem: o serviço apaga a linha pedida e deixa o `CASCADE` com o banco.
- Viagem para destino, proposta, conversa e geração: o mesmo.
- Lugar apontado por viagem, destino ou parada: o serviço não imita o `RESTRICT`; o `flush` deixa o erro subir.
- Geração para mensagem e para proposta: o serviço não apaga a fala nem a proposta. O banco usa `SET NULL` quando a fala ou a proposta sai.
- Chamada para aviso: `SET NULL` fica com o banco. Parada para aviso: `CASCADE` fica com o banco.
- Unicidade de e-mail, proposta atual, ordem, número, `id_google`, conversa por viagem e proposta por geração: o serviço antecipa o caso comum com `Conflito`. A corrida entre duas transações continua com o índice e vira 409.

Regras de aplicação que esta camada cumpre: ordem de destino sem buraco, data do dia coerente com a proposta, trajeto só entre ordens seguidas do mesmo dia, uma conversa por viagem, uma linha de preferência, notificação e configuração por conta, e proposta atual só com status visível.

Regras de aplicação que continuam de fora, como a própria arquitetura descreve:

- RN-07 e RN-15: `definir_atual` não exige destino nem a sequência de dias de 1 até a duração.
- RN-14: `listar`, `buscar` e `detalhar` devolvem também `rascunho` e `bloqueado` ao dono. A regra diz que `bloqueado` não aparece para a pessoa na lista e no detalhe.
- RN-19 e RN-20: sobreposição e fim anterior ao início continuam aceitos. A travessia da meia-noite segue pendente.
- RN-21, RN-25, RN-29, RN-30 e RN-35: publicação com aviso, lugar reconhecido e conferência do assistente não são decididas aqui.
- RN-36: status `concluida` pode ser gravado sem `id_proposta_gerada`. A arquitetura registra essa escolha.

`ViagemServico` grava `id_lugar_partida` sem consultar `LugarRepository`. Lugar ausente fura a chave estrangeira e responde 409. `DestinoServico` e `ParadaServico`, no mesmo tipo de vínculo opcional, respondem 404.

`MensagemServico.cadastrar` substitui `geracoes.id_mensagem` quando o id da geração vem no pedido, mesmo que a tentativa já apontasse para outra fala. A fala anterior permanece. Não há `Conflito`.

## 6. Resultado dos testes

Comando: `.venv/bin/python -m pytest -q`, com o PostgreSQL local disponível para os testes de integração. O banco de desenvolvimento `viagen` não foi alvo de limpeza nem de escrita desta auditoria. Os testes de integração de serviço usam o banco isolado `viagen_auditoria` e desfazem as linhas que criam.

Resultado da suíte inteira: **503 passed**, 1 warning. O warning é o já existente de Starlette sobre `httpx` em `fastapi/testclient.py`. Nenhum teste da suíte falhou.

Cada um dos 16 serviços tem teste unitário com repositório simulado e um teste de integração. Também há `tests/test_servico.py` para a sessão compartilhada e a transação da classe base.

`tests/test_geracao_servico.py`, executado sozinho, teve **6 failed** e 1 passed. A causa não é regra de negócio. Construir `Viagem` configura o mapper, e o relacionamento com `Usuario` não está registrado porque o módulo não chama `registrar_modelos()`. Na suíte completa outro teste importa os models antes, e o mesmo arquivo passa. Os módulos mais recentes (`chamada_ia`, `aviso_roteiro`, `notificacao`, `configuracao`) já chamam `registrar_modelos()`. Os unitários anteriores, não.

Não há teste de endpoint de negócio, porque essa rota não existe. Não há teste de autenticação. Não há schema de configuração para testar.

## 7. Problemas por prioridade

### Críticos

Nenhum. Não há caminho, nos serviços que recebem `id_do_solicitante`, que devolva viagem, proposta, dia, parada, trajeto, conversa, mensagem, geração, chamada, aviso, preferência, notificação ou configuração de outra conta. A suíte completa passa.

### Importantes

1. **`ConfiguracaoServico` devolve a entidade e valida com `ValueError`.** Arquivos: `app/servicos/configuracao.py` e `app/erros.py`. Os outros serviços devolvem um contrato sem relacionamento. Este devolve `Configuracao`, cujo relacionamento `usuario` chega a `Usuario.senha_protegida`. Nada serializa isso hoje, porque não há endpoint. Código fora de `pt-BR`, `claro`, `escuro` e `sistema` levanta `ValueError`. O tratador genérico responde 500, não 422. Correção, quando um contrato for autorizado: devolver só os campos da linha e recusar o código inválido no schema.

2. **Paginação inválida também vira 500.** Arquivos: repositórios com `ValueError("paginação fora do limite")` e `app/erros.py`. O limite de 1 a 100 está no repositório, não num schema. Um endpoint que repassar `limite` do pedido cai no tratador genérico. Correção: validar o limite no contrato do endpoint, antes do serviço.

3. **Lugar de partida ausente responde conflito, não ausência.** Arquivo: `app/servicos/viagem.py`. `id_lugar_partida` é gravado direto. A chave estrangeira recusa o id inexistente e a API responde 409. Destino e parada consultam `LugarRepository.existe` e respondem 404. Correção: usar a mesma conferência antes do `flush`, sem criar lugar.

4. **Uma fala nova pode trocar o vínculo da geração.** Arquivo: `app/servicos/mensagem.py`, em `cadastrar`. Se `id_da_geracao` vem preenchido, `id_mensagem` é substituído mesmo quando já havia outra fala. A fala antiga fica sem a tentativa. Correção: responder `Conflito` quando a geração já aponta para outra mensagem, salvo uma operação explícita de troca.

5. **`bloqueado` continua visível para o dono.** Arquivos: `app/servicos/proposta.py` e RN-14 em `docs/database/business-rules.md`. `listar`, `buscar` e `detalhar` devolvem o histórico, inclusive `bloqueado`. A regra diz que a pessoa não vê esse status na lista e no detalhe. A arquitetura, por outro lado, descreve a listagem como histórico. Correção: decidir qual dos dois textos vale antes do endpoint e, se RN-14 prevalecer, filtrar no serviço.

6. **`UsuarioRepository.listar` não tem teto e devolve a linha inteira.** Arquivo: `app/repositorios/usuario.py`. O método não limita a página entre 1 e 100, ao contrário dos outros `listar`, e a entidade inclui `senha_protegida`. Nenhum serviço o chama. `UsuarioServico` não oferece listagem. Correção: não expor esse método. Se um dia existir lista administrativa, ela precisa de teto e de um contrato sem hash.

7. **Publicar ainda não valida o roteiro.** Arquivos: `app/servicos/proposta.py`, `dia_roteiro.py`, `parada.py` e `geracao.py`. `definir_atual` só olha o status. Não exige destino, dias de 1 até a duração, horários sem sobreposição nem proposta na geração `concluida`. A arquitetura deixa isso de fora. Correção: manter fora até a etapa de validação descrita em `docs/ai/05-geracao-e-validacao-de-roteiros.md`. Não tratar a versão atual como roteiro conferido.

### Melhorias

1. **Testes unitários antigos falham sozinhos.** Arquivo confirmado: `tests/test_geracao_servico.py` (6 failed isolado, passa na suíte). A correção é chamar `registrar_modelos()` na importação, como os testes novos já fazem. Isso não muda produção.

2. **A cadeia de posse está copiada.** Vários serviços repetem viagem, proposta e dia. O desenho evita serviço aninhado com `concluir`. Um helper só valeria a pena se a cadeia passar a divergir. Não há divergência agora.

3. **E-mail e senha curtos passam no contrato.** Arquivo: `app/esquemas/usuario.py`. Os dois campos exigem só um caractere. Formato de e-mail e o mínimo de oito caracteres da tela continuam fora. A correção cabe na etapa de autenticação, não numa mudança silenciosa deste contrato.

4. **Excluir mensagem não avança a data da conversa.** Arquivo: `app/servicos/mensagem.py`. Cadastro e alteração avançam `data_atualizacao`. A exclusão não avança. Se a data significa a última fala existente, a exclusão deveria atualizá-la na mesma transação.

5. **`buscar_por_email` lê a linha antes de comparar o id.** Arquivo: `app/servicos/usuario.py`. A resposta para e-mail alheio é 404 e não devolve o cadastro. A leitura interna é desnecessária para esse resultado. Dá para recusar depois de obter só o id.

## 8. Recomendações

Não corrigir nada desta lista sem uma etapa autorizada. A ordem sugerida, quando a correção for aprovada:

1. Antes de qualquer endpoint, prender `id_do_solicitante` na autenticação. Não aceitar esse id no corpo.
2. Quando o contrato de configuração for autorizado, alinhar `ConfiguracaoServico` aos outros serviços e tirar o `ValueError` do caminho que vira 500.
3. Conferir `id_lugar_partida` como destino e parada já conferem `id_lugar`.
4. Impedir a troca silenciosa de `geracoes.id_mensagem`.
5. Resolver o texto de RN-14 contra o histórico de propostas antes de montar a lista do produto.
6. Deixar as regras de publicação para a etapa de validação do roteiro.
7. Chamar `registrar_modelos()` nos testes unitários que constroem entidade mapeada.

## 9. Parecer

A camada de serviços pode seguir como base interna. O isolamento por conta, a transação única e o encaixe com o esquema estão consistentes, e a suíte de 503 testes passa.

Ela não está pronta para endpoint, autenticação nem para ser o validador final do roteiro. Esses três limites já estavam fora das etapas anteriores. Nenhum problema desta auditoria pede mudança de model, de repositório, de esquema ou de frontend antes de uma aprovação específica.
