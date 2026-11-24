# Camada de endpoints

A composição está em `app/rotas/`. `criar_aplicacao`, em `app/main.py`, chama `incluir_rotas`. Cada módulo registra as próprias rotas. O arquivo principal não declara operação.

As operações publicadas são `GET /health`, `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login`, `GET /auth/me`, `POST /auth/logout`, `POST /auth/senha`, a própria conta em `/usuarios/{identificador}` (inclusive `DELETE`), o planejamento em `/viagens` (viagem, destino, proposta, dia, parada e trajeto), o catálogo de lugares em `/lugares` (só leitura de um lugar, pesquisa e seleção; nenhuma rota cadastra, lista ou apaga o catálogo), a pesquisa de países, cidades e pontos turísticos em `/paises/pesquisa`, `/cidades/pesquisa` e `/pontos-turisticos/pesquisa`, e o assistente em `/viagens` (conversa, mensagem, geração, chamada à IA e aviso de roteiro; mensagem, geração, chamada e aviso são só de leitura, quem grava é o servidor). A saúde não abre sessão e não consulta o banco. O cadastro da conta está em `conta.py` e chama `UsuarioServico.cadastrar`. O login está no mesmo módulo e chama `UsuarioServico.autenticar`. A leitura da conta autenticada, os dados da própria conta, o planejamento, o catálogo, a pesquisa de países, cidades e pontos turísticos e o assistente chamam `obter_usuario_atual`.

Não há prefixo `/v1`. As rotas existentes não usam versão.

## Onde cada rota fica

Um módulo por domínio, não um arquivo vazio por entidade. Entidades do mesmo fluxo compartilham o roteador. Se um módulo crescer, ele passa a incluir o roteador da entidade, sem mudar `incluir_rotas`.

| Módulo | Tag | O que reúne | Situação |
| --- | --- | --- | --- |
| `saude.py` | — | `GET /health` | publicada |
| `conta.py` | Conta | usuário, preferência, notificação e configuração da conta | cadastro, login, `GET /auth/me`, `POST /auth/logout`, `POST /auth/senha` e a própria conta em `/usuarios/{identificador}` |
| `viagem.py` | Viagem | viagem, destino, proposta, dia, parada e trajeto | publicadas; o trajeto fica no dia da proposta |
| `lugar.py` | Lugar | catálogo e pesquisa de lugares | `POST /lugares/pesquisa`, `POST /lugares/selecao`, `GET /lugares/{identificador}`; exigem token. Não há `POST`, `GET` de lista nem `DELETE` em `/lugares` |
| `localidade.py` | Localidade | países, cidades e pontos turísticos do autocomplete | `POST /paises/pesquisa`, `POST /cidades/pesquisa` e `POST /pontos-turisticos/pesquisa`; exigem token |
| `assistente.py` | Assistente | conversa, mensagem, geração, chamada à IA e aviso de roteiro | publicadas; o aviso fica na proposta |

O trajeto liga paradas, então fica com a viagem. O lugar é o catálogo compartilhado e não tem dono. O aviso é resultado da validação do assistente, então fica com o assistente, mesmo apontando para proposta e parada.

O prefixo de URL de cada recurso entra na primeira rota autorizada desse recurso. Enquanto o módulo não tem rota, ele não publica caminho.

## Dependências

| Peça | Onde | O que faz |
| --- | --- | --- |
| Sessão | `obter_sessao`, em `app/persistencia.py` | Abre uma `AsyncSession` por pedido e a fecha no fim, também quando o pedido falha. Não grava sozinha |
| Serviço | `dependencia_do_servico`, em `app/servicos/base.py` | Monta o serviço com essa sessão |
| Página | `paginacao`, em `app/rotas/dependencias.py` | Lê `limite` e `deslocamento` da query |
| Claims do token | `_obter_dados_do_token` (privada), em `app/autenticacao.py` | Lê o Bearer e valida os claims. Não consulta o banco nem confere `ver`; por isso nenhuma rota a usa: só `obter_usuario_atual` (teste `test_nenhuma_rota_autentica_sem_conferir_a_versao`) |
| Conta autenticada | `obter_usuario_atual`, o mesmo objeto que `get_usuario_atual` | Valida o token (assinatura, prazo, `iss`, `aud`, `ver`, `jti`), lê a conta uma vez, confere `ver` com `usuarios.versao_do_token` (diferente: 401) e devolve `UsuarioSaida`. `GET /auth/me` e os dados da própria conta a declaram |

Duas dependências de serviço no mesmo pedido recebem a mesma sessão: o FastAPI reutiliza `obter_sessao`. O teste substitui essa dependência sem abrir o banco. O roteador não cria `sessionmaker`, não instancia repositório e não chama `commit`. Quem grava é o serviço, com `concluir`.

`paginacao` devolve `Pagina`. O padrão da query é 20 linhas e deslocamento 0. O intervalo continua 1 a 100 e deslocamento a partir de 0, o mesmo de `LimiteDePagina` e `Deslocamento`. Fora dele, a resposta é `422`.

Fora `GET /health`, `POST /usuarios`, `POST /auth/registrar` e `POST /auth/login`, toda operação publicada declara `obter_usuario_atual`. Essa dependência lê os claims (`_obter_dados_do_token`) e, só com o token aceito, `UsuarioServico.buscar_autenticado`. `id_do_solicitante` não entra no corpo, na query nem no caminho. O UUID do caminho é o alvo. Quem pede é o id do token. O catálogo não recebe esse id: o lugar não tem dono. Conta alheia ou elo quebrado na cadeia responde `404` com `nao_encontrado`, o mesmo corpo de recurso inexistente. Token ausente, inválido ou expirado responde `401` com `WWW-Authenticate: Bearer`.

Rotas que custam dinheiro (assistente, geração de roteiro, pesquisas e cálculos que usam o Google) e o login e o cadastro respondem `429` `limite_excedido` com `Retry-After` quando passam do limite (ver [../limites.md](../limites.md)). Corpo acima de 64 KiB responde `413` `corpo_grande`. `GET /viagens/{id}/confirmacoes` e `GET /usuarios/{id}/notificacoes` aceitam `limite` (1 a 100, padrão 20) e `deslocamento`. A resposta do turno do assistente e da geração de roteiro traz em `chamada` só `id`, `resultado` e `codigo_erro`. A varredura das rotas publicadas está em `tests/test_auditoria_autorizacao.py`, que também confere que as escritas internas removidas (AUD-01 e AUD-16) não aparecem no OpenAPI. O isolamento por dois usuários está em `tests/test_rotas_conta.py`, `tests/test_rotas_planejamento.py`, `tests/test_rotas_lugar.py`, `tests/test_rotas_trajeto.py`, `tests/test_rotas_assistente.py` e `tests/test_rotas_aviso.py`. Token ausente, inválido ou expirado também é coberto nessa varredura e em `tests/test_rotas_login.py` e `tests/test_rotas_me.py`.

## O que o roteador faz

O roteador é a borda HTTP. Ele declara o schema de entrada, o schema de saída, o método e o código de sucesso. Em seguida chama um método do serviço e devolve o objeto. Não valida de novo o que o schema já validou, não consulta tabela e não decide posse, conflito nem publicação de roteiro.

