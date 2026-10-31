# Auditoria da camada de serviços

Data: 30 de outubro de 2026. A leitura original não alterou código. A correção autorizada na etapa 59 está na seção 10.

Os nomes do código são `UsuarioServico`, `PreferenciaServico`, `ViagemServico`, `DestinoServico`, `PropostaServico`, `DiaRoteiroServico`, `ParadaServico`, `LugarServico`, `TrajetoServico`, `ConversaServico`, `MensagemServico`, `GeracaoServico`, `ChamadaIAServico`, `AvisoRoteiroServico`, `NotificacaoServico` e `ConfiguracaoServico`.

## 1. Resumo executivo

A camada está coerente com o desenho já escrito em `docs/architecture/servicos.md`. Há 16 models, 16 repositórios e 16 serviços de domínio, um para cada tabela de `db/esquema.sql`. A sessão é a mesma do pedido. O repositório só faz `flush`. A gravação confirma a transação uma vez, com `Servico.concluir`. Leitura não confirma. Erro de integridade sobe e o fechamento da sessão desfaz o pendente. Nenhum serviço chama outro serviço, então não há `commit` no meio do fluxo nem ciclo entre eles.

Não encontrei operação de conta, viagem, proposta, dia, parada, trajeto, conversa, mensagem, geração, chamada, aviso, preferência, notificação ou configuração que devolva a linha de outra conta. O lugar é catálogo compartilhado, como a regra RN-03. A saída da conta não inclui senha nem hash.

Não há defeito crítico que impeça manter esta camada como base interna. Ela ainda não está pronta para um endpoint público: não há autenticação prendendo `id_do_solicitante`, e `ConfiguracaoServico` devolve a entidade do ORM em vez de um contrato. Várias regras de publicação do roteiro continuam fora destes serviços, por decisão já escrita na arquitetura. Isso não é regressão. Também não autoriza tratar `definir_atual` como publicação validada.

## 2. Situação de cada serviço

| Serviço | Posse | Transação | Contrato | Leitura da auditoria |
| --- | --- | --- | --- | --- |
| `UsuarioServico` | A própria conta. O cadastro não tem solicitante | `concluir` em cadastro, atualização e exclusão | `app/esquemas/usuario.py`, sem hash | A senha vira `scrypt` antes do repositório. A busca por e-mail lê a linha só se o id for o de quem pede. Não há listagem nem conferência de senha |
| `PreferenciaServico` | A própria conta. Segunda linha é `Conflito` | Igual ao padrão | Códigos do `CHECK` e rótulos do dicionário | Não nasce com a conta. Ausência de linha devolve `None` |
| `ViagemServico` | `buscar_do_usuario` e `pertence_ao_usuario` | Igual ao padrão | Faixa e moeda `BRL` | Não cria destino, proposta, conversa nem geração. Lugar de partida ausente responde 404 antes do `flush` |
| `DestinoServico` | Viagem da conta | Um `concluir` também na exclusão que renumera | Nome inteiro, lugar opcional | Ordem começa em 1 e a exclusão fecha buraco. `reordenar` exige a lista completa |
| `PropostaServico` | Viagem da conta | A troca da atual desmarca a anterior e confirma uma vez | Status do `CHECK` | Cadastro nasce com `atual` falso. `definir_atual` só aceita status visível |
| `DiaRoteiroServico` | Proposta da viagem da conta | Igual ao padrão | Data precisa ser `data_inicio + numero - 1` | Não renumera e não exige a sequência completa |
| `ParadaServico` | Dia dessa cadeia | Igual ao padrão | Ordem, nome, cidade, país e horário do `CHECK` | Lugar opcional precisa existir. Não renumera. Sobreposição de horário fica de fora |
| `LugarServico` | Não tem dono | Igual ao padrão | Tipo de busca, coordenadas juntas e intervalo do `CHECK` | Catálogo compartilhado. Exclusão ainda referenciada fica com o `RESTRICT` |
| `TrajetoServico` | Dia da cadeia, pontas nesse dia | Igual ao padrão | Distância e tempo não negativos | A chegada precisa ser a ordem seguinte. Segunda ponta é `Conflito` |
| `ConversaServico` | Viagem da conta. Segunda conversa é `Conflito` | Igual ao padrão | Só saída | Não cria mensagem |
| `MensagemServico` | Conversa da viagem da conta | Mensagem e data da conversa na mesma transação | `usuario` ou `assistente` | A ordem é calculada. Geração já ligada a uma fala responde `Conflito`. Exclusão também avança a data da conversa |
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
- `UsuarioServico` grava só o hash. `_saida` não copia `senha_protegida`. `buscar_por_email` consulta só o id. Se o e-mail é de outra conta, a resposta é 404 e a linha não é carregada.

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

