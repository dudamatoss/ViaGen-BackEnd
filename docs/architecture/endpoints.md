# Camada de endpoints

A composição está em `app/rotas/`. `criar_aplicacao`, em `app/main.py`, chama `incluir_rotas`. Cada módulo registra as próprias rotas. O arquivo principal não declara operação.

As operações publicadas são `GET /health`, `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login`, `GET /auth/me` e o catálogo em `/lugares`. A saúde não abre sessão e não consulta o banco. O cadastro da conta está em `conta.py` e chama `UsuarioServico.cadastrar`. O login está no mesmo módulo e chama `UsuarioServico.autenticar`. A leitura da conta autenticada chama `obter_usuario_atual`. O catálogo está em `lugar.py` e chama `LugarServico`. Os outros módulos reservam o domínio e a tag do OpenAPI. A próxima rota de negócio entra no módulo do domínio, quando essa rota for autorizada.

Não há prefixo `/v1`. As rotas existentes não usam versão.

## Onde cada rota fica

Um módulo por domínio, não um arquivo vazio por entidade. Entidades do mesmo fluxo compartilham o roteador. Se um módulo crescer, ele passa a incluir o roteador da entidade, sem mudar `incluir_rotas`.

| Módulo | Tag | O que reúne | Situação |
| --- | --- | --- | --- |
| `saude.py` | — | `GET /health` | publicada |
| `conta.py` | Conta | usuário, preferência, notificação e configuração da conta | `POST /usuarios`, `POST /auth/registrar`, `POST /auth/login` e `GET /auth/me` |
| `viagem.py` | Viagem | viagem, destino, proposta, dia, parada e trajeto | sem rota |
| `lugar.py` | Lugar | catálogo de lugares | `GET` e `POST /lugares`, `GET` e `DELETE /lugares/{identificador}` |
| `assistente.py` | Assistente | conversa, mensagem, geração, chamada à IA e aviso de roteiro | sem rota |

O trajeto liga paradas, então fica com a viagem. O lugar é o catálogo compartilhado e não tem dono. O aviso é resultado da validação do assistente, então fica com o assistente, mesmo apontando para proposta e parada.

O prefixo de URL de cada recurso entra na primeira rota autorizada desse recurso. Enquanto o módulo não tem rota, ele não publica caminho.

## Dependências

| Peça | Onde | O que faz |
| --- | --- | --- |
| Sessão | `obter_sessao`, em `app/persistencia.py` | Abre uma `AsyncSession` por pedido e a fecha no fim, também quando o pedido falha. Não grava sozinha |
| Serviço | `dependencia_do_servico`, em `app/servicos/base.py` | Monta o serviço com essa sessão |
| Página | `paginacao`, em `app/rotas/dependencias.py` | Lê `limite` e `deslocamento` da query |
| Solicitante | `obter_id_do_solicitante`, em `app/autenticacao.py` | Lê o Bearer e devolve o id assinado. Não consulta o banco |
| Conta autenticada | `obter_usuario_atual`, o mesmo objeto que `get_usuario_atual` | Reutiliza o id assinado, lê a conta uma vez e devolve `UsuarioSaida`. `GET /auth/me` a declara |

Duas dependências de serviço no mesmo pedido recebem a mesma sessão: o FastAPI reutiliza `obter_sessao`. O teste substitui essa dependência sem abrir o banco. O roteador não cria `sessionmaker`, não instancia repositório e não chama `commit`. Quem grava é o serviço, com `concluir`.

`paginacao` devolve `Pagina`. O padrão da query é 20 linhas e deslocamento 0. O intervalo continua 1 a 100 e deslocamento a partir de 0, o mesmo de `LimiteDePagina` e `Deslocamento`. Fora dele, a resposta é `422`.

`GET /auth/me` declara `obter_usuario_atual`. Essa dependência chama `obter_id_do_solicitante` e, só com o token aceito, `UsuarioServico.buscar_autenticado`. `id_do_solicitante` não entra no corpo, na query nem no caminho. As outras rotas que exigem esse identificador continuam sem publicação.

## O que o roteador faz

O roteador é a borda HTTP. Ele declara o schema de entrada, o schema de saída, o método e o código de sucesso. Em seguida chama um método do serviço e devolve o objeto. Não valida de novo o que o schema já validou, não consulta tabela e não decide posse, conflito nem publicação de roteiro.

Formato da listagem publicada em `app/rotas/lugar.py`:

```python
@roteador.get("/lugares", response_model=list[LugarSaida])
async def listar(
    pagina: Pagina = Depends(paginacao),
    servico: LugarServico = Depends(dependencia_do_servico(LugarServico)),
) -> list[LugarSaida]:
    return await servico.listar(limite=pagina.limite, deslocamento=pagina.deslocamento)
```

O caminho `/lugares` está registrado. A query traz só `limite` e `deslocamento`.

Identificador no caminho usa `Identificador`. Corpo de criação usa a classe `CadastroDe*`. Corpo de alteração usa `AtualizacaoDe*` e só os campos enviados: a leitura da omissão é `campos_informados`. Resposta usa `*Saida` em `response_model`. O serviço monta esse objeto. O roteador não lê o model.

## Método e código de sucesso