Formato da leitura publicada em `app/rotas/lugar.py`:

```python
@roteador.get("/lugares/{identificador}", response_model=LugarSaida)
async def buscar_lugar(
    identificador: Identificador,
    usuario: UsuarioSaida = Depends(obter_usuario_atual),
    servico: LugarServico = Depends(obter_servico_de_lugar),
) -> LugarSaida:
    del usuario
    return await servico.buscar(identificador)
```

O token autentica a leitura e não filtra o catálogo. Nenhuma rota cadastra, lista ou apaga lugares (AUD-01).

Identificador no caminho usa `Identificador`. Corpo de criação usa a classe `CadastroDe*`. Corpo de alteração usa `AtualizacaoDe*` e só os campos enviados: a leitura da omissão é `campos_informados`. Resposta usa `*Saida` em `response_model`. O serviço monta esse objeto. O roteador não lê o model.

## Método e código de sucesso

| Operação | Método | Código | Corpo |
| --- | --- | --- | --- |
| Leitura | `GET` | 200 | schema de saída |
| Criação | `POST` | 201 | schema de saída |
| Alteração parcial | `PATCH` | 200 | schema de saída |
| Exclusão | `DELETE` | 204 | vazio |
| Substituição de um conjunto | `PUT` | 200 | schema de saída |

A alteração de um recurso continua parcial, em `PATCH`. `PUT` aparece na reordenação dos destinos e na escolha da proposta atual. Lista usa `GET` e `paginacao` quando o serviço já lista.

## Erro

O corpo e os códigos continuam em [validacao-e-erros.md](../validacao-e-erros.md). O roteador não monta `JSONResponse` de erro. A exceção sobe para `registrar_tratadores`.

| Situação | HTTP | Código |
| --- | --- | --- |
| Corpo ou query fora do contrato | 422 | `dados_invalidos` |
| Rota ou registro ausente | 404 | `nao_encontrado` |
| Regra já gravada, como duplicidade | 409 | `conflito` |
| Banco indisponível | 503 | `dependencia_indisponivel` |
| Falha inesperada | 500 | `erro_interno` |
| Token ausente ou inválido | 401 | `nao_autenticado` |
| E-mail ou senha de login não conferem | 401 | `credenciais_invalidas` |

`GET /health` responde `200` com `{"status": "ok"}`. Com `VIAGEN_AMBIENTE=local` explícito, `/docs`, `/redoc` e `/openapi.json` ficam publicados. Sem a variável o padrão é `producao` (AUD-19) e eles respondem `404`.

## Conta

`POST /usuarios` e `POST /auth/registrar` abrem a conta. Os dois chamam `UsuarioServico.cadastrar`. O corpo é `CadastroDeUsuario`. O sucesso é `201` com `UsuarioSaida`. A senha entra só no pedido e precisa ter ao menos 8 caracteres. A resposta não traz token. Ela traz `id`, nome, e-mail, telefone, país, caminho da foto, aceite dos termos e as duas datas do banco. `senha` e `senha_protegida` ficam de fora do JSON.

`id`, `senha_protegida`, `data_criacao` e `data_atualizacao` também ficam de fora do corpo. Campo desconhecido responde `422` com o código `dados_invalidos`. O mesmo código cobre nome vazio, e-mail fora do formato, senha com menos de 8 caracteres, instante sem fuso e tipo incompatível. A mensagem não devolve o valor recebido.

E-mail já cadastrado sobe como `Conflito` no serviço e responde `409` com o código `conflito`. Se o `flush` ou o `concluir` esbarrar na unicidade, `IntegrityError` usa o mesmo `409`. Falha inesperada responde `500` com o código `erro_interno`. O roteador não monta esses corpos: a exceção segue para `registrar_tratadores`.

O roteador recebe `UsuarioServico` por `obter_servico_de_usuario`, que é `dependencia_do_servico(UsuarioServico)`. A sessão é a de `obter_sessao`. O teste substitui `obter_servico_de_usuario` e não abre o PostgreSQL.

`GET /usuarios/{identificador}` consulta a conta e `PATCH` no mesmo caminho altera o perfil. Os dois declaram `obter_usuario_atual` antes do serviço. O id de quem pede é `usuario.id`. O UUID do caminho é só o alvo, passado em seguida a `buscar` ou `atualizar`. Se os dois diferem, o serviço responde `404` com `nao_encontrado` e não lê a outra conta. `DELETE` no mesmo caminho exclui a conta com a senha atual no corpo, em cascata (Lote E; ver [sessao-e-conta.md](../sessao-e-conta.md)). `buscar_por_email` e a listagem continuam sem rota.

`AtualizacaoDeUsuario` é parcial. `UsuarioServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Nulo continua recusado em nome e e-mail. Senha, hash e id não entram no corpo: campo desconhecido responde `422`. A resposta é `UsuarioSaida`, sem senha e sem hash.

Não há listagem. `UsuarioServico` não oferece lista, e o repositório que lista devolve a linha com o hash.

`POST /auth/login` autentica a conta. O corpo é `CredenciaisDeAcesso`, com `email` e `senha`. O sucesso é `200` com `AcessoSaida`. O roteador chama `UsuarioServico.autenticar` e entrega a `Configuracao` já carregada no estado da aplicação. O serviço busca a linha com `UsuarioRepository.buscar_por_email`, confere a senha com `conferir_senha` e assina o token com `criar_token_de_acesso`.

A resposta traz `token_de_acesso`, `tipo_do_token` com o valor `Bearer`, `expira_em` em segundos e `usuario` no formato de `UsuarioSaida`. `senha` e `senha_protegida` ficam de fora. O token leva `sub` com o id da conta, `iat` e `exp`. Não leva e-mail nem senha. O prazo é `VIAGEN_JWT_MINUTOS`. O algoritmo é `HS256` e o segredo é `VIAGEN_JWT_SEGREDO`. O login não chama `concluir` e não grava o token.

E-mail fora do formato, senha com menos de 8 caracteres, campo ausente ou campo desconhecido responde `422` com `dados_invalidos`. A mensagem não devolve o valor recebido.

E-mail desconhecido e senha que não confere sobem como `CredenciaisInvalidas`. Os dois respondem `401` com o código `credenciais_invalidas` e a frase `Credenciais inválidas.` A frase não diz se o e-mail existe. Se o segredo não puder assinar, a falha ocorre antes da consulta e a resposta é `500`. Falha de banco na leitura responde `503`. Outra falha inesperada responde `500`. O roteador não monta esses corpos.

`GET /auth/me` devolve a conta do token. Não recebe identificador. O sucesso é `200` com `UsuarioSaida`. `senha` e `senha_protegida` ficam de fora. A dependência é `obter_usuario_atual`, também disponível como `get_usuario_atual`, em `app/autenticacao.py`. Qualquer roteador pode declará-la. A sessão continua a de `obter_sessao`, pela mesma `obter_servico_de_usuario` do cadastro e do login.

O cabeçalho precisa ser `Authorization: Bearer`, com o JWT do login. Ausência, esquema diferente, token vazio, assinatura inválida, prazo vencido, `sub` ausente ou `sub` que não é UUID respondem `401` com `nao_autenticado` e o cabeçalho `WWW-Authenticate: Bearer`. A frase é `Autenticação necessária.` Ela não descreve qual verificação falhou. Conta apagada depois da emissão do token usa o mesmo `401`. A consulta da conta só ocorre depois que `ler_id_do_usuario` aceita o token. Falha de banco nessa leitura responde `503`. As rotas de perfil, preferência, aviso e configuração usam a mesma dependência e o mesmo `401`.

## Preferências

As rotas estão em `app/rotas/dados_da_conta.py`, incluídas pelo roteador da conta. O caminho é `/usuarios/{identificador}/preferencias`. Cada operação declara `obter_usuario_atual`. O id de quem pede sai do token. O UUID do caminho é o alvo. Outra conta responde `404` e a linha dela não é lida.

Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. A chave é `id_do_usuario`; ela não entra em `CadastroDePreferencia` nem em `AtualizacaoDePreferencia`. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{identificador}/preferencias` | `201` e `PreferenciaSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `buscar` | `GET` no mesmo caminho | `200` e `PreferenciaSaida`, ou nulo | Conta ausente ou de outra pessoa: `404`. Conta do token sem linha: `200` com nulo |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `PreferenciaSaida` | Conta ou linha ausente, ou outra conta: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`estilo_de_viagem` e `tipo_de_acomodacao` aceitam o código do `CHECK` ou o rótulo do dicionário, como `economico` e `Econômico`. O valor gravado e devolvido é o código. Texto fora da lista responde `422` com `valor não permitido`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

`AtualizacaoDePreferencia` é parcial. `PreferenciaServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Nulo ou vazio apaga o texto, como o contrato já dizia. Token ausente ou inválido responde `401`.