`ViagemServico` consulta `LugarRepository.existe` antes de gravar `id_lugar_partida`. Lugar ausente responde 404, como destino e parada. O serviço não cria o lugar.

`MensagemServico.cadastrar` responde `Conflito` quando a geração já aponta para uma fala. A mensagem nova não é inserida. Cadastro, alteração e exclusão avançam `data_atualizacao` da conversa na mesma transação.

## 6. Resultado dos testes

Comando: `.venv/bin/python -m pytest -q`, com o PostgreSQL local disponível para os testes de integração. O banco de desenvolvimento `viagen` não foi alvo de limpeza nem de escrita desta auditoria. Os testes de integração de serviço usam o banco isolado `viagen_auditoria` e desfazem as linhas que criam.

Resultado da suíte inteira, depois da etapa 59: **504 passed**, 1 warning. O warning é o já existente de Starlette sobre `httpx` em `fastapi/testclient.py`. Nenhum teste da suíte falhou.

`tests/test_geracao_servico.py`, executado sozinho depois da correção, teve **7 passed**. Na auditoria, o mesmo arquivo sozinho tinha 6 failed porque não chamava `registrar_modelos()`.

Cada um dos 16 serviços tem teste unitário com repositório simulado e um teste de integração. Também há `tests/test_servico.py` para a sessão compartilhada e a transação da classe base.

Não há teste de endpoint de negócio, porque essa rota não existe. Não há teste de autenticação. Não há schema de configuração para testar.

## 7. Problemas por prioridade

A lista abaixo é a da auditoria. A situação depois da etapa 59 está em cada item e no registro da seção 10.

### Críticos

Nenhum. Não há caminho, nos serviços que recebem `id_do_solicitante`, que devolva viagem, proposta, dia, parada, trajeto, conversa, mensagem, geração, chamada, aviso, preferência, notificação ou configuração de outra conta.

### Importantes

1. **`ConfiguracaoServico` devolve a entidade e valida com `ValueError`.** Arquivos: `app/servicos/configuracao.py` e `app/erros.py`. Os outros serviços devolvem um contrato sem relacionamento. Este devolve `Configuracao`, cujo relacionamento `usuario` chega a `Usuario.senha_protegida`. Nada serializa isso hoje, porque não há endpoint. Código fora de `pt-BR`, `claro`, `escuro` e `sistema` levanta `ValueError`. O tratador genérico responde 500, não 422. **Pendente.** A correção pedida é um schema, e esta etapa não autoriza schema Pydantic.

2. **Paginação inválida também vira 500.** Arquivos: repositórios com `ValueError("paginação fora do limite")` e `app/erros.py`. O limite de 1 a 100 está no repositório, não num schema. Um endpoint que repassar `limite` do pedido cai no tratador genérico. **Pendente.** A correção pedida é o contrato do endpoint, e esta etapa não cria endpoint. `UsuarioRepository.listar` passou a usar o mesmo teto; o `ValueError` continua.

3. **Lugar de partida ausente responde conflito, não ausência.** Arquivo: `app/servicos/viagem.py`. **Corrigido.** `id_lugar_partida` preenchido passa por `LugarRepository.existe`. Lugar ausente responde 404 antes do `flush`. O serviço não cria o lugar.