| Operação | Método | Código | Corpo |
| --- | --- | --- | --- |
| Leitura | `GET` | 200 | schema de saída |
| Criação | `POST` | 201 | schema de saída |
| Alteração parcial | `PATCH` | 200 | schema de saída |
| Exclusão | `DELETE` | 204 | vazio |

Não há `PUT`. A alteração dos contratos é parcial. Lista usa `GET` e `paginacao` quando o serviço já lista.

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

`GET /health` responde `200` com `{"status": "ok"}`. Com `VIAGEN_AMBIENTE=local`, `/docs` e `/openapi.json` ficam publicados. Fora desse ambiente, os dois respondem `404`.

## Conta

`POST /usuarios` e `POST /auth/registrar` abrem a conta. Os dois chamam `UsuarioServico.cadastrar`. O corpo é `CadastroDeUsuario`. O sucesso é `201` com `UsuarioSaida`. A senha entra só no pedido e precisa ter ao menos 8 caracteres. A resposta não traz token. Ela traz `id`, nome, e-mail, telefone, país, caminho da foto, aceite dos termos e as duas datas do banco. `senha` e `senha_protegida` ficam de fora do JSON.

`id`, `senha_protegida`, `data_criacao` e `data_atualizacao` também ficam de fora do corpo. Campo desconhecido responde `422` com o código `dados_invalidos`. O mesmo código cobre nome vazio, e-mail fora do formato, senha com menos de 8 caracteres, instante sem fuso e tipo incompatível. A mensagem não devolve o valor recebido.

E-mail já cadastrado sobe como `Conflito` no serviço e responde `409` com o código `conflito`. Se o `flush` ou o `concluir` esbarrar na unicidade, `IntegrityError` usa o mesmo `409`. Falha inesperada responde `500` com o código `erro_interno`. O roteador não monta esses corpos: a exceção segue para `registrar_tratadores`.

O roteador recebe `UsuarioServico` por `obter_servico_de_usuario`, que é `dependencia_do_servico(UsuarioServico)`. A sessão é a de `obter_sessao`. O teste substitui `obter_servico_de_usuario` e não abre o PostgreSQL.

Consulta, alteração e exclusão continuam sem rota. `buscar`, `buscar_por_email`, `atualizar`, `excluir` e `existe` pedem `id_do_solicitante`. Não há dependência de autenticação, e esse identificador não entra no corpo, na query nem no caminho. Usar o UUID da URL como se fosse quem pede anularia a conferência de posse.

Há um segundo limite na alteração. `AtualizacaoDeUsuario` é parcial: campo ausente fica de fora de `campos_informados`. `UsuarioServico.atualizar` ainda copia todos os atributos do objeto, e o ausente chega como `None`. Um `PATCH` publicado apagaria nome, e-mail ou perfil omitidos. O serviço permanece como está até essa leitura ser autorizada.

Não há listagem. `UsuarioServico` não oferece lista, e o repositório que lista devolve a linha com o hash.

`POST /auth/login` autentica a conta. O corpo é `CredenciaisDeAcesso`, com `email` e `senha`. O sucesso é `200` com `AcessoSaida`. O roteador chama `UsuarioServico.autenticar` e entrega a `Configuracao` já carregada no estado da aplicação. O serviço busca a linha com `UsuarioRepository.buscar_por_email`, confere a senha com `conferir_senha` e assina o token com `criar_token_de_acesso`.

A resposta traz `token_de_acesso`, `tipo_do_token` com o valor `Bearer`, `expira_em` em segundos e `usuario` no formato de `UsuarioSaida`. `senha` e `senha_protegida` ficam de fora. O token leva `sub` com o id da conta, `iat` e `exp`. Não leva e-mail nem senha. O prazo é `VIAGEN_JWT_MINUTOS`. O algoritmo é `HS256` e o segredo é `VIAGEN_JWT_SEGREDO`. O login não chama `concluir` e não grava o token.

E-mail fora do formato, senha com menos de 8 caracteres, campo ausente ou campo desconhecido responde `422` com `dados_invalidos`. A mensagem não devolve o valor recebido.

E-mail desconhecido e senha que não confere sobem como `CredenciaisInvalidas`. Os dois respondem `401` com o código `credenciais_invalidas` e a frase `Credenciais inválidas.` A frase não diz se o e-mail existe. Se o segredo não puder assinar, a falha ocorre antes da consulta e a resposta é `500`. Falha de banco na leitura responde `503`. Outra falha inesperada responde `500`. O roteador não monta esses corpos.

`GET /auth/me` devolve a conta do token. Não recebe identificador. O sucesso é `200` com `UsuarioSaida`. `senha` e `senha_protegida` ficam de fora. A dependência é `obter_usuario_atual`, também disponível como `get_usuario_atual`, em `app/autenticacao.py`. Qualquer roteador pode declará-la. A sessão continua a de `obter_sessao`, pela mesma `obter_servico_de_usuario` do cadastro e do login.

O cabeçalho precisa ser `Authorization: Bearer`, com o JWT do login. Ausência, esquema diferente, token vazio, assinatura inválida, prazo vencido, `sub` ausente ou `sub` que não é UUID respondem `401` com `nao_autenticado` e o cabeçalho `WWW-Authenticate: Bearer`. A frase é `Autenticação necessária.` Ela não descreve qual verificação falhou. Conta apagada depois da emissão do token usa o mesmo `401`. A consulta da conta só ocorre depois que `ler_id_do_usuario` aceita o token. Falha de banco nessa leitura responde `503`.