## Notificação

As rotas estão em `app/rotas/dados_da_conta.py`. O caminho é `/usuarios/{identificador}/notificacoes`. Cada operação declara `obter_usuario_atual`. O id de quem pede sai do token. O UUID do caminho é o alvo. Outra conta responde `404` e a linha dela não é lida.

Não há `notificacao_id`. A chave é `id_do_usuario`, a mesma da conta. `GET /notificacoes/{notificacao_id}` e `PATCH /notificacoes/{notificacao_id}` não têm método correspondente. Não há campo de leitura nem operação de marcar como lida. A linha guarda os interruptores `avisa_roteiro`, `avisa_viagem` e `avisa_novidades`.

Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. A chave não entra em `CadastroDeNotificacao` nem em `AtualizacaoDeNotificacao`. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{identificador}/notificacoes` | `201` e `NotificacaoSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `listar` | `GET` no mesmo caminho | `200` e uma lista de `NotificacaoSaida` | Conta ausente ou de outra pessoa: `404`. Conta do token sem linha: lista vazia |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `NotificacaoSaida` | Conta ou linha ausente, ou outra conta: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`buscar` lê a mesma linha e não ganha outro caminho. Conta sem linha devolve ausência, não `RecursoNaoEncontrado`. A listagem devolve essa linha dentro de uma lista, ou uma lista vazia. Ela não pagina e não filtra. No cadastro, o interruptor omitido fica com o padrão da coluna: roteiro e viagem ligados, novidades desligadas. Nulo é recusado. A alteração grava só `campos_informados`: o interruptor ausente conserva o valor. A camada não envia e-mail, não envia aviso para o aparelho e não cria a linha ao gravar viagem ou roteiro. Falha inesperada responde `500`. A exclusão apaga só a linha. A conta permanece. Token ausente ou inválido responde `401`.

## Configuração da conta

As rotas estão em `app/rotas/dados_da_conta.py`. O caminho é `/usuarios/{identificador}/configuracao`. Cada operação declara `obter_usuario_atual`. O id de quem pede sai do token. O UUID do caminho é o alvo. Outra conta responde `404` e a linha dela não é lida.

A linha guarda só `idioma` e `aparencia_da_tela`. Preferência de viagem continua em outro serviço. A classe de ambiente em `app/configuracao.py` é outra coisa. `buscar_do_usuario` é a mesma leitura de `buscar` e não ganha outro caminho.

Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. `atualizar` não cria a linha ausente: responde recurso inexistente. A criação fica em `cadastrar`, e a segunda linha responde conflito.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{identificador}/configuracao` | `201` e `ConfiguracaoSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `buscar` | `GET` no mesmo caminho | `200` e `ConfiguracaoSaida`, ou nulo | Conta ausente ou de outra pessoa: `404`. Conta do token sem linha: `200` com nulo |
| `atualizar` | `PATCH` no mesmo caminho, com os dois campos | `200` e `ConfiguracaoSaida` | Conta ou linha ausente, ou outra conta: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`idioma` só aceita `pt-BR`. `aparencia_da_tela` só aceita `claro`, `escuro` e `sistema`. O schema também aceita o rótulo `Claro`, `Escuro` e `Sistema` e devolve o código antes de chamar o serviço. O serviço continua recebendo os dois textos e recusa código fora da lista com `ValueError`. No cadastro, o omitido fica com o padrão da coluna, `pt-BR` e `sistema`. A alteração exige os dois e substitui o conjunto. Corpo com um só campo responde `422` com `campo obrigatório`, para não chegar ao serviço como valor vazio. O texto de `AtualizacaoDeConfiguracao` ainda diz que o ausente conserva o valor; a rota publicada não faz essa leitura, porque o serviço substitui o par. A resposta do serviço é `ConfiguracaoSaida`. A exclusão apaga só a linha. A conta permanece. Token ausente ou inválido responde `401`. Falha inesperada responde `500`.

## Viagem

As rotas estão em `app/rotas/planejamento.py`, incluídas pelo roteador da viagem. Cada operação declara `obter_usuario_atual`. O id de quem pede sai do token. O UUID do caminho é o alvo. `pertence` continua sem rota.

Cada conta tem zero ou mais viagens. O cadastro não cria destino, proposta, geração nem conversa. `id` e `id_do_usuario` não entram em `CadastroDeViagem` nem em `AtualizacaoDeViagem`. A atualização não troca o dono. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{identificador}/viagens` | `201` e `ViagemSaida` | Conta ausente ou de outra pessoa: `404`. Lugar de partida ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ViagemSaida` | Conta ausente ou de outra pessoa: `404`. Conta sem viagem: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}` | `200` e `ViagemSaida` | Viagem ausente ou de outra conta: `404`, sem ler o conteúdo |
| `atualizar` | `PATCH /viagens/{id_da_viagem}` | `200` e `ViagemSaida` | Viagem ausente, de outra conta ou lugar de partida ausente: `404` |
| `excluir` | `DELETE /viagens/{id_da_viagem}` | `204` sem corpo | Viagem ausente ou de outra conta: `404` |

A listagem usa a página já definida: padrão de 20 linhas, de 1 a 100, deslocamento a partir de 0, ordem de `data_criacao` decrescente. Fora do intervalo, `422`.

`faixa_de_orcamento` aceita o código do `CHECK` ou o rótulo do dicionário, como `ate_3000`, `até 3.000`, `ate_1000` e `personalizado`. O valor gravado e devolvido é o código. `orcamento_por_pessoa` volta no mesmo JSON: nulo nas faixas predefinidas e texto decimal quando a faixa é `personalizado`. `meio_de_locomocao` é opcional e volta no mesmo JSON: nulo quando a viagem não escolheu, ou um dos códigos `carro`, `a_pe`, `bicicleta`, `transporte_publico`, `aplicativo_ou_taxi`, `moto` e `indeciso`. `evitar_pedagios` é booleano, falso quando o pedido não o envia, e volta no mesmo JSON. Código fora dessa lista responde `422`. A moeda deste contrato é `BRL`. O valor é por pessoa. Data, quantidade, faixa e valor fora do contrato respondem `422`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

`AtualizacaoDeViagem` é parcial. `ViagemServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. A moeda omitida permanece a já gravada, que neste contrato é `BRL`. Lugar de partida informado e inexistente responde `404`. Token ausente ou inválido responde `401`.