4. **Uma fala nova pode trocar o vínculo da geração.** Arquivo: `app/servicos/mensagem.py`, em `cadastrar`. **Corrigido.** Se a geração já tem `id_mensagem`, a resposta é `Conflito` e a fala nova não é inserida. Não há operação de troca: isso seria funcionalidade nova.

5. **`bloqueado` continua visível para o dono.** Arquivos: `app/servicos/proposta.py` e RN-14 em `docs/database/business-rules.md`. `listar`, `buscar` e `detalhar` devolvem o histórico, inclusive `bloqueado`. A regra diz que a pessoa não vê esse status na lista e no detalhe. A arquitetura descreve a listagem como histórico. **Pendente.** Filtrar agora mudaria um comportamento documentado e escolheria um dos dois textos sem decisão.

6. **`UsuarioRepository.listar` não tem teto e devolve a linha inteira.** Arquivo: `app/repositorios/usuario.py`. **Parcial.** A página agora é de 1 a 100, como as outras listagens. O método continua devolvendo a entidade, inclusive `senha_protegida`, e nenhum serviço o chama. Um contrato sem hash espera lista administrativa autorizada. Esta etapa não cria esse contrato.

7. **Publicar ainda não valida o roteiro.** Arquivos: `app/servicos/proposta.py`, `dia_roteiro.py`, `parada.py` e `geracao.py`. `definir_atual` só olha o status. Não exige destino, dias de 1 até a duração, horários sem sobreposição nem proposta na geração `concluida`. **Pendente de propósito.** A arquitetura deixa isso para `docs/ai/05-geracao-e-validacao-de-roteiros.md`. Implementar agora seria funcionalidade nova.

### Melhorias

1. **Testes unitários antigos falham sozinhos.** **Corrigido.** Os testes unitários de serviço e `tests/test_usuario_repositorio.py` chamam `registrar_modelos()` na importação. `tests/test_geracao_servico.py` sozinho passa.

2. **A cadeia de posse está copiada.** **Mantida.** Não há divergência. Extrair um helper seria refatoração preventiva.

3. **E-mail e senha curtos passam no contrato.** Arquivo: `app/esquemas/usuario.py`. **Pendente.** O mínimo de oito caracteres e o formato do e-mail cabem na autenticação. Esta etapa não altera esse contrato.

4. **Excluir mensagem não avança a data da conversa.** Arquivo: `app/servicos/mensagem.py`. **Corrigido.** A exclusão avança `data_atualizacao` na mesma transação que apaga a fala.

5. **`buscar_por_email` lê a linha antes de comparar o id.** Arquivo: `app/servicos/usuario.py`. **Corrigido.** O serviço usa `UsuarioRepository.buscar_id_por_email`, que seleciona só o id. A linha inteira só é lida quando o id é o de quem pede. A atualização do e-mail usa a mesma consulta para o conflito.

## 8. Recomendações que continuam

1. Antes de qualquer endpoint, prender `id_do_solicitante` na autenticação. Não aceitar esse id no corpo.
2. Quando o contrato de configuração for autorizado, alinhar `ConfiguracaoServico` aos outros serviços e tirar o `ValueError` do caminho que vira 500.
3. Validar `limite` e `deslocamento` no contrato do endpoint.
4. Resolver o texto de RN-14 contra o histórico de propostas antes de montar a lista do produto.
5. Deixar as regras de publicação para a etapa de validação do roteiro.
6. Na autenticação, definir o mínimo da senha e o formato do e-mail.

## 9. Parecer

A camada de serviços continua apta como base interna. O isolamento por conta, a transação única e o encaixe com o esquema permanecem. A suíte tem **504 passed**.

Ela não está pronta para endpoint, autenticação nem para ser o validador final do roteiro. Esses limites continuam de fora. Nenhum model, esquema físico ou frontend foi alterado.

## 10. Correção da etapa 59