## Preferências

Nenhuma rota de preferência está publicada. `buscar`, `cadastrar`, `atualizar`, `excluir` e `existe` pedem `id_do_solicitante` e `id_do_usuario`. Não há dependência de autenticação, e esse primeiro identificador não entra no corpo, na query nem no caminho. O caminho `/usuarios/{id_do_usuario}/preferencias` entregaria o dono pelo cliente. Usá-lo também como quem pede anularia a conferência de posse.

O serviço já define o que a rota fará quando a autenticação existir. Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. A chave é `id_do_usuario`; ela não entra em `CadastroDePreferencia` nem em `AtualizacaoDePreferencia`. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{id_do_usuario}/preferencias` | `201` e `PreferenciaSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `buscar` | `GET` no mesmo caminho | `200` e `PreferenciaSaida` | Conta ausente ou de outra pessoa: `404`. Conta sem linha: o serviço devolve ausência, não `RecursoNaoEncontrado` |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `PreferenciaSaida` | Conta ou linha ausente: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`estilo_de_viagem` e `tipo_de_acomodacao` aceitam o código do `CHECK` ou o rótulo do dicionário, como `economico` e `Econômico`. O valor gravado e devolvido é o código. Texto fora da lista responde `422` com `valor não permitido`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDePreferencia` diz que campo ausente conserva o valor. `PreferenciaServico.atualizar` copia os quatro atributos, e o ausente chega como `None`. A gravação atual substitui o conjunto. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Notificação

Nenhuma rota de notificação está publicada. `cadastrar`, `buscar`, `listar`, `atualizar`, `excluir` e `existe` pedem `id_do_solicitante` e `id_do_usuario`. Não há dependência de autenticação, e esse primeiro identificador não entra no corpo, na query nem no caminho. O caminho `/usuarios/{id_do_usuario}/notificacoes` entregaria o dono pelo cliente. Usá-lo também como quem pede anularia a conferência de posse.

Não há `notificacao_id`. A chave é `id_do_usuario`, a mesma da conta. `GET /notificacoes/{notificacao_id}` e `PATCH /notificacoes/{notificacao_id}` não têm método correspondente. Não há campo de leitura nem operação de marcar como lida. A linha guarda os interruptores `avisa_roteiro`, `avisa_viagem` e `avisa_novidades`.

O serviço já define o que a rota fará quando a autenticação existir. Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. A chave não entra em `CadastroDeNotificacao` nem em `AtualizacaoDeNotificacao`. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{id_do_usuario}/notificacoes` | `201` e `NotificacaoSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `listar` | `GET` no mesmo caminho | `200` e uma lista de `NotificacaoSaida` | Conta ausente ou de outra pessoa: `404`. Conta sem linha: lista vazia |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `NotificacaoSaida` | Conta ou linha ausente, ou outra conta: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`buscar` lê a mesma linha e não ganha outro caminho. Conta sem linha devolve ausência, não `RecursoNaoEncontrado`. A listagem devolve essa linha dentro de uma lista, ou uma lista vazia. Ela não pagina e não filtra. No cadastro, o interruptor omitido fica com o padrão da coluna: roteiro e viagem ligados, novidades desligadas. Nulo é recusado. A camada não envia e-mail, não envia aviso para o aparelho e não cria a linha ao gravar viagem ou roteiro. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeNotificacao` diz que campo ausente conserva o valor. `NotificacaoServico.atualizar` copia os três interruptores, e o ausente chega como `None`. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação. A exclusão apaga só a linha. A conta permanece.

## Configuração da conta

Nenhuma rota de configuração está publicada. `cadastrar`, `buscar`, `atualizar`, `excluir` e `existe` pedem `id_do_solicitante` e `id_do_usuario`. Não há dependência de autenticação, e esse primeiro identificador não entra no corpo, na query nem no caminho. O caminho `/usuarios/{id_do_usuario}/configuracao` entregaria o dono pelo cliente. Usá-lo também como quem pede anularia a conferência de posse.

A linha guarda só `idioma` e `aparencia_da_tela`. Preferência de viagem continua em outro serviço. A classe de ambiente em `app/configuracao.py` é outra coisa. `buscar_do_usuario` é a mesma leitura de `buscar` e não ganha outro caminho.