## Destino

As rotas estão em `app/rotas/planejamento.py`. O caminho começa em `/viagens/{id_da_viagem}/destinos`. Cada operação declara `obter_usuario_atual`. A viagem precisa ser da conta do token. Um caminho só com o id do destino não existe: a busca exige a viagem. `pertence` continua sem rota.

Cada viagem tem zero ou mais destinos. O cadastro da viagem não cria destino. A posição nova é a maior `ordem_do_destino` mais um. O cliente não envia a posição nem a viagem: esses campos ficam fora de `CadastroDeDestino` e de `AtualizacaoDeDestino`. Campo desconhecido responde `422`. `PUT .../destinos/ordem` fica declarado antes do destino com UUID.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/destinos` | `201` e `DestinoSaida` | Viagem ausente ou de outra conta: `404`. Lugar ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `DestinoSaida` | Viagem ausente ou de outra conta: `404`. Viagem sem destino: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}/destinos/{id_do_destino}` | `200` e `DestinoSaida` | Viagem de outra conta, ou destino de outra viagem: `404` |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `DestinoSaida` | Viagem, destino ou lugar ausente: `404`. A posição e a viagem não mudam |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Destino ausente ou de outra viagem: `404`. Os restantes são renumerados a partir de 1 |
| `reordenar` | `PUT /viagens/{id_da_viagem}/destinos/ordem` | `200` e a lista na nova ordem | Identificador de outra viagem: `404`. Lista incompleta ou repetida: `409` |

A listagem usa a página de 1 a 100, padrão 20, na ordem de `ordem_do_destino`. `id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. O serviço não cria lugar e não consulta mapa. O nome é gravado inteiro. País, sigla, cidade, Place ID, dias de permanência e a lista `pontos` entram no mesmo `POST` e saem no `GET` e na listagem. O Place ID da cidade fica em `id_google_cidade`. O Place ID de cada ponto fica em `pontos[].id_google`. Nenhum dos dois é aceito em `id_lugar` nem cria linha em `lugares`. Place ID repetido na mesma lista, UUID no lugar do Place ID, sigla desconhecida e dias não positivos respondem `422`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

`AtualizacaoDeDestino` é parcial. `DestinoServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Nulo no lugar, no país, na cidade, na sigla, no Place ID ou nos dias apaga esse valor. Nulo no nome é recusado. `pontos` ausente conserva as seleções. `pontos` com lista substitui o conjunto daquele destino; lista vazia remove todas. Nulo em `pontos` responde `422`. Token ausente ou inválido responde `401`. O esquema publicado em `/openapi.json` acompanha esses campos. Apagar o destino apaga as seleções.

## Proposta

As rotas estão em `app/rotas/planejamento.py`. O caminho começa em `/viagens/{id_da_viagem}/propostas`. Cada operação declara `obter_usuario_atual`. A viagem precisa ser da conta do token. Um caminho só com o id da proposta não existe: a busca exige a viagem. `pertence` continua sem rota.

Cada viagem tem zero ou mais versões. O cadastro numera a partir de 1, grava `atual` falso e não apaga as anteriores. O status omitido fica `rascunho`. O cliente não envia a viagem, o número nem a marca de atual: esses campos ficam fora de `CadastroDeProposta` e de `AtualizacaoDeProposta`. Campo desconhecido responde `422`. `definir_atual` não mudou: continua desmarcando a anterior e marcando a nova na mesma transação.

`GET .../propostas/atual` é um trecho fixo. Ele precisa ser declarado antes de `.../propostas/{id_da_proposta}`, para a palavra `atual` não cair no conversor de UUID.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas` | `201` e `PropostaSaida` | Viagem ausente ou de outra conta: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `PropostaSaida` | Viagem ausente ou de outra conta: `404`. Viagem sem versão: lista vazia |
| `buscar_atual` | `GET /viagens/{id_da_viagem}/propostas/atual` | `200` e `PropostaSaida` | Viagem de outra conta: `404`. Nenhuma versão marcada: o serviço devolve ausência |
| `buscar` | `GET /viagens/{id_da_viagem}/propostas/{id_da_proposta}` | `200` e `PropostaSaida` | Viagem de outra conta, ou versão de outra viagem: `404` |
| `detalhar` | `GET` no mesmo caminho com `/detalhe` | `200` e `PropostaDetalhe` | O mesmo `404`. Os dias são os já gravados |
| `atualizar` | `PATCH /viagens/{id_da_viagem}/propostas/{id_da_proposta}` | `200` e `PropostaSaida` | Versão ausente: `404`. Versão atual indo para `rascunho` ou `bloqueado`: `409` |
| `definir_atual` | `PUT` no mesmo caminho com `/atual` | `200` e `PropostaSaida` | Status fora de `aprovado` e `aprovado_com_ressalvas`: `409` |
| `excluir` | `DELETE` no mesmo caminho da versão | `204` sem corpo | Versão ausente ou de outra viagem: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `numero_da_proposta`. O status aceita `rascunho`, `aprovado`, `aprovado_com_ressalvas` e `bloqueado`. Há no máximo uma versão atual por viagem: `definir_atual` desmarca a anterior na mesma transação, antes de marcar a nova, para o índice `indice_uma_proposta_atual_por_viagem` continuar com uma linha. O cadastro não marca a nova como atual e não muda o status para torná-la visível. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

`AtualizacaoDeProposta` é parcial. `PropostaServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. A regra da versão atual permanece: levá-la a `rascunho` ou `bloqueado` responde `409`. Status omitido não esconde a versão atual. Token ausente ou inválido responde `401`.

## Dia do roteiro

As rotas estão em `app/rotas/planejamento.py`. O caminho começa em `/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias`. Cada operação declara `obter_usuario_atual`. A autorização exige a viagem do token e a proposta dessa viagem antes de ler o dia. Um caminho só com o id do dia não existe. `pertence` continua sem rota.