Data: 30 de outubro de 2026. A etapa corrigiu o que cabia no serviço e no repositório já usado por ele. Não criou schema, endpoint, autenticação nem regra de publicação.

### Corrigidos

| Problema | Justificativa | Onde |
| --- | --- | --- |
| Lugar de partida ausente virava 409 | O mesmo vínculo opcional em destino e parada já responde 404. A conferência usa `LugarRepository.existe` e não cria lugar | `app/servicos/viagem.py` |
| Fala nova substituía `geracoes.id_mensagem` | A coluna guarda uma fala. Segunda ligação responde `Conflito` antes do `flush` da mensagem | `app/servicos/mensagem.py` |
| Exclusão de fala não avançava a conversa | Cadastro e alteração já avançam `data_atualizacao`. A exclusão faz o mesmo na mesma transação | `app/servicos/mensagem.py` |
| Busca por e-mail carregava a conta alheia | `buscar_id_por_email` seleciona só `usuarios.id`. A linha, com o hash, só entra se o id é o de quem pede | `app/repositorios/usuario.py`, `app/servicos/usuario.py` |
| `UsuarioRepository.listar` não tinha teto | As outras listagens recusam página fora de 1 a 100. O serviço da conta continua sem chamar esse método | `app/repositorios/usuario.py` |
| Teste unitário isolado quebrava o mapper | `registrar_modelos()` registra `Usuario` antes de construir `Viagem` | testes unitários de serviço e `tests/test_usuario_repositorio.py` |

O repositório de usuário foi alterado porque a consulta só do id e o teto da página não existiam. Não houve coluna, tabela nem model novo.

### Arquivos modificados

- `app/servicos/viagem.py`
- `app/servicos/mensagem.py`
- `app/servicos/usuario.py`
- `app/repositorios/usuario.py`
- `tests/test_viagem_servico.py`
- `tests/test_viagem_servico_integracao.py`
- `tests/test_mensagem_servico.py`
- `tests/test_mensagem_servico_integracao.py`
- `tests/test_usuario_servico.py`
- `tests/test_usuario_repositorio.py`
- testes unitários de serviço que passaram a chamar `registrar_modelos()`
- `docs/architecture/servicos.md`
- `docs/persistencia.md`
- `docs/audits/auditoria-services.md`

### Testes

- Relacionados: `tests/test_viagem_servico.py`, `tests/test_viagem_servico_integracao.py`, `tests/test_mensagem_servico.py`, `tests/test_mensagem_servico_integracao.py`, `tests/test_usuario_servico.py`, `tests/test_usuario_servico_integracao.py`, `tests/test_usuario_repositorio.py` e `tests/test_geracao_servico.py`. Passaram.
- `tests/test_geracao_servico.py` sozinho: 7 passed.
- Suíte completa: `.venv/bin/python -m pytest -q` → **504 passed**, 1 warning antigo de Starlette/`httpx`.
- O banco `viagen` não foi limpo nem usado para gravar. A integração continua no `viagen_auditoria`.

### Pendentes e o motivo

| Problema | Motivo de não corrigir agora |
| --- | --- |
| `ConfiguracaoServico` devolve a entidade e usa `ValueError` | O relatório pede um contrato. Esta etapa proíbe schema Pydantic |
| `ValueError` de paginação vira 500 num endpoint | A correção é o contrato do endpoint. Não há endpoint |
| `bloqueado` visível no histórico da proposta | RN-14 e a arquitetura divergem. Filtrar mudaria o comportamento documentado |
| `UsuarioRepository.listar` ainda devolve o hash | O teto foi aplicado. Esconder o hash exige contrato de lista administrativa, que não existe e não foi autorizado |
| Publicação do roteiro | A arquitetura manda manter fora até a validação do roteiro |
| Cadeia de posse copiada | Não há divergência. Helper seria refatoração preventiva |
| E-mail e senha de um caractere | Mudaria o contrato da conta. Cabe na autenticação |