O serviço já define o que a rota fará quando a autenticação existir. Cada conta tem zero ou uma linha, e `POST /usuarios` não cria essa linha. `atualizar` não cria a linha ausente: responde recurso inexistente. A criação fica em `cadastrar`, e a segunda linha responde conflito. O `PUT` pedido nesta etapa não cobre os dois comportamentos.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{id_do_usuario}/configuracao` | `201` e `ConfiguracaoSaida` | Conta ausente ou de outra pessoa: `404`. Segunda linha: `409` |
| `buscar` | `GET` no mesmo caminho | `200` e `ConfiguracaoSaida` | Conta ausente ou de outra pessoa: `404`. Conta sem linha: o serviço devolve ausência, não `RecursoNaoEncontrado` |
| `atualizar` | alteração no mesmo caminho, com os dois campos | `200` e `ConfiguracaoSaida` | Conta ou linha ausente, ou outra conta: `404` |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Linha ausente ou outra conta: `404` |

`idioma` só aceita `pt-BR`. `aparencia_da_tela` só aceita `claro`, `escuro` e `sistema`. O schema também aceita o rótulo `Claro`, `Escuro` e `Sistema` e devolve o código. O serviço não lê esse schema: recebe os dois textos e recusa o rótulo com `ValueError`. No cadastro, o omitido fica com o padrão da coluna, `pt-BR` e `sistema`. A alteração exige os dois e substitui o conjunto. Não há atualização parcial. Falha inesperada responde `500`.

Há dois limites antes da rota. `ConfiguracaoServico` devolve o model, não `ConfiguracaoSaida`. O schema de saída não lê o ORM. E o texto de `AtualizacaoDeConfiguracao` diz que o campo ausente conserva o valor, mas `atualizar` não chama `campos_informados`. A rota fica de fora até o serviço devolver o schema e gravar só o que foi enviado, junto com a autenticação. A exclusão apaga só a linha. A conta permanece.

## Viagem

Nenhuma rota de viagem está publicada. `cadastrar`, `listar`, `buscar`, `atualizar`, `excluir` e `pertence` pedem `id_do_solicitante`. Não há dependência de autenticação, e esse identificador não entra no corpo, na query nem no caminho. Os caminhos abaixo entregariam o dono ou a viagem pelo cliente. Usar esse UUID também como quem pede anularia a conferência de posse.

O serviço já define o que a rota fará quando a autenticação existir. Cada conta tem zero ou mais viagens. O cadastro não cria destino, proposta, geração nem conversa. `id` e `id_do_usuario` não entram em `CadastroDeViagem` nem em `AtualizacaoDeViagem`. A atualização não troca o dono. Campo desconhecido, inclusive o dono no corpo, responde `422`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /usuarios/{id_do_usuario}/viagens` | `201` e `ViagemSaida` | Conta ausente ou de outra pessoa: `404`. Lugar de partida ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ViagemSaida` | Conta ausente ou de outra pessoa: `404`. Conta sem viagem: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}` | `200` e `ViagemSaida` | Viagem ausente ou de outra conta: `404`, sem ler o conteúdo |
| `atualizar` | `PATCH /viagens/{id_da_viagem}` | `200` e `ViagemSaida` | Viagem ausente, de outra conta ou lugar de partida ausente: `404` |
| `excluir` | `DELETE /viagens/{id_da_viagem}` | `204` sem corpo | Viagem ausente ou de outra conta: `404` |

A listagem usa a página já definida: padrão de 20 linhas, de 1 a 100, deslocamento a partir de 0, ordem de `data_criacao` decrescente. Fora do intervalo, `422`.