Cada proposta tem zero ou mais dias. O cadastro não cria parada e não completa a sequência que falta. A exclusão não renumera os demais. O cliente não envia a proposta: `id_proposta` fica fora de `CadastroDeDiaRoteiro` e de `AtualizacaoDeDiaRoteiro`. Campo desconhecido responde `422`.

`/detalhe` da proposta e `/dias` do roteiro são caminhos diferentes. A lista de dias não ocupa o detalhe da versão.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias` | `201` e `DiaRoteiroSaida` | Viagem ou proposta de outra conta: `404`. Data diferente de `data_inicio + numero_do_dia - 1`: `409` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `DiaRoteiroSaida` | Proposta ausente: `404`. Proposta sem dia: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_do_dia}` | `200` e `DiaRoteiroSaida` | Dia de outra proposta: `404` |
| `atualizar` | `PATCH` no caminho do dia | `200` e `DiaRoteiroSaida` | Dia ausente: `404`. Data divergente: `409`. A proposta não muda |
| `excluir` | `DELETE` no caminho do dia | `204` sem corpo | Dia ausente ou de outra proposta: `404`. Os outros dias mantêm o número |

A listagem usa a página de 1 a 100, padrão 20, por `numero_do_dia`. O número é maior que zero. Número ou data repetidos na mesma proposta esbarram em `indice_unico_numero_do_dia` e `indice_unico_data_do_dia` e respondem `409`. A sequência pode ter lacuna. Falha inesperada responde `500`.

`AtualizacaoDeDiaRoteiro` é parcial. `DiaRoteiroServico.atualizar` grava só `campos_informados`. Número ou data ausente conserva o valor e entra na conferência `data_inicio + numero_do_dia - 1`. Data divergente responde `409` e não grava. Token ausente ou inválido responde `401`.

## Parada

As rotas estão em `app/rotas/planejamento.py`. O caminho começa em `/viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas`. Cada operação declara `obter_usuario_atual`. A autorização percorre viagem, proposta e dia antes de ler a parada. Um caminho só com o id da parada não existe. `pertence` continua sem rota. Não há `reordenar`: a ordem chega em `ordem_no_dia`, e a exclusão não renumera as demais.

Cada dia tem zero ou mais paradas. O cadastro do dia não cria parada. O cliente não envia o dia: `id_do_dia` fica fora de `CadastroDeParada` e de `AtualizacaoDeParada`. Campo desconhecido responde `422`.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas` | `201` e `ParadaSaida` | Elo quebrado na cadeia: `404`. Lugar ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ParadaSaida` | Dia ausente: `404`. Dia sem parada: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_parada}` | `200` e `ParadaSaida` | Parada de outro dia: `404` |
| `atualizar` | `PATCH` no caminho da parada | `200` e `ParadaSaida` | Parada ou lugar ausente: `404`. O dia não muda |
| `excluir` | `DELETE` no caminho da parada | `204` sem corpo | Parada ausente ou de outro dia: `404`. As outras mantêm a ordem |

A listagem usa a página de 1 a 100, padrão 20, por `ordem_no_dia`. A ordem é maior que zero. Ordem repetida no mesmo dia esbarra em `indice_unico_ordem_no_dia` e responde `409`. `id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. O serviço não cria lugar, não consulta mapa e não grava trajeto. O horário de visita aceita `ainda_nao_verificado`, `horario_desconhecido`, `dentro_do_horario` e `fora_do_horario`. No cadastro, o omitido fica `ainda_nao_verificado`. Início posterior ao fim permanece aceito. A exclusão apaga a parada; trajetos ligados a ela saem pelo banco. Falha inesperada responde `500`.

`AtualizacaoDeParada` é parcial. `ParadaServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Lugar informado e inexistente responde `404`. O dia não muda. Token ausente ou inválido responde `401`.

## Trajeto

As rotas ficam em `planejamento.py`, incluído por `viagem.py`, e declaram `obter_usuario_atual`. `cadastrar`, `buscar`, `listar_por_saida`, `listar_por_chegada`, `atualizar` e `excluir` recebem o id do token, a viagem, a proposta e o dia do caminho. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id do trajeto não existe: a busca percorre as paradas daquele dia e a cadeia `Usuario → Viagem → Proposta → DiaRoteiro → Parada → Trajeto`.

O cadastro da parada não cria trajeto. O serviço não mede distância, não mede tempo e não consulta mapa. `id` não entra no corpo.

Não há uma lista única da parada. Há duas consultas, cada uma com no máximo uma linha, por `indice_unico_saida_do_trajeto` e `indice_unico_chegada_do_trajeto`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos` | `201` e `TrajetoSaida` | Parada ausente nesse dia: `404`. Pontas iguais ou fora da ordem seguinte: `409`. Ponta já ligada: `409` |
| `calcular_trecho` | `POST .../trajetos/trecho` | `200` e `TrechoCalculado` | Sem coordenadas: `422`. Sem rota no Google: `404` com `rota_nao_encontrada` |
| `calcular_dia` | `POST .../trajetos/calculo` | `200` e `CalculoDoDia` | Menos de duas paradas, mais de 27, meio da viagem sem rota ou nenhum par com coordenada: `422`. Pares localizados voltam mesmo quando outro trecho do dia não tem local. O corpo pode ir vazio. O meio vem de `viagens.meio_de_locomocao` |
| `buscar` | `GET` no mesmo caminho com `/{id_do_trajeto}` | `200` e `TrajetoSaida` | Trajeto de outro dia: `404` |
| `listar_por_saida` | `GET .../paradas/{id_saida}/trajeto-de-saida` | `200` e uma lista de até um `TrajetoSaida` | Parada ausente: `404`. Parada sem saída: lista vazia |
| `listar_por_chegada` | `GET .../paradas/{id_chegada}/trajeto-de-chegada` | `200` e uma lista de até um `TrajetoSaida` | Parada ausente: `404`. Parada sem chegada: lista vazia |
| `atualizar` | `PATCH` no caminho do trajeto | `200` e `TrajetoSaida` | Trajeto ou parada ausente: `404`. Ordem ou ponta ocupada: `409` |
| `excluir` | `DELETE` no caminho do trajeto | `204` sem corpo | Trajeto de outro dia: `404` |

`id_saida` e `id_chegada` são colunas distintas. As duas paradas precisam existir no mesmo dia, ser diferentes e a chegada precisa ter `ordem_no_dia` igual à saída mais um. O serviço não troca as pontas. O `CHECK` `trajetos_pontas_diferentes` recusa a mesma parada nas duas pontas. Distância e tempo, quando vêm, são não negativos e já calculados. `servico` omitido no cadastro fica `rotas_do_google`. `data_calculo` só entra se vier no pedido. Elo quebrado na cadeia da conta responde `404`. Integridade no `flush` responde `409`. Falha inesperada responde `500`. Token ausente ou inválido responde `401`.

`AtualizacaoDeTrajeto` é parcial. `TrajetoServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Ponta omitida permanece a já gravada e as duas são conferidas de novo no mesmo dia.

## Proposta de ordem (removida)

`POST .../dias/{id_do_dia}/otimizacao` ("Propor ordem do dia"), `OtimizacaoServico` e o esquema `PropostaDeOrdem` foram **removidos** na Etapa 3 da Tarefa 12 (23/11/2026): o botão era o único consumidor. O algoritmo de ordem (`app/mapas/ordem.py`) e a matriz de tempos (`app/mapas/matriz.py`) continuam, usados pela consulta `propor_ordem` do assistente (que só lê e nunca grava a ordem). A rota agora responde `404`.

### Disponibilidade das ações de deslocamento (Tarefa 11)

`GET /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/acoes-de-deslocamento` (`DisponibilidadeDoDia`) e `GET /viagens/{id_da_viagem}/propostas/{id_da_proposta}/acoes-de-deslocamento` (`DisponibilidadeDaProposta`). Só leem o banco: nenhuma chamada ao Google. A regra está em `app/servicos/disponibilidade_de_deslocamento.py:avaliar_dia`, a mesma que valida `POST .../trajetos/calculo` antes de qualquer chamada paga; recusa com `422` e `codigo: "acao_indisponivel"` (`motivo`, `mensagem`, `paradas_sem_localizacao`). Chegada, livre e deslocamento são transparentes (não bloqueiam nem quebram trechos). Parada que exige estabelecimento e ainda não foi identificada conta como localizável (`paradas_a_identificar`) e é identificada no clique; a que já falhou (memória do processo, sem migration) bloqueia. Sempre que o cálculo está indisponível, `motivo` vem preenchido. Desde a Etapa 3 da Tarefa 12 a resposta traz só `pode_calcular`, `parcial`, `codigo_calcular`, `motivo`, `trechos_possiveis`, `paradas_a_identificar`, `paradas_sem_localizacao` e `trechos_extras_previstos`: `pode_propor`, `codigo_propor` e `segmentos_otimizaveis` saíram.

A operação lê o dia e devolve a comparação. Não altera a ordem, não grava trajeto e não grava confirmação. Pode gravar lugar e coordenada da parada quando a identificação for segura. Não há rota de consulta posterior nem rota de aplicação: a proposta existe na resposta deste pedido. Elo quebrado na cadeia da conta responde `404`. Sem identificação segura do local, `422` com `coordenadas_ausentes` e o nome da parada. Dia acima do limite de elementos da matriz, meio sem rota, ou horários marcados que se cruzam ou não cabem no deslocamento, `422` com `calculo_recusado`. Ordem atual sem rota no Google, `404` com `rota_nao_encontrada`. Dia com menos de duas paradas responde `200`, com totais nulos e `adequada` verdadeiro. Token ausente ou inválido responde `401`.

## Lugar

O catálogo não tem dono. `LugarServico` não recebe `id_do_solicitante`. As rotas publicadas ficam em `lugar.py`, declaram `obter_usuario_atual` e usam `obter_servico_de_lugar`. Qualquer conta autenticada consulta e reutiliza o lugar, mas nenhuma conta o grava, o lista ou o apaga por rota: o catálogo é gravado só pelo servidor, a partir da resposta do Google (`POST /lugares/selecao` e a identificação de paradas). A listagem global também não é publicada. O vínculo com viagem, destino ou parada só nasce na rota desse recurso, que já confere a posse. Token ausente ou inválido responde `401`.

| Operação | Método e caminho | Sucesso | Corpo |
| --- | --- | --- | --- |
| `pesquisar` | `POST /lugares/pesquisa` | `200` | `PedidoDePesquisa` entra, lista de `ResultadoDePesquisa` sai. Não grava |
| `selecionar` | `POST /lugares/selecao` | `200` | `PedidoDeSelecao` entra, `SelecaoDeLugar` sai. Grava só depois de o Google reconhecer o código. Reutiliza `id_google` |
| `buscar` | `GET /lugares/{identificador}` | `200` | `LugarSaida` |

`cadastrar`, `listar`, `atualizar` e `excluir` existem no serviço e não têm rota. `cadastrar` só é chamado por `selecionar`. Uma rota de escrita deixaria qualquer conta envenenar o catálogo que os roteiros de outras contas reutilizam.

No serviço (`LugarServico.cadastrar`, chamado só pela seleção), o cadastro não consulta mapa e não liga o lugar a uma viagem, a um destino nem a uma parada. `id` e `data_consulta` não entram em `CadastroDeLugar`. Campo desconhecido responde `422`. `id_google` e `nome_do_lugar` são obrigatórios. `tipo_busca` aceita `busca_de_texto_no_google` e `geocodificacao`. Latitude e longitude vêm as duas ou ficam vazias. O serviço levanta `Conflito` para um código do Google já gravado. Na rota publicada, lugar ausente na consulta responde `404`.

Não há rota de exclusão. Se um serviço apagasse um lugar ainda apontado por viagem, destino ou parada, o `RESTRICT` do banco recusaria, o `IntegrityError` responderia `409` e a transação não seria confirmada.

Não há `PATCH` nem `PUT`. O texto de `AtualizacaoDeLugar` diz que campo ausente conserva o valor. `LugarServico.atualizar` copia todos os atributos, e o ausente chega como `None`. A alteração também não avança `data_consulta`. `buscar_por_id_google` existe no serviço e não virou filtro da listagem.

## Localidade

As rotas ficam em `localidade.py` e declaram `obter_usuario_atual`. Não há serviço de banco: país lê `app/localidades/paises.py`, cidade chama `app/mapas/cidades.py` e ponto turístico chama `app/mapas/pontos.py`. Nenhuma grava.

| Operação | Método e caminho | Sucesso | Corpo |
| --- | --- | --- | --- |
| `pesquisar_paises_da_lista` | `POST /paises/pesquisa` | `200` | `PedidoDePesquisaDePais` entra, lista de `PaisSaida` sai |
| `pesquisar_cidades_do_pais` | `POST /cidades/pesquisa` | `200` | `PedidoDePesquisaDeCidade` entra, lista de `CidadeSaida` sai |
| `pesquisar_pontos_turisticos` | `POST /pontos-turisticos/pesquisa` | `200` | `PedidoDePesquisaDePontoTuristico` entra, lista de `PontoTuristicoSaida` sai |

`termo` vazio responde `422`. A sigla de cidade fora da lista ISO também responde `422`, sem chamar o Google. No ponto turístico, `termo`, `sigla_do_pais`, `cidade` e `id_google_cidade` são obrigatórios. Termo de um caractere, só com pontuação ou acima de 120 caracteres, sigla desconhecida, cidade vazia ou Place ID da cidade com barra ou espaço respondem `422` e não chamam o Google. Campo vazio não devolve lista. O Place ID da cidade desconhecido no Google responde `404`, sem pedir sugestão. Lista vazia, quando o termo não encontra ponto naquela cidade, responde `200` com `[]`. País devolve no máximo 10 itens, com `nome` e `sigla`. Cidade devolve `nome`, `id_google` e `texto`. Ponto turístico devolve no máximo 5 itens, com `nome` e `id_google`; `texto`, `local`, `cidade` e `pais` podem vir nulos. `id_google` da sugestão é o Place ID do ponto e não é o UUID de `lugares.id`. `id_google_cidade` é o Place ID da cidade escolhida. A rota não grava e não substitui `POST /lugares/pesquisa` nem `POST /lugares/selecao`. Falha do Google usa os mesmos códigos de `POST /lugares/pesquisa`.

## Conversa

As rotas ficam em `assistente.py` e declaram `obter_usuario_atual`. `cadastrar`, `buscar`, `buscar_da_viagem` e `excluir` recebem o id do token e a viagem do caminho. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da conversa não existe: a busca lê a conversa daquela viagem e confere o id. `existe` continua sem rota.

Cada viagem tem zero ou uma conversa, pelo índice `indice_unica_conversa_da_viagem`. O cadastro da viagem não abre a conversa. Não há corpo de cadastro nem de atualização: a linha nasce só com a viagem, e não há coluna que o cliente altere. Não há listagem das conversas de uma conta.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/conversa` | `201` e `ConversaSaida` | Viagem ausente ou de outra conta: `404`. Segunda conversa: `409` |
| `buscar_da_viagem` | `GET` no mesmo caminho | `200` e `ConversaSaida`, ou `null` | Viagem de outra conta: `404`. Viagem sem conversa: `200` e `null` |
| `buscar` | `GET /viagens/{id_da_viagem}/conversa/{id_da_conversa}` | `200` e `ConversaSaida` | Conversa de outra viagem ou outro id: `404` |
| `excluir` | `DELETE` no caminho da conversa | `204` sem corpo | Conversa ausente ou de outra conta: `404` |