`faixa_de_orcamento` aceita o código do `CHECK` ou o rótulo do dicionário, como `ate_3000` e `até 3.000`. O valor gravado e devolvido é o código. A moeda deste contrato é `BRL`. Data, quantidade e faixa fora do contrato respondem `422`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeViagem` diz que campo ausente conserva o valor. `ViagemServico.atualizar` copia os atributos do objeto, e o texto omitido chega como `None`. A moeda omitida permanece `BRL`, o padrão do campo. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Destino

Nenhuma rota de destino está publicada. `cadastrar`, `listar`, `buscar`, `atualizar`, `excluir`, `reordenar` e `pertence` pedem `id_do_solicitante` e `id_da_viagem`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id do destino não tem método correspondente: a busca exige a viagem.

O serviço já define o que a rota fará quando a autenticação existir. Cada viagem tem zero ou mais destinos. O cadastro da viagem não cria destino. A posição nova é a maior `ordem_do_destino` mais um. O cliente não envia a posição nem a viagem: esses campos ficam fora de `CadastroDeDestino` e de `AtualizacaoDeDestino`. Campo desconhecido responde `422`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/destinos` | `201` e `DestinoSaida` | Viagem ausente ou de outra conta: `404`. Lugar ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `DestinoSaida` | Viagem ausente ou de outra conta: `404`. Viagem sem destino: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}/destinos/{id_do_destino}` | `200` e `DestinoSaida` | Viagem de outra conta, ou destino de outra viagem: `404` |
| `atualizar` | `PATCH` no mesmo caminho | `200` e `DestinoSaida` | Viagem, destino ou lugar ausente: `404`. A posição e a viagem não mudam |
| `excluir` | `DELETE` no mesmo caminho | `204` sem corpo | Destino ausente ou de outra viagem: `404`. Os restantes são renumerados a partir de 1 |
| `reordenar` | `PUT /viagens/{id_da_viagem}/destinos/ordem` | `200` e a lista na nova ordem | Identificador de outra viagem: `404`. Lista incompleta ou repetida: `409` |

A listagem usa a página de 1 a 100, padrão 20, na ordem de `ordem_do_destino`. `id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. O serviço não cria lugar e não consulta mapa. O nome é gravado inteiro. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeDestino` diz que nome nulo não substitui o gravado e que lugar ausente conserva o valor. `DestinoServico.atualizar` copia os dois atributos, e o ausente chega como `None`. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Proposta

Nenhuma rota de proposta está publicada. `cadastrar`, `listar`, `buscar`, `detalhar`, `buscar_atual`, `atualizar`, `excluir`, `definir_atual` e `pertence` pedem `id_do_solicitante` e `id_da_viagem`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da proposta não tem método correspondente: a busca exige a viagem.

O serviço já define o que a rota fará quando a autenticação existir. Cada viagem tem zero ou mais versões. O cadastro numera a partir de 1, grava `atual` falso e não apaga as anteriores. O status omitido fica `rascunho`. O cliente não envia a viagem, o número nem a marca de atual: esses campos ficam fora de `CadastroDeProposta` e de `AtualizacaoDeProposta`. Campo desconhecido responde `422`.

`GET .../propostas/atual` é um trecho fixo. Ele precisa ser declarado antes de `.../propostas/{id_da_proposta}`, para a palavra `atual` não cair no conversor de UUID.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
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

Há um limite na alteração. O texto de `AtualizacaoDeProposta` diz que campo ausente conserva o valor. `PropostaServico.atualizar` copia data, duração e status, e o ausente chega como `None`. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Dia do roteiro

Nenhuma rota de dia está publicada. `cadastrar`, `listar`, `buscar`, `atualizar`, `excluir` e `pertence` pedem `id_do_solicitante`, `id_da_viagem` e `id_da_proposta`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id do dia não tem método correspondente: a busca exige a viagem e a proposta.

O serviço já define o que a rota fará quando a autenticação existir. Cada proposta tem zero ou mais dias. O cadastro não cria parada e não completa a sequência que falta. A exclusão não renumera os demais. O cliente não envia a proposta: `id_proposta` fica fora de `CadastroDeDiaRoteiro` e de `AtualizacaoDeDiaRoteiro`. Campo desconhecido responde `422`.

`/detalhe` da proposta e `/dias` do roteiro são caminhos diferentes. A lista de dias não ocupa o detalhe da versão.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias` | `201` e `DiaRoteiroSaida` | Viagem ou proposta de outra conta: `404`. Data diferente de `data_inicio + numero_do_dia - 1`: `409` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `DiaRoteiroSaida` | Proposta ausente: `404`. Proposta sem dia: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_do_dia}` | `200` e `DiaRoteiroSaida` | Dia de outra proposta: `404` |
| `atualizar` | `PATCH` no caminho do dia | `200` e `DiaRoteiroSaida` | Dia ausente: `404`. Data divergente: `409`. A proposta não muda |
| `excluir` | `DELETE` no caminho do dia | `204` sem corpo | Dia ausente ou de outra proposta: `404`. Os outros dias mantêm o número |

A listagem usa a página de 1 a 100, padrão 20, por `numero_do_dia`. O número é maior que zero. Número ou data repetidos na mesma proposta esbarram em `indice_unico_numero_do_dia` e `indice_unico_data_do_dia` e respondem `409`. A sequência pode ter lacuna. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeDiaRoteiro` diz que número e data ausentes conservam o valor. `DiaRoteiroServico.atualizar` copia os três atributos, e o ausente chega como `None`. A conferência da data faz `numero_do_dia - 1` antes de gravar. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Parada

Nenhuma rota de parada está publicada. `cadastrar`, `listar`, `buscar`, `atualizar`, `excluir` e `pertence` pedem `id_do_solicitante`, a viagem, a proposta e o dia. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da parada não tem método correspondente: a busca exige essa cadeia. Não há `reordenar`: a ordem chega em `ordem_no_dia`, e a exclusão não renumera as demais.

O serviço já define o que a rota fará quando a autenticação existir. Cada dia tem zero ou mais paradas. O cadastro do dia não cria parada. O cliente não envia o dia: `id_do_dia` fica fora de `CadastroDeParada` e de `AtualizacaoDeParada`. Campo desconhecido responde `422`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/paradas` | `201` e `ParadaSaida` | Elo quebrado na cadeia: `404`. Lugar ausente: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ParadaSaida` | Dia ausente: `404`. Dia sem parada: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_parada}` | `200` e `ParadaSaida` | Parada de outro dia: `404` |
| `atualizar` | `PATCH` no caminho da parada | `200` e `ParadaSaida` | Parada ou lugar ausente: `404`. O dia não muda |
| `excluir` | `DELETE` no caminho da parada | `204` sem corpo | Parada ausente ou de outro dia: `404`. As outras mantêm a ordem |

A listagem usa a página de 1 a 100, padrão 20, por `ordem_no_dia`. A ordem é maior que zero. Ordem repetida no mesmo dia esbarra em `indice_unico_ordem_no_dia` e responde `409`. `id_lugar` é opcional. Quando vem preenchido, o lugar precisa já existir. O serviço não cria lugar, não consulta mapa e não grava trajeto. O horário de visita aceita `ainda_nao_verificado`, `horario_desconhecido`, `dentro_do_horario` e `fora_do_horario`. No cadastro, o omitido fica `ainda_nao_verificado`. Início posterior ao fim permanece aceito. A exclusão apaga a parada; trajetos ligados a ela saem pelo banco. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeParada` diz que campo ausente conserva o valor. `ParadaServico.atualizar` copia todos os atributos, e o ausente chega como `None`. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Trajeto