O cadastro não cria mensagem e não chama o assistente. A resposta é `ConversaSaida`, sem as mensagens. A exclusão apaga a linha de `conversas`; as mensagens saem pelo `ON DELETE CASCADE`. A pergunta de existência devolve `False` quando a viagem é de outra conta, sem ler a conversa, e não tem rota. Integridade no `flush` responde `409`. Falha inesperada responde `500`. Token ausente ou inválido responde `401`. Não há `PATCH` nem `PUT`.

## Mensagem

As rotas ficam em `assistente.py` e declaram `obter_usuario_atual`. `listar` e `buscar` recebem o id do token, a viagem e a conversa do caminho. A mensagem é só de leitura nesta API (AUD-16): o servidor grava a fala do usuário e a do assistente no turno `POST /assistente`. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com a conversa, ou só com a mensagem, não existe: a cadeia é mensagem, conversa, viagem e conta.

A conversa não cria mensagem. `quem_escreveu` aceita `usuario` e `assistente` na coluna, mas o cliente não grava nenhuma das duas por rota.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `MensagemSaida` | Conversa ausente: `404`. Conversa sem fala: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_mensagem}` | `200` e `MensagemSaida` | Mensagem de outra conversa: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_envio` e depois `ordem_da_mensagem`. A ordem nova é a maior já gravada mais um, a partir de 1. O horário de envio fica com o padrão do banco. `id_da_geracao` é opcional. Quando vem, a tentativa precisa existir na mesma viagem e ainda não apontar para uma fala. O serviço grava `geracoes.id_mensagem` e não cria tentativa. Sem esse id, nenhuma geração nasce. A resposta não inclui a conversa nem a geração. O cadastro pelo servidor avança `data_atualizacao` da conversa na mesma transação. Falha inesperada responde `500`. Token ausente ou inválido responde `401`.

`cadastrar`, `atualizar` e `excluir` existem no serviço e não têm rota. A alteração copia remetente e texto, e o ausente chega como `None`, embora `AtualizacaoDeMensagem` diga que o ausente conserva o valor. A exclusão apagaria a fala e o banco esvaziaria `geracoes.id_mensagem` com `ON DELETE SET NULL`, sem apagar a tentativa.

## Turno do assistente

`POST /viagens/{id_da_viagem}/assistente` fica em `assistente.py` e declara `obter_usuario_atual`. O corpo é `PedidoDoAssistente`, só com `texto` de 1 a 4000 caracteres. O dono sai do token. A conversa é a da viagem: o serviço reutiliza a existente ou cria a única permitida. A resposta é `TurnoDoAssistenteSaida`, com `201`. Viagem de outra conta responde `404`. Texto vazio ou longo demais responde `422`. O histórico continua nos `GET` da conversa e das mensagens. A resposta inclui `plano`. Em pergunta ou sugestão ele não traz operação. Em pedido de alteração traz a operação interpretada ou validada. Quando a operação é executável, a resposta traz `id_da_confirmacao` e `pode_executar` verdadeiro. `executada` continua falso neste pedido. A rota não grava parada nem proposta. Se a resposta do modelo pedir pesquisa de lugares, medição de deslocamento ou proposta de ordem, o texto publicado é o da leitura verificada e um aviso informa que a consulta não foi gravada. A pesquisa usa o primeiro destino. O transporte público não é medido nesse turno. A geração de rascunho não faz essa leitura. A confirmação fica em `confirmacao.py`: `GET /viagens/{id}/confirmacoes`, `POST .../confirmacoes/{id}/execucao` e `POST .../cancelamento`. O corpo desses pedidos não escolhe a operação. “sim”, “pode fazer” e “confirmo” no chat continuam sem executar. O fluxo está em [ai/13-arquitetura-de-integracao.md](../ai/13-arquitetura-de-integracao.md). A rota lê a fábrica de sessões da aplicação, como a geração de rascunho, para a espera da OpenAI ficar fora do banco.

## Geração

As rotas ficam em `assistente.py` e declaram `obter_usuario_atual`. `listar` e `buscar` recebem o id do token e a viagem do caminho. O cadastro genérico não tem rota (AUD-16): a tentativa nasce em `POST .../geracoes/roteiro` e no turno do assistente. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da geração não existe: a busca exige a viagem.

O cadastro no serviço não chama modelo, não cria mensagem e não cria proposta. O status nasce `pendente`. A data do pedido fica com o banco. `id` e `id_da_viagem` não entram em `CadastroDeGeracao`.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `GeracaoSaida` | Viagem de outra conta: `404`. Viagem sem tentativa: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}/geracoes/{id_da_geracao}` | `200` e `GeracaoSaida` | Geração de outra viagem: `404`, sem ler o conteúdo |

A listagem usa a página de 1 a 100, padrão 20, por `data_pedido` decrescente. Não há outro filtro. `origem` aceita `planejamento_inicial` e `ajuste_do_assistente`. `id_mensagem` e `id_proposta_gerada` são opcionais e, quando vêm, precisam existir nessa viagem. A mensagem é conferida pela conversa da viagem. Cada proposta entra em no máximo uma tentativa. O status `concluida` pode ficar sem proposta. Falha inesperada responde `500`. Token ausente ou inválido responde `401`.

`POST /viagens/{id_da_viagem}/geracoes/roteiro` é outra operação. Não recebe corpo. O dono sai do token. O serviço está em `app/ia/orquestrador.py` e a resposta é `GeracaoDeRoteiroSaida`, com `201`. Viagem de outra conta responde `404` antes de criar geração. A proposta gravada, quando a validação passa, é `rascunho` com `atual` falso e não substitui a vigente. Se já houver geração inicial `pendente` ou `em_andamento` dentro da janela de geração em curso (480 s por padrão), a mesma resposta devolve essa tentativa, sem nova chamada e sem nova proposta. Passada a janela, a tentativa antiga fica `falhou` com `tentativa_interrompida`. A espera continua na requisição. O fluxo, as validações e os códigos de erro estão em [ai/13-arquitetura-de-integracao.md](../ai/13-arquitetura-de-integracao.md). A rota lê a fábrica de sessões da aplicação em vez de `dependencia_do_servico`, para a espera da OpenAI ficar fora do banco.

`cadastrar`, `atualizar` e `excluir` existem no serviço e não têm rota. A alteração copia status, vínculos, código de erro e as datas de trabalho, e o ausente chega como `None`, embora `AtualizacaoDeGeracao` diga que o ausente conserva o valor. Origem, viagem e data do pedido permanecem. A exclusão apagaria a tentativa. As chamadas sairiam pelo `ON DELETE CASCADE`. A mensagem e a proposta permaneceriam.

## Chamada à IA

As rotas ficam em `assistente.py` e declaram `obter_usuario_atual`. `listar` e `buscar` recebem o id do token, a viagem e a geração do caminho. A chamada é só de leitura nesta API (AUD-16): o servidor grava os metadados da própria chamada. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com a geração, ou só com a chamada, não existe: a cadeia é chamada, geração, viagem e conta.

O cadastro não escolhe modelo, não calcula custo e não consulta o provedor. Contagens e custo, quando vêm, já estão calculados. Não há campo de prompt, de resposta nem de aviso. O aviso que aponta para a chamada fica em `avisos_roteiro` e não ganha rota.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ChamadaIASaida` | Geração ausente: `404`. Geração sem chamada: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_chamada}` | `200` e `ChamadaIASaida` | Chamada de outra geração: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_inicio` e, no empate, `ordem_da_chamada`. A ordem vem no pedido, é maior que zero e é única nessa geração. O serviço não calcula a próxima. `motivo` aceita `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`. `resultado` aceita `concluida`, `falhou` e `recusada` e entra no cadastro, junto com `data_inicio`. Falha inesperada responde `500`. Token ausente ou inválido responde `401`.

`cadastrar`, `atualizar` e `excluir` existem no serviço e não têm rota. Uma linha forjada em `chamadas_ia` falsearia qualquer cota por uso. A alteração copia resultado, contagens, custo, código de erro e `data_fim`, e o ausente chega como `None`. Geração, ordem, fornecedor, modelo, esforço, modo, motivo e `data_inicio` permanecem. A exclusão apagaria a chamada. O aviso que apontava para ela ficaria com `id_chamada` vazio pelo `ON DELETE SET NULL`, e o aviso permaneceria. O vínculo com o aviso não entra no corpo da chamada: `id_chamada` fica em `avisos_roteiro`, e essa rota continua fechada.

## Aviso de roteiro

As rotas ficam em `assistente.py` e declaram `obter_usuario_atual`. `listar` e `buscar` recebem o id do token, a viagem e a proposta do caminho. O aviso é só de leitura nesta API (AUD-16): nasce da validação do servidor e `POST`, `PATCH` e `DELETE` não têm rota. O identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o aviso não existe: a cadeia é aviso, proposta, viagem e conta.

O cadastro no serviço grava o aviso na proposta. Não gera o aviso, não confere o roteiro, não consulta o provedor e não muda `status_exibicao` da proposta. `id_chamada` e `id_parada` são opcionais.

| Operação no serviço | Rota | Sucesso | Ausência |
| --- | --- | --- | --- |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `AvisoRoteiroSaida` | Proposta ausente: `404`. Proposta sem aviso: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_do_aviso}` | `200` e `AvisoRoteiroSaida` | Aviso de outra proposta: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_criacao` e, no empate, `id`. `conferencia` aceita `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` e `trajeto`. `decisao` aceita `nao_mostrar` e `mostrar_com_aviso`. `problema` é um nome curto de até 64 caracteres em minúsculas, dígitos e `_`. A data de criação fica com o banco. Falha inesperada responde `500`. Token ausente ou inválido responde `401`.

`AtualizacaoDeAvisoRoteiro` é parcial e só existe no serviço, sem rota. `AvisoRoteiroServico.atualizar` grava só `campos_informados`. Campo ausente conserva o valor. Chamada ou parada omitida permanece a já gravada e é conferida de novo na viagem. Nulo no vínculo apaga. Proposta e `data_criacao` não entram no corpo. A exclusão apaga só o aviso. A proposta, a chamada e a parada permanecem.

## Como acrescentar uma rota

1. Confirmar que a operação está autorizada e que o serviço já devolve o schema de saída.
2. Declarar a função no módulo do domínio, com tag já definida nesse roteador.
3. Escolher o caminho nesse momento. Sem prefixo de versão.
4. Receber o serviço por `dependencia_do_servico`. Não abrir sessão na função. A geração de roteiro é a exceção: ela usa a fábrica já guardada na aplicação e mais de uma sessão curta.
5. Passar `id_do_solicitante` só quando existir a dependência de autenticação. Não aceitar esse identificador do cliente.
6. Cobrir a rota com `TestClient`, substituindo `obter_sessao` quando o teste não precisa do PostgreSQL.

## Fora desta etapa

- Exclusão da conta e `buscar_por_email`. Consulta e alteração do próprio perfil, das preferências, dos avisos e da configuração já estão publicadas e declaram `obter_usuario_atual`.
- Alteração e exclusão de mensagem, geração e chamada à IA, até esses serviços gravarem só `campos_informados`. Consulta, cadastro e a exclusão da conversa já estão publicados e declaram `obter_usuario_atual`.
- Viagem, destino, proposta, dia, parada, trajeto e aviso de roteiro já estão publicados e declaram `obter_usuario_atual`.
- Alteração do lugar, até `LugarServico.atualizar` gravar só `campos_informados`. O catálogo autenticado publica só a consulta de um lugar, a pesquisa e a seleção; cadastro, listagem e exclusão ficaram fora da API (AUD-01).
- Troca de senha, refresh token, logout, login social e papéis de acesso. `POST /auth/login` emite o token. `GET /auth/me` lê a conta desse token.
- Alterar model, repositório, esquema físico ou frontend.


### Roteiro completo para o PDF (Tarefa 11, B12)

`GET /viagens/{id_da_viagem}/propostas/{id_da_proposta}/roteiro-completo` devolve `RoteiroCompleto` (`app/esquemas/roteiro_completo.py`, `app/servicos/roteiro_completo.py`): dados da viagem (sem `id_do_usuario`, capa ou auditoria), destinos, dias ordenados, paradas ordenadas com o lugar embutido (`id_google` é o place_id, não o id interno) e o trajeto gravado que sai da parada (`deslocamento.id_chegada` pode pular paradas sem lugar). Só lê o banco: nenhuma chamada ao Google, sem cota, sem gravação. A posse é a das demais rotas: viagem ou proposta de outra conta ⇒ `404 nao_encontrado`. Contrato completo em `tarefa11-mapa-assistente-pdf-2026-11-20/etapas/contratos.md` §11.