Nenhuma rota de trajeto está publicada. `cadastrar`, `buscar`, `listar_por_saida`, `listar_por_chegada`, `atualizar` e `excluir` pedem `id_do_solicitante`, a viagem, a proposta e o dia. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id do trajeto não tem método correspondente: a busca percorre as paradas daquele dia.

O serviço já define o que a rota fará quando a autenticação existir. O cadastro da parada não cria trajeto. O serviço não mede distância, não mede tempo e não consulta mapa. `id` não entra no corpo.

Não há uma lista única da parada. Há duas consultas, cada uma com no máximo uma linha, por `indice_unico_saida_do_trajeto` e `indice_unico_chegada_do_trajeto`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/dias/{id_do_dia}/trajetos` | `201` e `TrajetoSaida` | Parada ausente nesse dia: `404`. Pontas iguais ou fora da ordem seguinte: `409`. Ponta já ligada: `409` |
| `buscar` | `GET` no mesmo caminho com `/{id_do_trajeto}` | `200` e `TrajetoSaida` | Trajeto de outro dia: `404` |
| `listar_por_saida` | `GET .../paradas/{id_saida}/trajeto-de-saida` | `200` e uma lista de até um `TrajetoSaida` | Parada ausente: `404`. Parada sem saída: lista vazia |
| `listar_por_chegada` | `GET .../paradas/{id_chegada}/trajeto-de-chegada` | `200` e uma lista de até um `TrajetoSaida` | Parada ausente: `404`. Parada sem chegada: lista vazia |
| `atualizar` | `PATCH` no caminho do trajeto | `200` e `TrajetoSaida` | Trajeto ou parada ausente: `404`. Ordem ou ponta ocupada: `409` |
| `excluir` | `DELETE` no caminho do trajeto | `204` sem corpo | Trajeto de outro dia: `404` |

`id_saida` e `id_chegada` são colunas distintas. As duas paradas precisam existir no mesmo dia, ser diferentes e a chegada precisa ter `ordem_no_dia` igual à saída mais um. O serviço não troca as pontas. O `CHECK` `trajetos_pontas_diferentes` recusa a mesma parada nas duas pontas. Distância e tempo, quando vêm, são não negativos e já calculados. `servico` omitido no cadastro fica `rotas_do_google`. `data_calculo` só entra se vier no pedido. Elo quebrado na cadeia da conta responde `404`. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

Há um limite na alteração. O texto de `AtualizacaoDeTrajeto` diz que campo ausente conserva o valor. `TrajetoServico.atualizar` copia as pontas e as medidas, e o ausente chega como `None`. A rota fica de fora até essa leitura ser autorizada, junto com a autenticação.

## Lugar

O catálogo não tem dono. `LugarServico` não recebe `id_do_solicitante`. As rotas publicadas ficam em `lugar.py` e usam `obter_servico_de_lugar`.

| Operação | Método e caminho | Sucesso | Corpo |
| --- | --- | --- | --- |
| `cadastrar` | `POST /lugares` | `201` | `CadastroDeLugar` entra, `LugarSaida` sai |
| `listar` | `GET /lugares` | `200` | lista de `LugarSaida` |
| `buscar` | `GET /lugares/{identificador}` | `200` | `LugarSaida` |
| `excluir` | `DELETE /lugares/{identificador}` | `204` | vazio |

A listagem usa a página de 1 a 100, padrão 20, por `data_consulta`. A query não filtra nome, cidade, país nem tipo: `listar` só recebe `limite` e `deslocamento`. Fora do intervalo, `422`. Lista vazia responde `200` com `[]`.

O cadastro não consulta mapa e não liga o lugar a uma viagem, a um destino nem a uma parada. `id` e `data_consulta` não entram no corpo. Campo desconhecido responde `422`. `id_google` e `nome_do_lugar` são obrigatórios. `tipo_busca` aceita `busca_de_texto_no_google` e `geocodificacao`. Latitude e longitude vêm as duas ou ficam vazias. Código do Google já gravado responde `409`. Lugar ausente na consulta ou na exclusão responde `404`.

A exclusão de um lugar ainda apontado por viagem, destino ou parada segue o `RESTRICT` do banco. `IntegrityError` responde `409` e a transação não é confirmada. O roteador não percorre esses relacionamentos.

Não há `PATCH` nem `PUT`. O texto de `AtualizacaoDeLugar` diz que campo ausente conserva o valor. `LugarServico.atualizar` copia todos os atributos, e o ausente chega como `None`. A alteração também não avança `data_consulta`. `buscar_por_id_google` existe no serviço e não virou filtro da listagem.

## Conversa

Nenhuma rota de conversa está publicada. `cadastrar`, `buscar`, `buscar_da_viagem`, `existe` e `excluir` pedem `id_do_solicitante` e `id_da_viagem`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da conversa não tem método correspondente: a busca lê a conversa daquela viagem e confere o id.

O serviço já define o que a rota fará quando a autenticação existir. Cada viagem tem zero ou uma conversa, pelo índice `indice_unica_conversa_da_viagem`. O cadastro da viagem não abre a conversa. Não há corpo de cadastro nem de atualização: a linha nasce só com a viagem, e não há coluna que o cliente altere. Não há listagem das conversas de uma conta.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/conversa` | `201` e `ConversaSaida` | Viagem ausente ou de outra conta: `404`. Segunda conversa: `409` |
| `buscar_da_viagem` | `GET` no mesmo caminho | `200` e `ConversaSaida` | Viagem de outra conta: `404`. Viagem sem conversa: o serviço devolve ausência |
| `buscar` | `GET /viagens/{id_da_viagem}/conversa/{id_da_conversa}` | `200` e `ConversaSaida` | Conversa de outra viagem ou outro id: `404` |
| `excluir` | `DELETE` no caminho da conversa | `204` sem corpo | Conversa ausente ou de outra conta: `404` |

O cadastro não cria mensagem e não chama o assistente. A resposta é `ConversaSaida`, sem as mensagens. A exclusão apaga a linha de `conversas`; as mensagens saem pelo `ON DELETE CASCADE`. A pergunta de existência devolve `False` quando a viagem é de outra conta, sem ler a conversa. Integridade no `flush` responde `409`. Falha inesperada responde `500`.

## Mensagem

Nenhuma rota de mensagem está publicada. `cadastrar`, `listar`, `buscar`, `atualizar` e `excluir` pedem `id_do_solicitante`, `id_da_viagem` e `id_da_conversa`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com a conversa, ou só com a mensagem, não tem método correspondente: a cadeia é mensagem, conversa, viagem e conta.

O serviço já define o que a rota fará quando a autenticação existir. A conversa não cria mensagem. O cliente não envia a conversa, a ordem nem o horário. `quem_escreveu` aceita `usuario` e `assistente`. O texto é obrigatório.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/conversa/{id_da_conversa}/mensagens` | `201` e `MensagemSaida` | Conversa de outra conta: `404`. Geração já ligada a uma fala: `409` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `MensagemSaida` | Conversa ausente: `404`. Conversa sem fala: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_mensagem}` | `200` e `MensagemSaida` | Mensagem de outra conversa: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_envio` e depois `ordem_da_mensagem`. A ordem nova é a maior já gravada mais um, a partir de 1. O horário de envio fica com o padrão do banco. `id_da_geracao` é opcional. Quando vem, a tentativa precisa existir na mesma viagem e ainda não apontar para uma fala. O serviço grava `geracoes.id_mensagem` e não cria tentativa. Sem esse id, nenhuma geração nasce. A resposta não inclui a conversa nem a geração. Cadastro, alteração e exclusão avançam `data_atualizacao` da conversa na mesma transação. Falha inesperada responde `500`.

`atualizar` e `excluir` existem no serviço. Esta etapa não reserva rota para eles. A alteração copia remetente e texto, e o ausente chega como `None`, embora `AtualizacaoDeMensagem` diga que o ausente conserva o valor. A exclusão apaga a fala e o banco esvazia `geracoes.id_mensagem` com `ON DELETE SET NULL`, sem apagar a tentativa.

## Geração

Nenhuma rota de geração está publicada. `cadastrar`, `listar`, `buscar`, `atualizar` e `excluir` pedem `id_do_solicitante` e `id_da_viagem`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com o id da geração não tem método correspondente: a busca exige a viagem.

O serviço já define o que a rota fará quando a autenticação existir. O cadastro não chama modelo, não cria mensagem e não cria proposta. O status nasce `pendente`. A data do pedido fica com o banco. `id` e `id_da_viagem` não entram em `CadastroDeGeracao`.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/geracoes` | `201` e `GeracaoSaida` | Viagem de outra conta: `404`. Mensagem ou proposta de outra viagem: `404`. Proposta já ligada a outra tentativa: `409` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `GeracaoSaida` | Viagem de outra conta: `404`. Viagem sem tentativa: lista vazia |
| `buscar` | `GET /viagens/{id_da_viagem}/geracoes/{id_da_geracao}` | `200` e `GeracaoSaida` | Geração de outra viagem: `404`, sem ler o conteúdo |

A listagem usa a página de 1 a 100, padrão 20, por `data_pedido` decrescente. Não há outro filtro. `origem` aceita `planejamento_inicial` e `ajuste_do_assistente`. `id_mensagem` e `id_proposta_gerada` são opcionais e, quando vêm, precisam existir nessa viagem. A mensagem é conferida pela conversa da viagem. Cada proposta entra em no máximo uma tentativa. O status `concluida` pode ficar sem proposta. Falha inesperada responde `500`.

`atualizar` e `excluir` existem no serviço. Esta etapa não reserva rota para eles. A alteração copia status, vínculos, código de erro e as datas de trabalho, e o ausente chega como `None`, embora `AtualizacaoDeGeracao` diga que o ausente conserva o valor. Origem, viagem e data do pedido permanecem. A exclusão apaga a tentativa. As chamadas saem pelo `ON DELETE CASCADE`. A mensagem e a proposta permanecem.

## Chamada à IA

Nenhuma rota de chamada está publicada. `cadastrar`, `listar`, `buscar`, `atualizar` e `excluir` pedem `id_do_solicitante`, `id_da_viagem` e `id_da_geracao`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com a geração, ou só com a chamada, não tem método correspondente: a cadeia é chamada, geração, viagem e conta.

O serviço já define o que a rota fará quando a autenticação existir. O cadastro não escolhe modelo, não calcula custo e não consulta o provedor. Contagens e custo, quando vêm, já estão calculados. Não há campo de prompt nem de resposta. O aviso que aponta para a chamada fica em `avisos_roteiro` e não ganha rota própria.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/geracoes/{id_da_geracao}/chamadas-ia` | `201` e `ChamadaIASaida` | Geração de outra conta ou de outra viagem: `404`. Ordem repetida: `409` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `ChamadaIASaida` | Geração ausente: `404`. Geração sem chamada: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_da_chamada}` | `200` e `ChamadaIASaida` | Chamada de outra geração: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_inicio` e, no empate, `ordem_da_chamada`. A ordem vem no pedido, é maior que zero e é única nessa geração. O serviço não calcula a próxima. `motivo` aceita `extrair_dados`, `gerar_roteiro` e `corrigir_roteiro`. `resultado` aceita `concluida`, `falhou` e `recusada` e entra no cadastro, junto com `data_inicio`. Falha inesperada responde `500`.

`atualizar` e `excluir` existem no serviço. Esta etapa não reserva rota para eles. A alteração copia resultado, contagens, custo, código de erro e `data_fim`, e o ausente chega como `None`. Geração, ordem, fornecedor, modelo, esforço, modo, motivo e `data_inicio` permanecem. A exclusão apaga a chamada. O aviso que apontava para ela fica com `id_chamada` vazio pelo `ON DELETE SET NULL`, e o aviso permanece.

## Aviso de roteiro

Nenhuma rota de aviso está publicada. `cadastrar`, `listar`, `buscar`, `atualizar` e `excluir` pedem `id_do_solicitante`, `id_da_viagem` e `id_da_proposta`. Não há dependência de autenticação, e o identificador de quem pede não entra no corpo, na query nem no caminho. Um caminho só com a proposta, ou só com o aviso, não tem método correspondente: a cadeia é aviso, proposta, viagem e conta.

O serviço já define o que a rota fará quando a autenticação existir. O cadastro grava o aviso na proposta. Não gera o aviso, não confere o roteiro, não consulta o provedor e não muda `status_exibicao` da proposta. `id_chamada` e `id_parada` são opcionais e não ganham rota própria.

| Operação no serviço | Quando a rota existir | Sucesso | Ausência |
| --- | --- | --- | --- |
| `cadastrar` | `POST /viagens/{id_da_viagem}/propostas/{id_da_proposta}/avisos` | `201` e `AvisoRoteiroSaida` | Proposta de outra conta ou de outra viagem: `404`. Chamada ou parada fora dessa viagem: `404` |
| `listar` | `GET` no mesmo caminho, com `limite` e `deslocamento` | `200` e uma lista de `AvisoRoteiroSaida` | Proposta ausente: `404`. Proposta sem aviso: lista vazia |
| `buscar` | `GET` no mesmo caminho com `/{id_do_aviso}` | `200` e `AvisoRoteiroSaida` | Aviso de outra proposta: `404` |

A listagem usa a página de 1 a 100, padrão 20, por `data_criacao` e, no empate, `id`. `conferencia` aceita `formato`, `coerencia_com_o_pedido`, `lugar`, `horario` e `trajeto`. `decisao` aceita `nao_mostrar` e `mostrar_com_aviso`. `problema` é um nome curto de até 64 caracteres em minúsculas, dígitos e `_`. A data de criação fica com o banco. Falha inesperada responde `500`.

`atualizar` e `excluir` existem no serviço. Esta etapa não reserva rota para eles. A alteração copia conferência, decisão, problema, mensagem e os dois vínculos, e o ausente chega como `None`, embora `AtualizacaoDeAvisoRoteiro` diga que o ausente conserva o valor. Proposta e `data_criacao` permanecem. A exclusão apaga só o aviso. A proposta, a chamada e a parada permanecem.

## Como acrescentar uma rota

1. Confirmar que a operação está autorizada e que o serviço já devolve o schema de saída.
2. Declarar a função no módulo do domínio, com tag já definida nesse roteador.
3. Escolher o caminho nesse momento. Sem prefixo de versão.
4. Receber o serviço por `dependencia_do_servico`. Não abrir sessão na função.
5. Passar `id_do_solicitante` só quando existir a dependência de autenticação. Não aceitar esse identificador do cliente.
6. Cobrir a rota com `TestClient`, substituindo `obter_sessao` quando o teste não precisa do PostgreSQL.

## Fora desta etapa

- Consulta por caminho, alteração e exclusão de usuário, e todas as rotas de preferência, viagem, destino, proposta, dia do roteiro, parada, trajeto, conversa, mensagem, geração, chamada à IA, aviso de roteiro, notificação e configuração. `GET /auth/me` é a única rota que declara `obter_usuario_atual`. A alteração desses recursos também espera o serviço gravar só `campos_informados`.
- Alteração do lugar, até `LugarServico.atualizar` gravar só `campos_informados`.
- Troca de senha, refresh token, logout, login social e papéis de acesso. `POST /auth/login` emite o token. `GET /auth/me` lê a conta desse token.
- Alterar model, repositório, esquema físico ou frontend.
